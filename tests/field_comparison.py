"""Exercise the app-owned project from a clean install with separate receiver receipts."""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CMAKE, BIN = sys.argv[1], Path(sys.argv[2]).resolve()
sys.argv[1:] = []


class FieldComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        app = cls.root / "customer app"
        shutil.copytree(ROOT / "examples/ego_motion", app)
        build = cls.root / "build"
        for args in (["-S", app, "-B", build, f"-DSHADOWDEPLOY_SOURCE={ROOT}", "-DBUILD_TESTING=OFF"],
                     ["--build", build, "--parallel", "2"], ["--install", build, "--prefix", cls.root / "install"]):
            subprocess.run([CMAKE, *args], check=True)
        cls.kit = (cls.root / "install").rename(cls.root / "relocated kit")

    def run_case(self, name, speeds, fault=None):
        trace = self.root / (name + ".csv")
        with trace.open("w") as stream:
            print("source_ns,payload_hex[ego-motion-v1]", file=stream)
            for i, speed in enumerate(speeds):
                packet = struct.pack("<ddBI", speed, 0.0, 1, 0)
                print(f"{123 + 100_000_000 * i},{packet.hex()}", file=stream)
        capture = self.root / name
        subprocess.run(["sh", self.kit / "bin/compare.sh", trace, capture], check=True, timeout=10)
        summary = subprocess.run([sys.executable, self.kit / "host/comparison_report.py", capture, "--json", "--fields", self.kit / "host/motion-fields.json"],
                                 text=True, capture_output=True)
        self.assertEqual(summary.returncode, 1 if fault else 0, summary.stderr + summary.stdout)
        report = json.loads(summary.stdout)
        self.assertEqual(report["verdict"], "rejected" if fault else "eligible")
        self.assertEqual(report["delivery_status"], "pass")
        self.assertEqual(report["incumbent_receipts"], len(speeds))
        self.assertTrue(report["eligible_sequences"])
        for line in (capture / "authority.receipts").read_text().splitlines():
            record = json.loads(line.split(" ", 1)[1])
            self.assertEqual((record["source"], record["output_generation"]), ("baseline", 0))
        if fault:
            self.assertEqual(report["first_failure"]["violations"][0]["limit"], 2.0)
            self.assertEqual(report["first_failure"]["violations"][0]["unit"], "m/s")
            self.assertEqual(report["first_failure"]["sequence"], fault)
            self.assertEqual(report["first_failure"]["recording_source_ns"], 123 + (fault - 1) * 100_000_000)
            with (capture / "authority.receipts").open("r+") as stream:
                data = stream.readlines()
                stream.seek(0)
                stream.writelines(data[:-1])
                stream.truncate()
            rerun = subprocess.run([sys.executable, self.kit / "host/comparison_report.py", capture, "--json", "--fields", self.kit / "host/motion-fields.json"],
                                   text=True, capture_output=True)
            self.assertEqual(rerun.returncode, 2)
            self.assertEqual(json.loads(rerun.stdout)["verdict"], "incomplete")

    def test_healthy_and_late_semantic_failure(self):
        self.run_case("steady", [2.0] * 23)
        self.run_case("jump", [2.0] * 19 + [12.0] * 5, fault=20)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux pthread interposition")
    def test_staging_thread_launch_failure_then_retry(self):
        subprocess.run([CMAKE, "--build", self.root / "build", "--target", "shadow-worker", "shadow-candidate"],
                       check=True)
        native = self.root / "build/shadowdeploy"
        fixture = self.root / "thread-fixture.so"
        subprocess.run(["cc", "-shared", "-fPIC", ROOT / "tests/staging_thread_fixture.c", "-ldl", "-o", fixture],
                       check=True)
        marker = self.root / "fail-next-launch"
        env = dict(os.environ, SHADOW_TEST_FAIL_THREAD_ONCE=str(marker), LD_PRELOAD=str(fixture))
        # Use the unsanitized relocated broker. Its incumbent selects through the failed admission.
        command = [self.kit / "bin/shadow-application", "--worker", native / "shadow-worker", "--samples", "50",
                   "--period-ms", "100", "--deadline-ms", "75", "--qualify", "2", "--probation", "3",
                   "--control-stdin"]
        with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as p:
            rows = []
            for line in p.stdout:
                row = json.loads(line)
                rows.append(row)
                if row.get("sequence") == 18:
                    marker.touch()
                    print(f"stage {native / 'candidate.manifest'}", file=p.stdin, flush=True)
                if row.get("reason") == "staging_thread_unavailable" and row.get("type") == "sample":
                    self.assertEqual(row["source"], "baseline")
                    print(f"stage {native / 'candidate.manifest'}", file=p.stdin, flush=True)
            self.assertEqual(p.wait(timeout=5), 0)
        rejected = [r for r in rows if r.get("event") == "candidate_rejected"]
        self.assertEqual([(r["generation"], r["reason"]) for r in rejected], [(1, "staging_thread_unavailable")])
        self.assertEqual([r["generation"] for r in rows if r.get("event") == "candidate_committed"], [2])
        self.assertEqual(rows[-1]["selected_outputs"], 50)

    def test_scalar_ingress_and_rejections(self):
        profile = self.root / "temperature.conf"
        profile.write_text((ROOT / "examples/temperature/profile.conf").read_text().replace("continuous", "observe"))
        trace = self.root / "scalar.csv"
        header = "source_ns,enclosure_temperature[degC]"
        trace.write_text(header + "\n" + "".join(f"{i*80000000},20\n" for i in range(20)))
        result = self.root / "scalar"
        subprocess.run(["sh", ROOT / "examples/run_comparison.sh", BIN / "shadow-demo",
                        BIN / "shadow-receive-authority", profile, BIN / "shadow-scalar-worker",
                        BIN / "temperature.manifest", trace, result], check=True, timeout=10)
        out = subprocess.check_output([sys.executable, self.kit / "host/comparison_report.py", result, "--json"])
        self.assertEqual(json.loads(out)["incumbent_receipts"], 20)
        for data, error in [(header.replace("degC", "K")+"\n1,20\n", "header"),
                            (header+"\n5,20\n4,20\n", "row 3"), (header+"\n1,nan\n", "finite")]:
            trace.write_text(data)
            run = subprocess.run([BIN / "shadow-demo", "--inspect-trace", profile, trace],
                                 text=True, capture_output=True)
            self.assertEqual(run.returncode, 2)
            self.assertIn(error, run.stderr)


if __name__ == "__main__":
    unittest.main()

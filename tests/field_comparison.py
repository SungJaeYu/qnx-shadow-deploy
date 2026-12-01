"""Exercise the app-owned project from a clean install with separate receiver receipts."""
import json
import os
import shutil
import re
import select
import signal
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CMAKE, BIN = sys.argv[1], Path(sys.argv[2]).resolve()
del sys.argv[1:3]


def test_schedule(profile, period_ms, deadline_ms):
    profile = re.sub(r"(?m)^period_ms=\d+$", f"period_ms={period_ms}", profile)
    return re.sub(r"(?m)^deadline_ms=\d+$", f"deadline_ms={deadline_ms}", profile)


class FieldComparison(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temp.cleanup)
        cls.root = Path(cls.temp.name)
        app = cls.root / "customer app"
        shutil.copytree(ROOT / "examples/ego_motion", app)
        rules = app / "motion-fields.json"
        custom = json.loads(rules.read_text())
        custom["float64_le"][0]["max_input_residual"] = 0.8
        rules.write_text(json.dumps(custom))
        build = cls.root / "build"
        for args in (["-S", app, "-B", build, f"-DSHADOWDEPLOY_SOURCE={ROOT}", "-DBUILD_TESTING=OFF"],
                     ["--build", build, "--parallel", "2"], ["--install", build, "--prefix", cls.root / "install"]):
            subprocess.run([CMAKE, *args], check=True)
        cls.kit = (cls.root / "install").rename(cls.root / "relocated kit")
        cls.period_ms = 500 if sys.platform == "darwin" else 100
        if sys.platform == "darwin":
            # The hosted macOS VM has delayed producer wakes by 151 ms. This
            # paced fixture checks ownership and filtering. The shipped profile
            # and the separate strict-budget stale-input test stay at 100/65 ms.
            profile = cls.kit / "share/shadowdeploy/ego_motion/profile.conf"
            profile.write_text(test_schedule(profile.read_text(), cls.period_ms, 475))

    def run_case(self, name, speeds, fault=None):
        trace = self.root / (name + ".csv")
        with trace.open("w") as stream:
            print("source_ns,payload_hex[ego-motion-v1]", file=stream)
            for i, speed in enumerate(speeds):
                packet = struct.pack("<ddBI", speed, 0.0, 1, 0)
                print(f"{123 + self.period_ms * 1_000_000 * i},{packet.hex()}", file=stream)
        capture = self.root / name
        command = [sys.executable, self.kit / "host/compare.py", trace, capture]
        summary = subprocess.run(command, text=True, capture_output=True, timeout=25)
        self.assertEqual(summary.returncode, 1 if fault else 0, summary.stderr + summary.stdout)
        saved = capture / "comparison.json"
        original = saved.read_bytes()
        self.assertEqual(subprocess.run(command, capture_output=True).returncode, 2)
        self.assertEqual(saved.read_bytes(), original)
        report = json.loads(original)
        self.assertEqual(report["field_rules_source"], "recorded")
        reporter = [sys.executable, self.kit / "host/comparison_report.py", capture, "--json"]
        mismatch = subprocess.run(reporter + ["--fields", ROOT / "examples/ego_motion/motion-fields.json"],
                                  text=True, capture_output=True)
        self.assertEqual(mismatch.returncode, 2)
        self.assertIn("differs from the recorded", mismatch.stderr)
        raw = capture / "raw"
        self.assertEqual(report["verdict"], "rejected" if fault else "eligible")
        self.assertEqual(report["delivery_status"], "pass")
        self.assertEqual(report["incumbent_receipts"], len(speeds))
        self.assertTrue(report["eligible_sequences"])
        for line in (raw / "authority.receipts").read_text().splitlines():
            record = json.loads(line.split(" ", 1)[1])
            self.assertEqual((record["source"], record["output_generation"]), ("baseline", 0))
        if fault:
            self.assertEqual(report["first_failure"]["violations"][0]["limit"], 0.8)
            self.assertLess(report["first_failure"]["violations"][0]["absolute_residual"], 2.0)
            self.assertEqual(report["first_failure"]["violations"][0]["unit"], "m/s")
            self.assertEqual(report["first_failure"]["sequence"], fault)
            self.assertEqual(report["first_failure"]["recording_source_ns"], 123 + (fault - 1) * self.period_ms * 1_000_000)
            with (raw / "authority.receipts").open("r+") as stream:
                data = stream.readlines()
                stream.seek(0)
                stream.writelines(data[:-1])
                stream.truncate()
            rerun = subprocess.run(reporter,
                                   text=True, capture_output=True)
            self.assertEqual(rerun.returncode, 2)
            self.assertEqual(json.loads(rerun.stdout)["verdict"], "incomplete")

    def test_gyro_presence_change_preserves_speed_handoff_limit(self):
        for name, before, after in (("gyro-returns", 1, 3), ("gyro-drops", 3, 1)):
            with self.subTest(name=name):
                trace = self.root / (name + ".csv")
                capture = self.root / name
                # The last two readings put both filter outputs within the 0.8 m/s
                # input residual, but the candidate exceeds the step from the
                # previous incumbent output at both fixture sample rates.
                speeds = [10.0] * 18 + [10.8, 9.07]
                with trace.open("w") as stream:
                    print("source_ns,payload_hex[ego-motion-v1]", file=stream)
                    for index, speed in enumerate(speeds):
                        mask = after if index == len(speeds) - 1 else before
                        packet = struct.pack("<ddBI", speed, 0.0, mask, 0)
                        print(f"{123 + index * self.period_ms * 1_000_000},{packet.hex()}", file=stream)
                run = subprocess.run([sys.executable, self.kit / "host/compare.py", trace, capture],
                                     text=True, capture_output=True, timeout=25)
                self.assertEqual(run.returncode, 1, run.stdout + run.stderr)
                report = json.loads((capture / "comparison.json").read_text())
                self.assertTrue(report["eligible_sequences"])
                self.assertEqual(report["first_failure"]["sequence"], len(speeds))
                self.assertEqual(report["first_failure"]["reason"], "switch_discontinuity")
                self.assertEqual(report["incumbent_receipts"], len(speeds))

    def test_relocated_reference_and_preflight(self):
        kit = self.kit / "share/shadowdeploy/ego_motion"
        capture = self.root / "reference capture"
        commands = self.root / "minimum target commands"
        commands.mkdir()
        for name in ("sh", "cat", "mkdir", "mkfifo", "rm", "rmdir", "sleep"):
            (commands / name).symlink_to(shutil.which(name))
        env = dict(os.environ, PATH=str(commands))
        command = ["/bin/sh", self.kit / "bin/compare.sh"]
        old = self.root / "existing capture"
        old.mkdir()
        marker = old / "keep"
        marker.write_text("preserve")
        for path, error in ((old, "already exists"), (self.root / "absent parent" / "capture", "parent directory")):
            run = subprocess.run([*command, path], env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn(error, run.stderr)
        self.assertEqual(marker.read_text(), "preserve")

        (commands / "cat").unlink()
        run = subprocess.run([*command, capture], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertIn("Install missing target utility: cat", run.stderr)
        self.assertFalse(capture.exists())
        (commands / "cat").symlink_to(shutil.which("cat"))

        # Simulate a target that supplies mkfifo but whose chosen directory does not support it.
        utility = commands / "mkfifo"
        utility.unlink()
        utility.write_text("#!/bin/sh\nexit 1\n")
        utility.chmod(0o755)
        run = subprocess.run([*command, capture], env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertIn("FIFO", run.stderr)
        self.assertFalse(capture.exists())
        utility.unlink()
        utility.symlink_to(shutil.which("mkfifo"))

        with tempfile.TemporaryDirectory(dir=self.root) as directory:
            broken = Path(directory) / "relocated bad kit"
            shutil.copytree(self.kit, broken)
            target = broken / "share/shadowdeploy/ego_motion/bundle-platform.txt"
            target.write_text("other-os/other-architecture\n")
            run = subprocess.run(["/bin/sh", broken / "bin/compare.sh", capture],
                                 env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn("platform mismatch", run.stderr)
            target.write_text((kit / target.name).read_text())
            bad_worker = broken / "bin/motion-candidate"
            bad_worker.unlink()
            bad_worker.write_text("#!/missing-target-loader\n")
            bad_worker.chmod(0o755)
            run = subprocess.run(["/bin/sh", broken / "bin/compare.sh", capture],
                                 env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 2, run.stderr)
            self.assertIn("Candidate worker preflight failed", run.stderr)
            self.assertFalse(capture.exists())

        reference = kit / "reference.csv"
        records = reference.read_text().splitlines()
        if self.period_ms != 100:
            reference.write_text(records[0] + "\n" + "".join(
                f"{123 + i * self.period_ms * 1_000_000},{line.split(',')[1]}\n"
                for i, line in enumerate(records[1:])))
        result = subprocess.run([*command, capture], env=env, cwd=self.root, capture_output=True, text=True, timeout=25)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("comparison_report.py", result.stdout)
        report = json.loads(subprocess.check_output(
            [sys.executable, self.kit / "host/comparison_report.py", capture, "--json"]))
        self.assertEqual((report["verdict"], report["incumbent_receipts"]), ("eligible", len(records) - 1))
        self.assertFalse((capture / ".pipes").exists())
        self.assertEqual((capture / "source-timestamps.ns").read_text().splitlines(),
                         [line.split(",")[0] for line in reference.read_text().splitlines()[1:]])

    def test_invalid_trace_saved_inconclusive(self):
        capture = self.root / "invalid"
        run = subprocess.run([sys.executable, self.kit / "host/compare.py", self.root / "missing.csv", capture],
                             text=True, capture_output=True)
        self.assertEqual(run.returncode, 2)
        report = json.loads((capture / "comparison.json").read_bytes())
        self.assertEqual(report["verdict"], "incomplete")
        self.assertIn("Missing input file", report["error"])

    def test_healthy_and_late_semantic_failure(self):
        self.run_case("steady", [2.0] * 23)
        # Residual is about 1.3 m/s on either host, between the custom and shipped limits.
        jump = 18.0 if self.period_ms == 500 else 4.2
        self.run_case("jump", [2.0] * 19 + [jump] * 5, fault=20)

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

    def test_original_budget_rejects_a_stale_application_input(self):
        sys.path.insert(0, str(ROOT / "tools"))
        from live_range_example import monotonic_ns
        profile = self.root / "strict.conf"
        settings = (ROOT / "examples/temperature/profile.conf").read_text().replace("continuous", "observe")
        profile.write_text(test_schedule(settings, 100, 65))
        rd, wr = os.pipe()
        out_rd, out_wr = os.pipe()
        with os.fdopen(rd, "rb") as input_pipe, os.fdopen(out_wr, "wb") as sink:
            args = [BIN / "shadow-demo", "--config", profile, "--worker", BIN / "shadow-scalar-worker",
                    "--candidate-manifest", BIN / "temperature.manifest", "--stage-at", "3", "--samples", "8",
                    "--output-fd", str(out_wr), "--application-fd", str(rd)]
            p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, pass_fds=(rd, out_wr))
        with os.fdopen(wr, "wb") as producer, os.fdopen(out_rd, "rb") as receiver, p:
            self.assertEqual(json.loads(p.stdout.readline())["deadline_ms"], 65)
            stamp = monotonic_ns() - 100_000_000
            producer.write(f"scalar enclosure-temp-v1 1 {stamp} 20\n".encode())
            producer.flush()
            stdout, stderr = p.communicate(timeout=4)
            self.assertEqual(p.returncode, 5, stderr)
            self.assertEqual(json.loads(stdout.splitlines()[-1])["input_error"], "application_input_stale")
            self.assertEqual(receiver.read(), b"")

    def test_failed_broker_bounds_drain_after_receiver_readiness(self):
        profile = self.root / "stalled-receiver.conf"
        settings = (ROOT / "examples/temperature/profile.conf").read_text().replace("continuous", "observe")
        profile.write_text(test_schedule(settings, self.period_ms, self.period_ms - 25))
        trace = self.root / "stalled-receiver.csv"
        period_ns = self.period_ms * 1_000_000
        trace.write_text("source_ns,enclosure_temperature[degC]\n"
                         f"0,20\n{period_ns},20\n{2 * period_ns},20\n{8 * period_ns},20\n")

        receiver = self.root / "stalled-receiver"
        receiver.write_text(
            f"#!{sys.executable}\n"
            "import os, signal, sys, time\n"
            "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
            "os.write(3, b'ready\\n')\n"
            "os.close(3)\n"
            "print(sys.stdin.readline(), end='', flush=True)\n"
            "time.sleep(7)\n"
        )
        receiver.chmod(0o755)
        capture = self.root / "stalled-receiver-capture"
        run = subprocess.run(["sh", ROOT / "examples/run_comparison.sh", BIN / "shadow-demo",
                              receiver, profile, BIN / "shadow-scalar-worker",
                              BIN / "temperature.manifest", trace, capture],
                             text=True, capture_output=True, timeout=12)
        self.assertEqual(run.returncode, 5, run.stderr)
        self.assertIn("Timed out draining comparison evidence", run.stderr)
        self.assertFalse(list(capture.glob(".pipes.*")))
        rows = [json.loads(line) for line in (capture / "telemetry.jsonl").read_text().splitlines()]
        self.assertEqual(rows[-1]["input_error"], "application_input_timeout")
        receipt = json.loads((capture / "authority.receipts").read_text())
        self.assertEqual(receipt["sequence"], 1)

    def test_scalar_ingress_and_rejections(self):
        profile = self.root / "temperature.conf"
        settings = (ROOT / "examples/temperature/profile.conf").read_text().replace("continuous", "observe")
        period = 500 if sys.platform == "darwin" else 80
        profile.write_text(test_schedule(settings, period, 475 if sys.platform == "darwin" else 60))
        trace = self.root / "scalar.csv"
        header = "source_ns,enclosure_temperature[degC]"
        trace.write_text(header + "\n" + "".join(f"{i*period*1_000_000},20\n" for i in range(20)))
        result = self.root / "scalar"
        subprocess.run(["sh", ROOT / "examples/run_comparison.sh", BIN / "shadow-demo",
                        BIN / "shadow-receive-authority", profile, BIN / "shadow-scalar-worker",
                        BIN / "temperature.manifest", trace, result], check=True, timeout=25)
        out = subprocess.check_output([sys.executable, self.kit / "host/comparison_report.py", result, "--json"])
        self.assertEqual(json.loads(out)["incumbent_receipts"], 20)
        manifest = self.root / "wrong.manifest"
        incumbent = BIN / "shadow-scalar-worker"
        original = (BIN / "temperature.manifest").read_text()
        for key, value, reason in (
            ("contract", "wrong-v1:enclosure_temperature:degC", "manifest_contract_mismatch"),
            ("input_size", "7", "manifest_application_schema_mismatch"),
            ("architecture", "other", "manifest_target_mismatch"),
            ("executable", "./missing-worker", "manifest_executable_unavailable"),
        ):
            with self.subTest(key=key):
                contents = original.replace("./shadow-scalar-candidate", str(incumbent))
                manifest.write_text(re.sub(rf"(?m)^{key}=.*$", f"{key}={value}", contents))
                rejected = self.root / f"rejected-{key}"
                run = subprocess.run(["sh", ROOT / "examples/run_comparison.sh", BIN / "shadow-demo",
                                      BIN / "shadow-receive-authority", profile, incumbent, manifest, trace, rejected],
                                     text=True, capture_output=True, timeout=25)
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertIn(f"{manifest}: {reason}", run.stderr)
                self.assertFalse(rejected.exists())

        for data, error in [(header.replace("degC", "K")+"\n1,20\n", "unit mismatch"),
                            (header.replace("enclosure_temperature", "pressure")+"\n1,20\n", "unknown field 'pressure'"),
                            (header+"\n5,20\n4,20\n", "row 3: nonmonotonic source_ns"),
                            (header+"\n-1,20\n", "row 2: expected unsigned source_ns"),
                            (header+"\n1,nan\n", "finite")]:
            trace.write_text(data)
            run = subprocess.run([BIN / "shadow-demo", "--inspect-trace", profile, trace],
                                 text=True, capture_output=True)
            self.assertEqual(run.returncode, 2)
            self.assertIn(error, run.stderr)


class ScalarApplicationComparison(unittest.TestCase):
    def test_external_stateful_workers_and_application_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            app = root / "pressure app"
            shutil.copytree(ROOT / "examples/scalar_replay", app)
            incumbent = root / "incumbent"
            candidate = root / "candidate"
            for build, targets in ((incumbent, ["pressure-incumbent", "shadow-demo", "shadow-receive-authority"]),
                                   (candidate, ["pressure-candidate"])):
                subprocess.run([CMAKE, "-S", app, "-B", build, f"-DSHADOWDEPLOY_SOURCE={ROOT}",
                                "-DBUILD_TESTING=OFF"], check=True)
                subprocess.run([CMAKE, "--build", build, "--parallel", "2", "--target", *targets], check=True)

            profile, trace = app / "profile.conf", app / "recording.csv"
            capture = root / "result folder"
            run = ["sh", ROOT / "examples/run_comparison.sh", incumbent / "shadowdeploy/shadow-demo",
                   incumbent / "shadowdeploy/shadow-receive-authority", profile, "pressure-incumbent",
                   candidate / "pressure.manifest"]
            subprocess.run([*run, trace, capture], cwd=incumbent, check=True, timeout=20)
            report_command = [sys.executable, ROOT / "tools/comparison_report.py"]
            report = json.loads(subprocess.check_output([*report_command, capture, "--json"]))
            original = [int(row.split(",")[0]) for row in trace.read_text().splitlines()[1:]]
            provenance = (capture / "source-timestamps.ns").read_text().splitlines()
            self.assertEqual(list(map(int, provenance)), original)
            self.assertEqual((report["contract"], report["verdict"]), ("coolant-pressure-v1", "eligible"))
            self.assertEqual((report["delivery_status"], report["incumbent_receipts"]), ("pass", len(original)))
            self.assertGreater(report["candidate_samples_observed"], 0)
            self.assertGreater(report["max_decision_latency_ms"], 0)
            self.assertGreaterEqual(report["max_acquisition_to_receipt_ms"], report["max_decision_latency_ms"])
            receipts = [json.loads(row.split(" ", 1)[1])
                        for row in (capture / "authority.receipts").read_text().splitlines()]
            self.assertTrue(all(row["source"] == "baseline" and row["unit"] == "kPa" for row in receipts))
            self.assertEqual([row["value"] for row in receipts[:2]], [210, 210.75])
            self.assertEqual([row["rate_per_s"] for row in receipts[:2]], [0, 1.5])
            telemetry = [json.loads(row) for row in (capture / "telemetry.jsonl").read_text().splitlines()]
            samples = [row for row in telemetry if row["type"] == "sample"]
            origin = samples[0]["acquired_ns"]
            self.assertNotEqual(origin, original[0])
            self.assertEqual([row["acquired_ns"] - origin for row in samples], [t - original[0] for t in original])
            self.assertTrue(any((row.get("candidate") or {}).get("value") != row["baseline"]["value"]
                                for row in samples if (row.get("candidate") or {}).get("value") is not None))

            gapped = root / "gap.csv"
            lines = trace.read_text().splitlines()
            gapped.write_text("\n".join(lines[:4] + [f"{original[3] + 2_000_000_000},213"]) + "\n")
            stopped = root / "gap"
            failed = subprocess.run([*run, gapped, stopped], cwd=incumbent, capture_output=True, text=True, timeout=15)
            self.assertEqual(failed.returncode, 5, failed.stderr)
            report = subprocess.run([*report_command, stopped, "--json"], capture_output=True, text=True)
            self.assertEqual(report.returncode, 2, report.stderr)
            details = json.loads(report.stdout)
            self.assertEqual(details["verdict"], "incomplete")
            self.assertEqual(details["incumbent_receipts"], 3)
            self.assertEqual(details["first_failure"]["sequence"], 4)
            self.assertEqual(details["first_failure"]["reason"], "application_input_timeout")
            self.assertEqual(details["first_failure"]["recording_source_ns"], original[3] + 2_000_000_000)


class ReplayInputTiming(unittest.TestCase):
    def test_producer_stop_preserves_acquisition_wait_with_or_without_probes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profile = root / "observe.conf"
            profile.write_text((ROOT / "examples/temperature/profile.conf").read_text().replace("continuous", "observe"))
            trace = root / "stop.csv"
            trace.write_text("source_ns,enclosure_temperature[degC]\n123,22\n30000000123,23\n")
            ready = root / "ready"
            ready.touch()
            for probes in ([], ["--input-timing"]):
                with self.subTest(probes=bool(probes)), subprocess.Popen(
                    [BIN / "shadow-demo", "--replay-trace", profile, trace, ready, *probes],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                ) as producer:
                    try:
                        self.assertTrue(select.select([producer.stdout], [], [], 4)[0])
                        self.assertTrue(producer.stdout.readline().startswith(b"scalar enclosure-temp-v1 1 "))
                        producer.terminate()
                        output, diagnostics = producer.communicate(timeout=4)
                        self.assertEqual(producer.returncode, 130 if probes else -signal.SIGTERM, diagnostics)
                        self.assertEqual(output, b"")
                        self.assertEqual(b"replay_input_timing" in diagnostics, bool(probes))
                    finally:
                        if producer.poll() is None:
                            producer.kill()

    def test_timeout_retains_both_sides_and_arrival_override_is_explicit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = (ROOT / "examples/temperature/profile.conf").read_text().replace("continuous", "observe")
            settings = test_schedule(settings, 500, 475)
            strict = root / "strict.conf"
            relaxed = root / "arrival-only.conf"
            strict.write_text(settings)
            relaxed.write_text(settings + "observation_input_wait_ms=900\n")
            trace = root / "gap.csv"
            source_times = [123, 500_000_123, 1_000_000_123, 2_250_000_123]
            trace.write_text("source_ns,enclosure_temperature[degC]\n" +
                             "".join(f"{stamp},22\n" for stamp in source_times))

            def records(path, kind):
                return [json.loads(line) for line in path.read_text().splitlines() if kind in line]

            broker_args = root / "broker-args"
            wrapper = root / "broker"
            wrapper.write_text('''#!/bin/sh
case "$1" in
    --replay-trace|--config) printf '%s %s\\n' "$1" "$#" >> "$BROKER_ARGS" ;;
esac
exec "$REAL_BROKER" "$@"
''')
            wrapper.chmod(0o755)
            env = dict(os.environ, SHADOW_COMPARISON_TIMING="1", BROKER_ARGS=str(broker_args),
                       REAL_BROKER=str(BIN / "shadow-demo"))
            command = ["sh", ROOT / "examples/run_comparison.sh", wrapper, BIN / "shadow-receive-authority"]
            workers = [BIN / "shadow-scalar-worker", BIN / "temperature.manifest", trace]
            for profile, expected_status, wait_ms in ((strict, 5, 500), (relaxed, 0, 900)):
                result = root / profile.stem
                broker_args.write_text("")
                run = subprocess.run([*command, profile, *workers, result], env=env, capture_output=True,
                                     text=True, timeout=10)
                self.assertEqual(run.returncode, expected_status, run.stderr)
                self.assertCountEqual(broker_args.read_text().splitlines(), ["--replay-trace 5", "--config 15"])
                rows = [json.loads(line) for line in (result / "telemetry.jsonl").read_text().splitlines()]
                producer = records(result / "producer.log", "replay_input_timing")
                broker = records(result / "broker.log", "application_input_timing")
                self.assertEqual([row["source_ns"] for row in producer], source_times)
                self.assertEqual([row["sequence"] for row in broker], [1, 2, 3, 4])
                self.assertEqual((rows[0]["period_ms"], rows[0]["deadline_ms"], rows[0]["ipc_budget_ms"],
                                  rows[0]["input_wait_ms"], rows[0]["first_input_wait_ms"]),
                                 (500, 475, 356.25, wait_ms, 1000))
                self.assertEqual(broker[0]["receive_deadline_ns"] - broker[0]["receive_start_ns"], 1_000_000_000)
                self.assertEqual(broker[-1]["receive_deadline_ns"] - broker[-1]["receive_start_ns"], wait_ms * 1_000_000)
                for sent, received in zip(producer[:3], broker[:3]):
                    self.assertEqual(sent["result"], "written")
                    self.assertLessEqual(sent["scheduled_ns"], sent["wake_ns"])
                    self.assertLessEqual(sent["wake_ns"], sent["write_begin_ns"])
                    self.assertLessEqual(sent["write_begin_ns"], received["frame_completed_ns"])
                    self.assertLessEqual(received["frame_completed_ns"], received["admission_ns"])
                    self.assertLessEqual(received["admission_ns"], received["receive_return_ns"])
                    self.assertEqual(received["acquired_ns"], sent["scheduled_ns"])
                if expected_status:
                    self.assertEqual(broker[-1]["error"], "application_input_timeout")
                    self.assertIsNone(broker[-1]["frame_completed_ns"])
                    self.assertLess(broker[-1]["receive_deadline_ns"], producer[-1]["scheduled_ns"])
                    self.assertEqual(producer[-1]["result"], "stopped_before_wake")
                    self.assertEqual(rows[-1]["delivered_outputs"], 3)
                else:
                    self.assertIsNone(broker[-1]["error"])
                    self.assertEqual(producer[-1]["result"], "written")
                    self.assertEqual(rows[-1]["delivered_outputs"], 4)
                self.assertEqual(len((result / "authority.receipts").read_text().splitlines()),
                                 rows[-1]["delivered_outputs"])
                report = json.loads(subprocess.check_output([sys.executable,
                    ROOT / "examples/ego_motion/replay_timing.py", result, "--sequence", "4"]))
                self.assertEqual((report["source_gap_ms"], report["input_wait_ms"]), (1250, wait_ms))
                self.assertEqual(report["producer"], producer[-1])
                self.assertEqual(report["broker"], broker[-1])

            broker_args.write_text("")
            env.pop("SHADOW_COMPARISON_TIMING")
            for profile, status, delivered in ((strict, 5, 3), (relaxed, 0, 4)):
                broker_args.write_text("")
                plain = root / f"untraced-{profile.stem}"
                run = subprocess.run([*command, profile, *workers, plain], env=env, capture_output=True,
                                     text=True, timeout=10)
                self.assertEqual(run.returncode, status, run.stderr)
                self.assertCountEqual(broker_args.read_text().splitlines(), ["--replay-trace 4", "--config 14"])
                self.assertFalse(records(plain / "producer.log", "replay_input_timing"))
                self.assertFalse(records(plain / "broker.log", "application_input_timing"))
                rows = [json.loads(line) for line in (plain / "telemetry.jsonl").read_text().splitlines()]
                summary = rows[-1]
                acquired = [row["acquired_ns"] for row in rows if row.get("type") == "sample"]
                self.assertEqual([stamp - acquired[0] for stamp in acquired],
                                 [stamp - source_times[0] for stamp in source_times[:delivered]])
                self.assertEqual(summary["input_error"], "application_input_timeout" if status else None)
                self.assertEqual(summary["delivered_outputs"], delivered)
                self.assertEqual(len((plain / "authority.receipts").read_text().splitlines()), delivered)


if __name__ == "__main__":
    unittest.main()

"""Check startup settings and the range demo's field residual policy."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

BUILD = Path(sys.argv.pop(1)).resolve()


class FieldConfig(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = self.root / "service.conf"

    def run_demo(self, *args, before_config=()):
        return subprocess.run(
            [str(BUILD / "shadow-demo"), "--worker", str(BUILD / "shadow-worker"),
             *before_config, "--config", str(self.config), *args],
            capture_output=True, text=True, timeout=5,
        )

    def test_cli_overrides_file_regardless_of_order(self):
        self.config.write_text(
            "# Service profile\n\n period_ms = 80\n deadline_ms = 50\n"
            "qualification_samples=2\nprobation_samples=3\n"
            "residual_allowance_m=0.025\nresidual_excess_samples=2\nresidual_demo_lag=false\n"
        )
        result = self.run_demo("--samples", "1", "--scenario", "promote",
                               "--qualify", "4", before_config=("--period-ms", "90"))
        self.assertEqual(result.returncode, 0, result.stderr)
        meta = json.loads(result.stdout.splitlines()[0])
        self.assertEqual(
            {key: meta[key] for key in (
                "period_ms", "deadline_ms", "qualification_samples", "probation_samples",
                "residual_allowance_m", "residual_excess_samples", "residual_demo_lag")},
            {"period_ms": 90, "deadline_ms": 50, "qualification_samples": 4, "probation_samples": 3,
             "residual_allowance_m": 0.025, "residual_excess_samples": 2, "residual_demo_lag": False},
        )

    def test_bad_settings_fail_before_worker_or_telemetry(self):
        for content, expected in [
            ("residual_allowance_m=NaN", "residual_allowance_m"),
            ("residual_allowance_m=inf", "residual_allowance_m"),
            ("residual_allowance_m=-0.1", "residual_allowance_m"),
            ("residual_allowance_m=25mm", "residual_allowance_m"),
            ("residual_excess_samples=0", "residual_excess_samples"),
            ("residual_excess_samples=1.5", "residual_excess_samples"),
            ("residual_excess_samples=1000001", "residual_excess_samples"),
            ("residual_excess_samples=1\nresidual_excess_samples=2", "duplicate"),
            ("residual_demo_lag=yes", "residual_demo_lag"),
            ("residual_allowance_mm=25", "unknown key"),
            ("period_ms 80", "expected key=value"),
            ("period_ms=25\ndeadline_ms=25", "deadline"),
        ]:
            with self.subTest(content=content):
                self.config.write_text(content + "\n")
                result = self.run_demo("--worker", str(self.root / "missing"), "--samples", "1")
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, "")
                self.assertIn(expected, result.stderr)
        self.config.unlink()
        result = self.run_demo("--samples", "1")
        self.assertEqual(result.returncode, 2)
        self.assertIn("cannot open config", result.stderr)

    def test_small_absolute_residual_without_demo_lag(self):
        trace = self.root / "ramp-mm.txt"
        trace.write_text("1000\n1020\n1040\n1060\n1060\n1060\n")
        for lag in ("true", "false"):
            with self.subTest(lag=lag):
                self.config.write_text(
                    "period_ms=80\ndeadline_ms=50\nresidual_allowance_m=0.01\n"
                    f"residual_excess_samples=2\nresidual_demo_lag={lag}\n"
                )
                result = self.run_demo("--samples", "6", "--scenario", "promote",
                                       "--sensor-trace", str(trace))
                rows = [json.loads(line) for line in result.stdout.splitlines()]
                self.assertEqual(result.returncode, 0 if lag == "true" else 3, result.stderr)
                if lag == "true":
                    self.assertEqual(rows[-1]["outputs"], 6)
                else:
                    self.assertEqual(rows[-2]["sequence"], 3)
                    self.assertEqual(rows[-2]["reason"], "baseline_measurement_residual_exceeded")
                    self.assertEqual(rows[-1]["outputs"], 2)

    def test_strict_profile_applies_during_background_replay(self):
        trace = self.root / "constant-mm.txt"
        trace.write_text("1000\n" * 10)
        manifest = self.root / "offset.manifest"
        manifest.write_text((BUILD / "candidate.manifest").read_text().replace(
            "executable=./shadow-candidate", f"executable={BUILD / 'shadow-candidate'}"
        ).replace("mode=good", "mode=offset").replace("replay_samples=16", "replay_samples=2"))
        self.config.write_text(
            "period_ms=100\ndeadline_ms=70\nresidual_allowance_m=0.01\n"
            "residual_excess_samples=1\nresidual_demo_lag=false\n"
        )
        result = self.run_demo("--samples", "10", "--candidate-manifest", str(manifest),
                               "--stage-at", "3", "--sensor-trace", str(trace))
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        failed = next(row for row in rows if row.get("event") == "preparation_failed")
        self.assertEqual(failed["reason"], "replay_measurement_residual_exceeded")
        self.assertEqual(failed["replayed"], 0)
        self.assertEqual(rows[-1]["outputs"], 10)


if __name__ == "__main__":
    unittest.main()

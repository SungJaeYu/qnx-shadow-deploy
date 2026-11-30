"""Exercise a host observation trial with a read-only copy of a live producer."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
BUILD = Path(sys.argv.pop(1)).resolve()
sys.path.insert(0, str(ROOT / "examples"))
sys.path.insert(0, str(ROOT / "tools"))
from comparison_report import build_report
from live_range_example import monotonic_ns
from run_application import run
from verify_output_receipts import read_receipts


class ObserveComparison(unittest.TestCase):
    period_ms = 500 if sys.platform == "darwin" else 250
    deadline_ms = period_ms - 25

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="shadow-observe-", dir="/tmp")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.profile = self.root / "observe.conf"
        settings = (ROOT / "examples/temperature/profile.conf").read_text()
        # Leave fallback margin at the extended functional test cadence.
        settings = settings.replace("maximum_step=1", "maximum_step=2")
        self.profile.write_text(settings.replace("deployment=continuous", "deployment=observe"))
        self.arm = self.root / "arm-fault"

    def manifest(self, mode):
        fields = dict(line.split("=", 1) for line in (BUILD / "temperature.manifest").read_text().splitlines())
        fields.update(artifact=mode, executable=str(BUILD / "observation-worker"), replay_samples="2",
                      argc="1", arg_0=mode)
        path = self.root / (mode + ".manifest")
        path.write_text("".join(f"{key}={value}\n" for key, value in fields.items()))
        return path

    def observe(self, count, respond, expected_status=0, *, until_stopped=False, drop_copies=None):
        input_rd, input_wr = os.pipe()
        output_rd, output_wr = os.pipe()
        receipt_path = self.root / "authority.receipts"
        operational, missing_copies = [], []
        stop_source = threading.Event()

        def source():
            # Stand-in for a service with its own output path. Export only a
            # copy of each acquisition using a best-effort diagnostic write.
            os.set_blocking(input_wr, False)
            for sequence in range(1, count + 1):
                stamp = monotonic_ns()
                sample = 22.0 + sequence * 0.01
                operational.append((sequence, sample))
                try:
                    if drop_copies is not None and drop_copies.is_set():
                        missing_copies.append(sequence)
                    else:
                        os.write(input_wr, f"scalar enclosure-temp-v1 {sequence} {stamp} {sample:.2f}\n".encode("ascii"))
                except (BrokenPipeError, BlockingIOError):
                    missing_copies.append(sequence)
                if sequence < count and stop_source.wait(self.period_ms / 1000):
                    return

        workload = ["--until-stopped"] if until_stopped else ["--samples", str(count)]
        command = [BUILD / "shadow-demo", "--config", self.profile, "--worker", BUILD / "shadow-scalar-worker",
                   "--application-fd", str(input_rd), "--output-fd", str(output_wr), "--control-stdin",
                   "--period-ms", str(self.period_ms), "--deadline-ms", str(self.deadline_ms),
                   "--qualify", "2", *workload]
        rows = []
        with os.fdopen(input_rd, "rb") as input_pipe, os.fdopen(input_wr, "wb"):
            with os.fdopen(output_rd, "rb") as output_pipe, os.fdopen(output_wr, "wb") as output_writer, \
                    receipt_path.open("w") as receipt_stream, tempfile.TemporaryFile(mode="w+") as diagnostics, \
                    subprocess.Popen([BUILD / "shadow-receive-authority"], stdin=output_rd, stdout=receipt_stream) as receiver, \
                    subprocess.Popen(command, pass_fds=(input_rd, output_wr), cwd=self.root,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=diagnostics, text=True) as broker:
                input_pipe.close()
                output_pipe.close()
                output_writer.close()
                producer = threading.Thread(target=source)
                watchdog = threading.Timer(count * self.period_ms / 1000 + 10, broker.kill)
                watchdog.start()
                try:
                    for line in broker.stdout:
                        row = json.loads(line)
                        rows.append(row)
                        if row["type"] == "meta":
                            producer.start()
                        respond(row, broker)
                    status = broker.wait(timeout=5)
                    diagnostics.seek(0)
                    self.assertEqual(status, expected_status, diagnostics.read())
                    self.assertEqual(receiver.wait(timeout=5), 0)
                except BaseException:
                    stop_source.set()
                    raise
                finally:
                    watchdog.cancel()
                    if broker.poll() is None:
                        broker.kill()
                        broker.wait(timeout=5)
                    if receiver.poll() is None:
                        receiver.kill()
                    if producer.ident is not None:
                        producer.join(timeout=5)

        (self.root / "telemetry.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        report = build_report(self.root)
        receipts = [row for _, row in read_receipts(receipt_path)]
        self.assertEqual(rows[0]["deployment"], "observe")
        self.assertEqual(rows[-1]["delivered_outputs"], len(receipts))
        self.assertEqual(report["delivery_status"], "fail" if expected_status == 5 else "pass")
        self.assertEqual(report["incumbent_receipts"], len(receipts))
        self.assertEqual([entry[0] for entry in operational], list(range(1, count + 1)))
        self.assertEqual([(r["sequence"], r["value"]) for r in receipts],
                         [(sequence, round(value, 2)) for sequence, value in operational[:len(receipts)]])
        self.assertEqual({(r["source"], r["output_artifact"], r["output_generation"]) for r in receipts},
                         {("baseline", "baseline", 0)})
        return rows, report, missing_copies

    def test_live_faults_cancellation_retry_and_incumbent_authority(self):
        # Seed a real durable incumbent first. Observe has its own profile,
        # never receives the durable directory, and leaves it untouched.
        state = self.root / "state"
        run(BUILD, "temperature", self.root, durable=state, initialize=True,
            timing=(self.period_ms, self.deadline_ms))
        current = state / "current"
        original = (current.stat().st_ino, current.read_bytes())
        stages = ("semantic", "slow", "disconnect", "cancel", "healthy")
        manifests = [self.manifest(mode) for mode in stages]
        stage_index = -1
        stage_at = 3

        def respond(row, process):
            nonlocal stage_index, stage_at
            if row["type"] != "sample":
                return
            sequence, event = row["sequence"], row["event"]
            if sequence == stage_at and stage_index + 1 < len(manifests):
                stage_index += 1
                print(f"stage {manifests[stage_index]}", file=process.stdin, flush=True)
            if event == "candidate_ready" and stages[stage_index] in stages[:3]:
                self.arm.touch()
            if event == "candidate_eligible" and stages[stage_index] == "cancel":
                print("cancel", file=process.stdin, flush=True)
            if event in ("candidate_rejected", "candidate_cancelled"):
                self.arm.unlink(missing_ok=True)
                stage_at = sequence + 2

        rows, report, missing = self.observe(40, respond)
        events = [(r["generation"], r["event"], r["reason"]) for r in rows
                  if r["type"] == "sample" and r["event"] in ("candidate_rejected", "candidate_cancelled", "candidate_eligible")]
        self.assertEqual(events, [
            (1, "candidate_rejected", "value_step_exceeded"),
            (2, "candidate_rejected", "deadline_exceeded"),
            (3, "candidate_rejected", "worker_disconnected"),
            (4, "candidate_eligible", "qualification_passed"),
            (4, "candidate_cancelled", "operator_cancelled"),
            (5, "candidate_eligible", "qualification_passed"),
        ])
        slow = next(r for r in rows if r["type"] == "sample" and r["reason"] == "deadline_exceeded")
        self.assertLess(slow["decision_latency_ms"], slow["candidate"]["latency_ms"])
        self.assertEqual(report["verdict"], "eligible")
        self.assertGreater(report["candidate_samples_observed"], 0)
        self.assertIsInstance(report["skipped_nominal_slots"], int)
        self.assertEqual(report["incumbent_receipts"], 40)
        self.assertFalse(missing)
        self.assertEqual((current.stat().st_ino, current.read_bytes()), original)

    def test_explicit_stop_keeps_live_source_independent(self):
        def stop_after_first_sample(row, process):
            if row["type"] == "sample" and row["sequence"] == 1:
                process.terminate()

        rows, report, missing = self.observe(6, stop_after_first_sample, 130, until_stopped=True)
        self.assertTrue(rows[-1]["interrupted"])
        self.assertIsNone(rows[-1]["input_error"])
        self.assertEqual(report["verdict"], "insufficient_evidence")
        self.assertTrue(report["interrupted"])
        self.assertIn("Broker received a stop signal.", report["lines"])
        self.assertEqual(report["incumbent_receipts"], 1)
        self.assertTrue(missing)

    def test_input_gap_reported_after_candidate_rejection(self):
        path = self.manifest("semantic")
        drop_copies = threading.Event()

        def respond(row, process):
            if row["type"] != "sample":
                return
            if row["sequence"] == 3:
                print(f"stage {path}", file=process.stdin, flush=True)
            if row["event"] == "candidate_ready":
                self.arm.touch()
            if row["event"] == "candidate_rejected":
                drop_copies.set()

        rows, report, missing = self.observe(12, respond, 5, drop_copies=drop_copies)
        self.assertEqual(rows[-1]["input_error"], "application_input_timeout")
        self.assertEqual(missing[0], report["acquired_inputs"] + 1)
        self.assertEqual(report["first_failure"]["reason"], "value_step_exceeded")
        self.assertEqual(report["input_error"], "application_input_timeout")
        self.assertIn(f"Input stopped before sequence {missing[0]} (application_input_timeout).", report["lines"])


if __name__ == "__main__":
    unittest.main()

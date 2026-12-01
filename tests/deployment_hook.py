"""Verify local hook results against a running broker with stdin disconnected."""
import json
import math
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest


BUILD = Path(sys.argv.pop(1)).resolve()
DEFAULT_HOOK_TIMEOUT_MS = 4000
DEFAULT_DEADLINE_MS = 40
LIFECYCLE_TIMING = {"period_ms": 200, "deadline_ms": 150}
LIFECYCLE_HOOK_TIMEOUT_MS = 8000
POST_COMMIT_SAMPLES = 10


class DeploymentHook(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="shc-", dir="/tmp")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.endpoint = self.root / "control"
        self.template = dict(line.split("=", 1) for line in
                             (BUILD / "candidate.manifest").read_text().splitlines())
        self.template.update(executable=str(BUILD / "shadow-candidate"), replay_samples="4")
        self.log = self.root / "broker.log"
        self.output = open(self.log, "w")
        self.addCleanup(self.output.close)

    def manifest(self, filename, **changes):
        fields = {**self.template, **changes}
        path = self.root / filename
        path.write_text("".join(f"{key}={value}\n" for key, value in fields.items()))
        return path

    def broker(self, stdout=None, control_stdin=False, *, period_ms=50, deadline_ms=DEFAULT_DEADLINE_MS,
               authority_fd=None, wait_for_ready=True, worker=BUILD / "shadow-worker", phase_log=None):
        command = [str(BUILD / "shadow-demo"), "--worker", str(worker),
                   "--control-socket", str(self.endpoint), "--samples", "240", "--period-ms", str(period_ms),
                   "--deadline-ms", str(deadline_ms), "--qualify", "3", "--probation", "20"]
        if control_stdin:
            command += ["--control-stdin"]
        if authority_fd is not None:
            command += ["--output-fd", str(authority_fd)]
        if phase_log is not None:
            command += ["--phase-timing"]
        broker = subprocess.Popen(command, stdin=subprocess.PIPE if control_stdin else subprocess.DEVNULL,
                                  stdout=self.output if stdout is None else stdout,
                                  stderr=phase_log,
                                  pass_fds=() if authority_fd is None else (authority_fd,))
        if broker.stdin:
            self.addCleanup(broker.stdin.close)
        self.addCleanup(self.stop, broker)
        if stdout is None and wait_for_ready:
            self.wait_for(lambda r: r.get("sequence") == 8, broker=broker)
        return broker

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)

    def wait_for(self, condition, *, broker=None):
        deadline = time.monotonic() + 4
        last_sample = {}
        terminal = {}
        with self.log.open() as log:
            while time.monotonic() < deadline:
                offset = log.tell()
                line = log.readline()
                if line.endswith("\n"):
                    row = json.loads(line)
                    if condition(row):
                        return row
                    if row["type"] == "sample":
                        last_sample = row
                    elif row["type"] == "summary":
                        terminal = row
                else:
                    log.seek(offset)
                    time.sleep(0.01)
        self.fail(
            f"broker did not reach the expected event, exit={broker.poll() if broker else None}, "
            f"last sequence={last_sample.get('sequence')}, event={last_sample.get('event')}, "
            f"reason={last_sample.get('reason')}, phase={terminal.get('phase')}, "
            f"input_error={terminal.get('input_error')}, output_error={terminal.get('output_delivery_error')}"
        )

    def hook(self, path, timeout_ms=DEFAULT_HOOK_TIMEOUT_MS):
        env = dict(os.environ, SHADOW_CONTROL_SOCKET=str(self.endpoint))
        return subprocess.Popen([str(BUILD / "shadowctl"), "deploy", str(path), "--wait",
                                 "--timeout-ms", str(timeout_ms)],
                                env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True)

    def outcome(self, process, code, outcome, generation, reason, owner):
        stdout, _ = process.communicate(timeout=10)
        self.assertEqual(process.returncode, code, stdout)
        self.assertEqual(json.loads(stdout), dict(outcome=outcome, generation=generation,
                                                  reason=reason, active_owner=owner))

    def timed_broker(self, **options):
        with (self.root / "broker.stderr").open("w") as diagnostics:
            return self.broker(phase_log=diagnostics, **options)

    def append_commit_diagnostics(self, broker):
        exit_before_collection = broker.poll()
        stopped_for_diagnostics = False
        if exit_before_collection is None:
            # A hook may deliver a terminal result before the broker flushes its summary.
            try:
                broker.wait(timeout=0.25)
            except subprocess.TimeoutExpired:
                stopped_for_diagnostics = True
                self.stop(broker)

        rows = [json.loads(line) for line in self.log.read_text().splitlines(keepends=True)
                if line.endswith("\n")]
        samples = [row for row in rows if row["type"] == "sample"][-3:]
        summary = next((row for row in reversed(rows) if row["type"] == "summary"), None)
        phase_rows, other_stderr = {}, []
        for line in (self.root / "broker.stderr").read_text().splitlines():
            if line.startswith('{"type":"phase_timing"'):
                phase = json.loads(line)
                phase_rows[phase["sequence"]] = phase
            else:
                other_stderr.append(line)

        def offsets(record, origin):
            if record is None:
                return None
            return {key: None if value is None else value - origin
                    for key, value in record.items()
                    if key.endswith("_ns") and (value is not None or key.startswith("promise_publish_"))}

        for sample in samples:
            phase = phase_rows.get(sample["sequence"])
            if phase is None:
                continue
            acquired_ns = phase["acquired_ns"]
            sample["phase_timing_offsets_from_acquisition_ns"] = {
                "broker": offsets(phase, acquired_ns),
                "baseline": offsets(phase["baseline"], acquired_ns),
                "candidate": offsets(phase["candidate"], acquired_ns),
            }

        print("Commit failure broker diagnostics " + json.dumps({
            "command": broker.args,
            "exit_before_collection": exit_before_collection,
            "stopped_for_diagnostics": stopped_for_diagnostics,
            "exit": broker.returncode,
            "last_samples": samples,
            "terminal_summary": summary,
            "stderr_tail": other_stderr[-3:],
        }), file=sys.stderr)

    def expect_commit(self, broker, path, generation, timeout_ms=DEFAULT_HOOK_TIMEOUT_MS):
        process = self.hook(path, timeout_ms)
        self.addCleanup(self.stop, process)
        try:
            self.outcome(process, 0, "committed", generation, "probation_passed", "candidate")
        except (AssertionError, ValueError, subprocess.TimeoutExpired):
            try:
                self.append_commit_diagnostics(broker)
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                print(f"Could not collect broker diagnostics: {error}", file=sys.stderr)
            raise

    def wait_for_commit_continuity(self, broker, generation, deadline_ms):
        commit_sequence = None
        expected_sequence = None
        deadline_ns = deadline_ms * 1_000_000

        def committed_window(row):
            nonlocal commit_sequence, expected_sequence
            if row["type"] == "summary":
                self.fail(f"broker stopped before generation {generation} continuity completed: "
                          f"phase={row.get('phase')}, input_error={row.get('input_error')}, "
                          f"output_error={row.get('output_delivery_error')}, next sequence={expected_sequence}")
            if row["type"] != "sample":
                return False
            if commit_sequence is None:
                if row["generation"] != generation or row["event"] != "candidate_committed":
                    return False
                commit_sequence = expected_sequence = row["sequence"]

            latency_ns = row["decision_offset_ns"] - row["acquired_offset_ns"]
            detail = (f"generation {generation}, expected sequence {expected_sequence}, "
                      f"observed {row['sequence']}, phase={row['phase']}, source={row['source']}, "
                      f"candidate_check={row['candidate_check']}, event={row['event']}, "
                      f"reason={row['reason']}, decision={latency_ns} ns, "
                      f"deadline={deadline_ns} ns, skipped={row['skipped_nominal_slots']}")
            self.assertEqual(row["sequence"], expected_sequence, detail)
            self.assertEqual(row["generation"], generation, detail)
            self.assertEqual(row["phase"], "committed", detail)
            self.assertEqual(row["source"], "candidate", detail)
            self.assertNotEqual(row["event"], "output_stopped", detail)
            self.assertEqual(row["candidate_check"], "ok", detail)
            self.assertIn(type(row["output"]), (int, float), detail)
            self.assertTrue(math.isfinite(row["output"]), detail)
            self.assertEqual(row["output"], (row["candidate"] or {}).get("position"), detail)
            self.assertFalse(row["publication_miss"], detail)
            self.assertGreaterEqual(latency_ns, 0, detail)
            self.assertLessEqual(latency_ns, deadline_ns, detail)
            expected_sequence += 1
            return row["sequence"] == commit_sequence + POST_COMMIT_SAMPLES

        try:
            self.wait_for(committed_window, broker=broker)
        except AssertionError:
            try:
                self.append_commit_diagnostics(broker)
            except (OSError, ValueError, subprocess.TimeoutExpired) as error:
                print(f"Could not collect continuity diagnostics: {error}", file=sys.stderr)
            raise

    def test_reject_rollback_retry_commit_and_refusal(self):
        # Give sanitized workers headroom on shared CI hosts so this tests
        # crash rollback without a competing IPC timeout.
        broker = self.timed_broker(**LIFECYCLE_TIMING)
        lifecycle_timeout_ms = 8000
        bad = self.manifest("bad protocol.manifest", protocol=1)
        crash = self.manifest("crash.manifest", mode="crash", fault_after=25)
        good = self.manifest("good.manifest")
        self.outcome(self.hook(bad), 2, "rejected", 1, "manifest_protocol_mismatch", "baseline")
        with self.hook(crash, lifecycle_timeout_ms) as pending:
            self.wait_for(lambda r: r.get("generation") == 2 and r.get("event") == "candidate_promoted")
            self.outcome(self.hook(good), 4, "refused", None, "deployment_busy", "candidate")
            self.outcome(pending, 3, "rolled_back", 2, "worker_disconnected", "baseline")
        self.expect_commit(broker, good, 3, lifecycle_timeout_ms)
        self.outcome(self.hook(bad), 4, "refused", None, "deployment_already_committed", "candidate")
        self.assertFalse(any(json.loads(line).get("generation") == 4
                             for line in self.log.read_text().splitlines() if line.endswith("}")))
        self.wait_for_commit_continuity(broker, 3, deadline_ms=LIFECYCLE_TIMING["deadline_ms"])

    def test_wait_deadline_keeps_acknowledged_generation_and_does_not_cancel(self):
        broker = self.broker()
        good = self.manifest("good.manifest")
        self.outcome(self.hook(good, 300), 5, "unknown", 1, "timeout", None)
        self.wait_for(lambda r: r.get("generation") == 1 and r.get("event") == "candidate_committed",
                      broker=broker)
        self.outcome(self.hook(good), 4, "refused", None, "deployment_already_committed", "candidate")

    def test_contact_loss_after_acceptance(self):
        broker = self.broker()
        with self.hook(self.manifest("good.manifest")) as pending:
            self.wait_for(lambda r: r.get("event") == "candidate_promoted")
            self.stop(broker)
            self.outcome(pending, 5, "unknown", 1, "contact_lost", None)
        self.assertFalse(self.endpoint.exists())
        self.outcome(self.hook(self.root / "good.manifest"), 5, "unknown", None, "broker_unreachable", None)

    def test_full_stdout_pipe_does_not_block_local_deployment(self):
        # A range reply that is still pending at incumbent selection earns no
        # promotion credit. Give the real candidate time to reply first so
        # this test measures telemetry backpressure instead of worker ordering.
        reader, writer = os.pipe()
        self.addCleanup(os.close, reader)
        self.addCleanup(os.close, writer)
        os.set_blocking(writer, False)
        for chunk in (b"x" * 4096, b"x"):
            try:
                while True:
                    os.write(writer, chunk)
            except BlockingIOError:
                pass
        os.set_blocking(writer, True)
        source, sink = os.pipe()
        baseline = []
        last_receipt = {}
        replay_ready = threading.Event()

        def drain_authority():
            with os.fdopen(source) as stream:
                for line in stream:
                    record = json.loads(line)
                    last_receipt.update(sequence=record["sequence"], source=record["source"])
                    if record["source"] == "baseline" and len(baseline) < 4:
                        baseline.append(record["sequence"])
                        if len(baseline) == 4:
                            replay_ready.set()

        drain = threading.Thread(target=drain_authority, daemon=True)
        drain.start()
        self.addCleanup(drain.join, 3)
        phase_path = self.root / "phase.log"
        try:
            with phase_path.open("w") as phase_log:
                broker = self.broker(stdout=writer, authority_fd=sink, worker=BUILD / "shadow-paced-incumbent",
                                     phase_log=phase_log, **LIFECYCLE_TIMING)
        finally:
            os.close(sink)
        try:
            self.assertTrue(replay_ready.wait(4), "four baseline receipts not observed")
            self.assertEqual(baseline, [1, 2, 3, 4])
            # The prefilled telemetry pipe remains unread while authority is drained.
            with self.hook(self.manifest("good.manifest"), LIFECYCLE_HOOK_TIMEOUT_MS) as process:
                self.outcome(process, 0, "committed", 1, "probation_passed", "candidate")
        except AssertionError as error:
            status = broker.poll()
            self.stop(broker)
            diagnostics = "\n".join(phase_path.read_text().splitlines()[-2:])
            self.fail(f"{error}\nlast authority receipt={last_receipt.copy()}, broker exit={status}\n{diagnostics}")

    def test_completed_preparation_rejection_reserves_generation_until_reported(self):
        broker = self.timed_broker(control_stdin=True)
        bad = self.manifest("bad.manifest", protocol=1)
        good = self.manifest("good.manifest")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as first:
            first.settimeout(2)
            first.connect(str(self.endpoint))
            first.sendall(os.fsencode(bad) + b"\n")
            with first.makefile("rb") as replies:
                self.assertEqual(replies.readline(), b"a 1\n")
                # Both ingress paths reach the next boundary after the quick manifest failure.
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as second:
                    second.settimeout(2)
                    second.connect(str(self.endpoint))
                    second.sendall(os.fsencode(good) + b"\n")
                    broker.stdin.write(b"stage " + os.fsencode(good) + b"\n")
                    broker.stdin.flush()
                    with second.makefile("rb") as next_replies:
                        code, result = next_replies.readline().split(maxsplit=1)
                        self.assertEqual(code, b"4")
                        self.assertEqual(json.loads(result), dict(outcome="refused", generation=None,
                                                                  reason="deployment_busy", active_owner="baseline"))
                code, result = replies.readline().split(maxsplit=1)
                self.assertEqual(code, b"2")
                self.assertEqual(json.loads(result), dict(outcome="rejected", generation=1,
                                                          reason="manifest_protocol_mismatch", active_owner="baseline"))
        self.wait_for(lambda r: r.get("event") == "command_rejected" and r.get("generation") == 1)
        self.expect_commit(broker, good, 2)
        self.wait_for_commit_continuity(broker, 2, deadline_ms=DEFAULT_DEADLINE_MS)

    def test_fragmented_request_isolated_from_next_client(self):
        broker = self.broker(wait_for_ready=False, **LIFECYCLE_TIMING)
        good = self.manifest("good.manifest")

        def latest_sample():
            for line in reversed(self.log.read_text().splitlines(keepends=True)):
                if line.endswith("\n"):
                    row = json.loads(line)
                    if row.get("type") == "sample":
                        return row
            return {}

        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(2)
            try:
                self.wait_for(lambda row: row.get("sequence") == 8)
                client.connect(str(self.endpoint))
            except (OSError, AssertionError) as error:
                last = latest_sample()
                raise self.failureException(
                    f"fragmented request startup failed: {error}, broker exit={broker.poll()}, "
                    f"last sequence={last.get('sequence')}, event={last.get('event')}, reason={last.get('reason')}"
                ) from error
            path = os.fsencode(good)
            client.sendall(path[:2])
            last_sequence = latest_sample()["sequence"]
            self.wait_for(lambda r: r.get("sequence", 0) >= last_sequence + 2)
            client.sendall(path[2:] + b"\n")
            with client.makefile("rb") as replies:
                self.assertEqual(replies.readline(), b"a 1\n")
                self.outcome(self.hook(good), 4, "refused", None, "deployment_busy", "baseline")
                # Terminal commit follows replay, qualification and 20 probation samples.
                client.settimeout(LIFECYCLE_HOOK_TIMEOUT_MS / 1000)
                self.assertEqual(replies.readline().split(maxsplit=1)[0], b"0")


if __name__ == "__main__":
    unittest.main()

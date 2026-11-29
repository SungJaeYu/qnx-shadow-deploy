"""Exercise the split output interface against real workers and POSIX pipes."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from live_range_example import monotonic_ns
from verify_output_receipts import assess_receipts


DEMO, WORKER = (str(Path(value).resolve()) for value in sys.argv[1:3])
del sys.argv[1:3]
COMMAND = [DEMO, "--worker", WORKER, "--samples", "8", "--scenario", "rollback",
           "--qualify", "2", "--probation", "4", "--period-ms", "100", "--deadline-ms", "75"]


@contextmanager
def pipe():
    reader, writer = os.pipe()
    with os.fdopen(reader, "rb", buffering=0) as source, os.fdopen(writer, "wb", buffering=0) as sink:
        yield source, sink


def records(data):
    return [json.loads(line) for line in data.splitlines()]


def fill(sink):
    os.set_blocking(sink.fileno(), False)
    written = 0
    for chunk in (b"x" * 512, b"x"):
        while True:
            count = sink.write(chunk)
            if count is None:
                break
            written += count
    return written


class OutputDelivery(unittest.TestCase):
    def controlled_worker(self, directory):
        worker = Path(directory) / "controlled-worker"
        release = Path(directory) / "release"
        worker.write_text(
            f"#!{sys.executable}\n"
            "from pathlib import Path\n"
            "import struct, sys, time\n"
            "baseline = sys.argv[1] == 'baseline'\n"
            "fault = int(sys.argv[2])\n"
            f"release = Path({str(release)!r})\n"
            "send = sys.stdout.buffer.write\n"
            "flush = sys.stdout.buffer.flush\n"
            "send(struct.pack('=IHHii', 0x53484457, 2, 1, -1, 0)); flush()\n"
            "while data := sys.stdin.buffer.read(32):\n"
            "    _, _, _, seq, acquired, position = struct.unpack('=IHHQQd', data)\n"
            "    if baseline and sys.argv[0].endswith('delayed-baseline-worker'):\n"
            "        time.sleep(0.02)\n"
            "    elif not baseline and seq == 1 and sys.argv[0].endswith('controlled-worker'):\n"
            "        while not release.exists(): time.sleep(0.001)\n"
            "        position = float('nan')\n"
            "    if sys.argv[1] == 'crash' and seq >= fault: sys.exit(42)\n"
            "    send(struct.pack('=IHHQQdd', 0x53484457, 2, 3, seq, acquired, position, 0))\n"
            "    send(bytes.fromhex('a9471fc3e6852d72')); flush()\n"
        )
        worker.chmod(0o755)
        return worker, release

    def run_demo(self, sink, *, command=COMMAND, extra=(), stdout=subprocess.PIPE):
        fd = sink.fileno()
        return subprocess.run(command + ["--output-fd", str(fd), *extra], pass_fds=(fd,),
                              stdin=subprocess.DEVNULL, stdout=stdout, stderr=subprocess.PIPE, timeout=5)

    def check_write_phases(self, stderr, outcomes):
        phases = [json.loads(line) for line in stderr.splitlines() if line.startswith(b'{"type":"phase_timing"')]
        self.assertEqual([row["sequence"] for row in phases], list(range(1, len(outcomes) + 1)))
        self.assertEqual([row["authority_write_outcome"] for row in phases], outcomes)
        for row, outcome in zip(phases, outcomes):
            start, end = row["authority_write_start_ns"], row["authority_write_end_ns"]
            if outcome is None:
                self.assertIsNone(start)
                self.assertIsNone(end)
            else:
                self.assertLessEqual(row["selected_ns"], start)
                self.assertLessEqual(start, end)
                self.assertLessEqual(end, row["flush_start_ns"])
        return phases

    def test_delivers_exactly_the_selected_sources_through_rollback(self):
        with tempfile.TemporaryDirectory() as directory, pipe() as (source, sink):
            worker, _ = self.controlled_worker(directory)
            worker = worker.rename(worker.with_name("delayed-baseline-worker"))
            # This verifies ownership and delivery ordering. The Python worker's
            # short sleep can overshoot substantially on shared macOS runners.
            command = COMMAND + ["--worker", str(worker), "--period-ms", "400", "--deadline-ms", "300"]
            result = self.run_demo(sink, command=command, extra=("--phase-timing",))
            sink.close()
            authority = records(source.read())
        self.assertEqual(result.returncode, 0, result.stderr)
        telemetry = records(result.stdout)
        self.assertEqual(len(authority), 8)
        self.assertEqual([row["sequence"] for row in authority], list(range(1, 9)))
        self.assertEqual([row["source"] for row in authority],
                         ["baseline", "baseline", "candidate", "candidate"] + ["baseline"] * 4)
        samples = telemetry[1:-1]
        self.assertEqual([row["sequence"] for row in samples], list(range(1, 9)))
        for actual, sample in zip(authority, samples):
            self.assertEqual(actual["type"], "authoritative_output")
            self.assertEqual(actual["schema"], 1)
            self.assertEqual(actual["producer_run_id"], telemetry[0]["producer_run_id"])
            self.assertEqual(actual["position_m"], sample["output"])
            self.assertEqual(actual["source"], sample["source"])
            self.assertEqual(actual["source"], sample["authority_source"])
            self.assertNotIn("authority_event", sample)
            self.assertTrue(sample["output_delivered"])
        self.assertEqual(telemetry[-1]["selected_outputs"], 8)
        self.assertEqual(telemetry[-1]["delivered_outputs"], 8)
        self.assertEqual(telemetry[-1]["authority_source"], "baseline")
        self.assertEqual(telemetry[-1]["telemetry_records_dropped"], 0)
        phases = self.check_write_phases(result.stderr, ["accepted"] * 8)
        origin = telemetry[-1]["timing_origin_ns"]
        for timing, output, sample in zip(phases, authority, samples):
            self.assertLessEqual(timing["authority_write_end_ns"], output["deadline_ns"])
            self.assertEqual(origin + sample["acquired_offset_ns"], timing["acquired_ns"])
            self.assertEqual(origin + sample["decision_offset_ns"], timing["selected_ns"])
            self.assertEqual(timing["acquired_ns"] + 300_000_000, output["deadline_ns"])

    def test_late_consumer_receipt_fails_after_on_time_authority_write(self):
        deadline_ms = 300
        command = COMMAND + ["--samples", "1", "--period-ms", "400", "--deadline-ms", str(deadline_ms)]
        with pipe() as (source, sink):
            result = self.run_demo(sink, command=command, extra=("--phase-timing",))
            sink.close()
            self.assertEqual(result.returncode, 0, result.stderr)
            # Keep the FIFO open and leave the single record queued past its deadline.
            time.sleep((deadline_ms + 1) / 1000)
            data = source.read()
            received_ns = monotonic_ns()
        telemetry = records(result.stdout)
        _, sample, summary = telemetry
        self.assertEqual((sample["sequence"], sample["source"]), (1, "baseline"))
        self.assertFalse(sample["publication_miss"])
        self.assertTrue(sample["output_delivered"])
        self.assertEqual((summary["selected_outputs"], summary["delivered_outputs"]), (1, 1))
        output, = records(data)
        self.assertEqual((output["sequence"], output["source"], output["position_m"]),
                         (sample["sequence"], sample["source"], sample["output"]))
        phases = self.check_write_phases(result.stderr, ["accepted"])
        self.assertLessEqual(phases[0]["authority_write_end_ns"], output["deadline_ns"])
        self.assertGreater(received_ns, output["deadline_ns"])

        report = assess_receipts(telemetry, [(received_ns, output)], phases)
        self.assertEqual(report["received_outputs"], 1)
        self.assertEqual(report["missing_receipts"], 0)
        self.assertEqual(report["late_receipts"], 1)
        self.assertEqual(report["absolute_late_receipts"], 1)
        self.assertEqual(report["receiver"], "fail")
        self.assertEqual(report["status"], "fail")

    def test_pending_shadow_is_drained_after_baseline_reaches_authority_pipe(self):
        with tempfile.TemporaryDirectory() as directory, pipe() as (source, sink):
            worker, release = self.controlled_worker(directory)
            fd = sink.fileno()
            command = [DEMO, "--worker", str(worker), "--scenario", "promote", "--samples", "2",
                       "--period-ms", "500", "--deadline-ms", "400", "--output-fd", str(fd), "--phase-timing"]
            with subprocess.Popen(command, pass_fds=(fd,), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
                sink.close()
                try:
                    self.assertTrue(select.select([source], [], [], 2)[0])
                    first = json.loads(source.readline())
                    self.assertEqual((first["sequence"], first["source"]), (1, "baseline"))
                finally:
                    release.touch()
                stdout, stderr = process.communicate(timeout=3)
            self.assertEqual(process.returncode, 0, stderr)
            self.assertEqual([row["source"] for row in records(source.read())], ["baseline"])
        meta, sample, following, summary = records(stdout)
        self.assertEqual(sample["event"], "candidate_rejected")
        self.assertEqual(sample["reason"], "non_finite_output")
        self.assertTrue(sample["shadow_qualification_omitted"])
        self.assertEqual(summary["shadow_qualification_omissions"], 1)
        self.assertEqual(following["baseline_pid"], meta["baseline_pid"])
        self.assertEqual(following["candidate_pid"], -1)
        phase, _ = self.check_write_phases(stderr, ["accepted", "accepted"])
        self.assertLess(phase["authority_write_start_ns"], phase["candidate"]["ipc_end_ns"])
        with self.assertRaises(ProcessLookupError):
            os.kill(sample["candidate_pid"], 0)

    def test_full_authority_pipe_stops_after_the_first_attempt(self):
        with pipe() as (source, sink):
            fill(sink)
            result = self.run_demo(sink, extra=("--phase-timing",))
            sink.close()
            self.assertEqual(set(source.read()), {ord("x")})
        self.assertEqual(result.returncode, 4, result.stderr)
        _, sample, summary = records(result.stdout)
        self.assertEqual(sample["phase"], "failed")
        self.assertEqual(sample["source"], "baseline")
        self.assertIsNotNone(sample["output"])
        self.assertFalse(sample["output_delivered"])
        self.assertEqual(sample["authority_source"], "none")
        self.assertEqual(sample["authority_event"], "output_stopped")
        self.assertEqual(sample["output_delivery_error"], "output_pipe_full")
        self.assertEqual(summary["authority_source"], "none")
        self.assertEqual(summary["output_delivery_error"], "output_pipe_full")
        self.assertEqual(summary["selected_outputs"], 1)
        self.assertEqual(summary["delivered_outputs"], 0)
        self.assertEqual(summary["unprocessed_inputs"], 7)
        self.assertIn(b"output_pipe_full", result.stderr)
        self.assertIn(b"last_selected_sequence=1 last_delivered_sequence=0", result.stderr)
        self.check_write_phases(result.stderr, ["rejected"])

    def test_closed_authority_pipe_stops_on_commit_selection(self):
        period_ms = 200

        def read_row(stream):
            self.assertTrue(select.select([stream], [], [], 3)[0], "timed out waiting for a broker row")
            line = stream.readline()
            self.assertTrue(line, "broker closed its stream before emitting a row")
            return json.loads(line)

        with tempfile.TemporaryDirectory() as directory, pipe() as (source, sink), pipe() as (inputs, producer):
            worker, _ = self.controlled_worker(directory)
            worker = worker.rename(worker.with_name("delayed-baseline-worker"))
            output_fd, input_fd = sink.fileno(), inputs.fileno()
            command = [DEMO, "--worker", str(worker), "--scenario", "promote", "--samples", "10",
                       "--qualify", "1", "--probation", "2", "--period-ms", str(period_ms),
                       "--deadline-ms", "160", "--live-range-fd", str(input_fd),
                       "--output-fd", str(output_fd), "--phase-timing"]
            with subprocess.Popen(command, pass_fds=(output_fd, input_fd), bufsize=0,
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE) as process:
                sink.close()
                inputs.close()
                try:
                    self.assertEqual(read_row(process.stdout)["type"], "meta")
                    acquired_ns = 0

                    def send_input(sequence):
                        nonlocal acquired_ns
                        wait_ns = acquired_ns + period_ms * 1_000_000 - monotonic_ns()
                        if wait_ns > 0:
                            time.sleep(wait_ns / 1_000_000_000)
                        acquired_ns = monotonic_ns()
                        producer.write(f"mm {sequence} {acquired_ns} 10250\n".encode())

                    # Give shadowing multiple chances to observe ready candidate replies.
                    # A missed zero-wait check can delay promotion without invalidating the test.
                    for sequence in range(1, 10):
                        send_input(sequence)
                        selected = read_row(process.stdout)
                        self.assertEqual(selected["sequence"], sequence)
                        receipt = read_row(source)
                        self.assertEqual(receipt["sequence"], sequence)
                        if selected["event"] == "candidate_promoted":
                            self.assertEqual(selected["phase"], "probation")
                            self.assertEqual(receipt["source"], "candidate")
                            break
                    else:
                        self.fail("candidate never reached probation")

                    source.close()
                    send_input(sequence + 1)
                    stdout, stderr = process.communicate(timeout=3)
                finally:
                    if process.poll() is None:
                        process.kill()
        self.assertEqual(process.returncode, 4, stderr)
        commit_selection, summary = records(stdout)
        self.assertEqual(commit_selection["sequence"], sequence + 1)
        self.assertEqual(commit_selection["phase"], "failed")
        self.assertEqual(commit_selection["event"], "candidate_committed")
        self.assertEqual(commit_selection["source"], "candidate")
        self.assertEqual(commit_selection["authority_event"], "output_stopped")
        self.assertEqual(commit_selection["authority_source"], "none")
        self.assertEqual(commit_selection["output_delivery_error"], "output_reader_disconnected")
        self.assertEqual(summary["phase"], "failed")
        self.assertEqual(summary["authority_source"], "none")
        self.assertEqual(summary["output_delivery_error"], "output_reader_disconnected")
        self.assertEqual(summary["selected_outputs"], sequence + 1)
        self.assertEqual(summary["delivered_outputs"], sequence)
        self.assertIn(b"output_reader_disconnected", stderr)
        self.assertIn(f"last_selected_sequence={sequence + 1} last_delivered_sequence={sequence}".encode(), stderr)
        self.check_write_phases(stderr, ["accepted"] * sequence + ["rejected"])

    def test_full_or_closed_telemetry_pipe_does_not_stall_authority(self):
        for closed in (False, True):
            with self.subTest(closed=closed), pipe() as (source, sink), pipe() as (log, log_sink):
                if closed:
                    log.close()
                else:
                    fill(log_sink)
                result = self.run_demo(sink, extra=("--phase-timing",), stdout=log_sink)
                sink.close()
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual([row["sequence"] for row in records(source.read())], list(range(1, 9)))
                self.assertIn(b"telemetry_records_dropped=10", result.stderr)
                self.check_write_phases(result.stderr, ["accepted"] * 8)

    def test_telemetry_reader_resumes_without_malformed_rows(self):
        with pipe() as (source, sink), pipe() as (log, log_sink):
            filler_bytes = fill(log_sink)
            fd = sink.fileno()
            with subprocess.Popen(COMMAND + ["--output-fd", str(fd)], pass_fds=(fd,),
                                  stdout=log_sink, stderr=subprocess.PIPE) as process:
                log_sink.close()
                sink.close()
                first = []
                for _ in range(2):
                    self.assertTrue(select.select([source], [], [], 3)[0])
                    first.append(json.loads(source.readline()))
                self.assertEqual([row["sequence"] for row in first], [1, 2])
                chunks = []
                while True:
                    self.assertTrue(select.select([log], [], [], 3)[0])
                    chunk = log.read(4096)
                    if not chunk:
                        break
                    chunks.append(chunk)
                _, stderr = process.communicate(timeout=3)
            self.assertEqual(process.returncode, 0, stderr)
            self.assertEqual([row["sequence"] for row in first + records(source.read())],
                             list(range(1, 9)))
        received = b"".join(chunks)
        self.assertEqual(received[:filler_bytes], b"x" * filler_bytes)
        telemetry_bytes = received[filler_bytes:]
        self.assertTrue(telemetry_bytes.endswith(b"\n"))
        telemetry = records(telemetry_bytes)
        self.assertGreaterEqual(len(telemetry), 2)
        self.assertEqual(telemetry[-2]["sequence"], 8)
        self.assertEqual(telemetry[-1]["type"], "summary")
        self.assertEqual(telemetry[-1]["delivered_outputs"], 8)
        self.assertEqual(telemetry[-1]["authority_source"], "baseline")
        self.assertGreater(telemetry[-1]["telemetry_records_dropped"], 0)

    def test_rejects_invalid_output_descriptor_and_aliases(self):
        with pipe() as (source, sink):
            invalid = self.run_demo(source)
            aliased_stdout = self.run_demo(sink, stdout=sink)
            aliased_stderr = subprocess.run(COMMAND + ["--output-fd", str(sink.fileno())],
                                            pass_fds=(sink.fileno(),), stdout=subprocess.PIPE,
                                            stderr=sink, timeout=5)
            sink.close()
            self.assertEqual(source.read(), b"")
        for result in (invalid, aliased_stdout, aliased_stderr):
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertFalse(result.stdout)

    def test_help_and_parser_errors_cannot_write_to_aliased_authority(self):
        for stream in ("stdout", "stderr"):
            for case in ("help", "malformed-option", "malformed-descriptor", "duplicate"):
                with self.subTest(stream=stream, case=case), pipe() as (source, sink):
                    fd = str(sink.fileno())
                    args = {
                        "help": ["--help", "--output-fd", fd],
                        "malformed-option": ["--samples", "invalid", "--output-fd", fd],
                        "malformed-descriptor": ["--output-fd", fd + "invalid"],
                        "duplicate": ["--output-fd", "99", "--output-fd", fd],
                    }[case]
                    stdio = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, stream: sink}
                    result = subprocess.run([DEMO, *args], pass_fds=(sink.fileno(),),
                                            timeout=5, **stdio)
                    sink.close()
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertEqual(source.read(), b"")

    def test_requires_one_decimal_descriptor_above_standard_streams(self):
        for value in ("", "-1", "+3", " 3", "3 ", "3x", "0", "1", "2", "999999999999"):
            with self.subTest(value=value):
                result = subprocess.run(COMMAND + ["--output-fd", value], capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertFalse(result.stdout)
        with pipe() as (source, sink):
            result = self.run_demo(sink, extra=("--output-fd", str(sink.fileno())))
            sink.close()
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertIn(b"must appear only once", result.stderr)
            self.assertFalse(result.stdout)
            self.assertEqual(source.read(), b"")

    def test_nonpipe_stdout_requires_explicit_telemetry_off(self):
        with pipe() as (source, sink), tempfile.TemporaryFile() as log:
            rejected = self.run_demo(sink, stdout=log)
            self.assertEqual(rejected.returncode, 2, rejected.stderr)
            self.assertIn(b"--no-telemetry", rejected.stderr)
            delivered = self.run_demo(sink, extra=("--no-telemetry", "--phase-timing"), stdout=log)
            sink.close()
            self.assertEqual(delivered.returncode, 0, delivered.stderr)
            self.assertEqual(len(records(source.read())), 8)
            self.assertEqual(log.tell(), 0)
            self.check_write_phases(delivered.stderr, ["accepted"] * 8)

    def test_authority_writer_is_closed_before_worker_execution(self):
        with tempfile.TemporaryDirectory() as directory, pipe() as (source, sink):
            worker = Path(directory) / "worker-probe"
            fd = sink.fileno()
            identity = os.fstat(fd)
            worker.write_text(
                f"#!{sys.executable}\n"
                "import os, sys\n"
                "try:\n"
                f"    info = os.fstat({fd})\n"
                "except OSError:\n"
                "    pass\n"
                "else:\n"
                f"    if (info.st_dev, info.st_ino) == {(identity.st_dev, identity.st_ino)!r}:\n"
                "        sys.exit('authority writer inherited')\n"
                f"os.execv({WORKER!r}, [{WORKER!r}, *sys.argv[1:]])\n"
            )
            worker.chmod(0o755)
            result = self.run_demo(sink, command=COMMAND + ["--worker", str(worker)])
            sink.close()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(len(records(source.read())), 8)

    def test_missed_decision_has_no_authority_record(self):
        with tempfile.TemporaryDirectory() as directory, pipe() as (source, sink):
            worker = Path(directory) / "worker-stop"
            worker.write_text(
                f"#!{sys.executable}\n"
                "import os, signal, subprocess, sys, time\n"
                f"with subprocess.Popen([{WORKER!r}, *sys.argv[1:]], stdin=subprocess.PIPE) as child:\n"
                "    if os.read(0, 1):\n"
                "        parent = os.getppid()\n"
                "        os.kill(parent, signal.SIGSTOP)\n"
                "        try:\n"
                "            time.sleep(0.15)\n"
                "        finally:\n"
                "            os.kill(parent, signal.SIGCONT)\n"
                "    child.stdin.close()\n"
            )
            worker.chmod(0o755)
            command = [DEMO, "--worker", str(worker), "--control-stdin", "--samples", "3",
                       "--period-ms", "200", "--deadline-ms", "100"]
            result = self.run_demo(sink, command=command, extra=("--phase-timing",))
            sink.close()
            self.assertEqual(source.read(), b"")
        self.assertEqual(result.returncode, 3, result.stderr)
        telemetry = records(result.stdout)
        self.assertTrue(telemetry[1]["publication_miss"])
        self.assertEqual(telemetry[1]["reason"], "decision_deadline_exceeded")
        self.assertFalse(telemetry[1]["output_delivered"])
        self.assertEqual(telemetry[-1]["selected_outputs"], 0)
        self.assertEqual(telemetry[-1]["delivered_outputs"], 0)
        self.check_write_phases(result.stderr, [None])


if __name__ == "__main__":
    unittest.main()

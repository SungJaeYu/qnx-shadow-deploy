#!/usr/bin/env python3
from array import array
import fcntl
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import termios
import time
import unittest


BUILD = Path(sys.argv.pop(1)).resolve()
PERIOD_MS = 150
DEADLINE_MS = 100


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from live_range_example import monotonic_ns
from verify_qnx_logs import validate_continuity


def frame(sequence, acquired_ns=None, range_mm=10250):
    if acquired_ns is None:
        acquired_ns = monotonic_ns()
    return f"mm {sequence} {acquired_ns} {range_mm}\n".encode()


class LiveRangeTest(unittest.TestCase):
    def run_broker(self, produce, samples=3, split=True, *, period_ms=PERIOD_MS,
                   deadline_ms=DEADLINE_MS, producer_timing=None):
        input_read, input_write = os.pipe()
        output_read, output_write = os.pipe()
        options = ["--output-fd", str(output_write)] if split else []
        inherited = (input_read, output_write) if split else (input_read,)
        with subprocess.Popen(
            [BUILD / "shadow-demo", "--worker", BUILD / "shadow-worker",
             "--scenario", "promote", "--samples", str(samples), "--period-ms", str(period_ms),
             "--deadline-ms", str(deadline_ms), "--phase-timing", "--live-range-fd",
             str(input_read), *options],
            pass_fds=inherited, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        ) as broker:
            if producer_timing is None:
                os.close(input_read)
            os.close(output_write)
            with os.fdopen(input_write, "wb", buffering=0) as writer, os.fdopen(output_read, "rb") as output:
                def consumed_fragment(cutoff_ns):
                    # This extra reader only observes queue depth and never
                    # consumes data. It masks EPIPE while held, so also check
                    # the child status before and during the bounded wait.
                    unread = array("i", [0])
                    while broker.poll() is None and monotonic_ns() < cutoff_ns:
                        fcntl.ioctl(input_read, termios.FIONREAD, unread, True)
                        if unread[0] == 0:
                            consumed_ns = monotonic_ns()
                            if consumed_ns < cutoff_ns and broker.poll() is None:
                                return consumed_ns
                            break
                        time.sleep(.001)
                    raise TimeoutError("broker exited or the fragment was not consumed before the observation timeout")

                try:
                    producer_failure = None
                    try:
                        if not select.select([broker.stdout], [], [], 4)[0]:
                            raise TimeoutError("broker did not emit startup metadata")
                        line = broker.stdout.readline()
                        if not line:
                            raise BrokenPipeError("broker exited before startup metadata")
                        meta = json.loads(line)
                        self.assertEqual(meta["input_source"], "live-range-mm")
                        self.assertEqual(meta["release_policy"], "acquisition-relative")
                        self.assertNotIn("guarded_release_proof", meta)
                        if producer_timing is None:
                            produce(writer)
                        else:
                            produce(writer, consumed_fragment)
                    except (BrokenPipeError, TimeoutError) as error:
                        producer_failure = error
                    finally:
                        if producer_timing is not None:
                            os.close(input_read)

                    try:
                        events, errors = broker.communicate(timeout=4)
                    except subprocess.TimeoutExpired as error:
                        broker.kill()
                        events, errors = broker.communicate()
                        if producer_failure is None:
                            producer_failure = error
                    rows = [json.loads(line) for line in events.splitlines()]
                    for row in rows:
                        self.assertNotIn("previous_work_completed_offset_ns", row)
                    diagnostics = errors.decode()
                    if producer_failure is not None or (broker.returncode and producer_timing is not None):
                        summary = next((row for row in reversed(rows) if row["type"] == "summary"), None)
                        diagnostics += (f"\nproducer: {producer_failure}; broker exit: {broker.returncode}"
                                        f"\nproducer timings: {producer_timing}; broker summary: {summary}")
                    if producer_failure is not None:
                        self.fail(diagnostics)
                    return (broker.returncode, rows, diagnostics, [json.loads(line) for line in output])
                finally:
                    if broker.poll() is None:
                        broker.kill()

    def test_fragmentation_and_original_acquisition_budget(self):
        acquired = []
        producer_timing = []

        def produce(writer, consumed_fragment):
            # The observer may wait across a release and receive interval.
            prefix_timeout_ns = 3 * PERIOD_MS * 1_000_000
            for sequence, mm in enumerate((10250, 10275, 10300), 1):
                # Queue only the record header. The broker reads it at its own
                # release. Sample the acquisition clock before sending the
                # timestamp fragment, then verify that it was read separately
                # from the range value.
                prefix = f"mm {sequence} ".encode()
                timing = {"sequence": sequence, "prefix_start_ns": monotonic_ns()}
                producer_timing.append(timing)
                writer.write(prefix)
                timing["prefix_written_ns"] = monotonic_ns()
                timing["prefix_consumed_ns"] = consumed_fragment(timing["prefix_start_ns"] + prefix_timeout_ns)
                stamp = monotonic_ns()
                acquired.append(stamp)
                timing["acquired_ns"] = stamp
                timestamp = f"{stamp} ".encode()
                writer.write(timestamp)
                timing["timestamp_written_ns"] = monotonic_ns()
                cutoff_ns = stamp + DEADLINE_MS * 750_000
                timing["timestamp_consumed_ns"] = consumed_fragment(cutoff_ns)
                writer.write(f"{mm}\n".encode())
                timing["suffix_written_ns"] = monotonic_ns()

        code, events, errors, _ = self.run_broker(produce, split=False, producer_timing=producer_timing)
        self.assertEqual(code, 0, errors)
        rows = events[:-1]
        self.assertEqual([row["sequence"] for row in rows], [1, 2, 3])
        self.assertEqual([row["input"] for row in rows], [10.25, 10.275, 10.3])
        self.assertEqual([row["acquired_ns"] for row in rows], acquired)
        self.assertTrue(all(row["truth"] is None for row in rows))
        self.assertTrue(all(row["baseline"]["position"] is not None and
                            row["candidate"]["position"] is not None for row in rows))
        acquired.clear()
        producer_timing.clear()
        code, events, errors, authority = self.run_broker(produce, producer_timing=producer_timing)
        self.assertEqual(code, 0, errors)
        summary = events[-1]
        self.assertEqual([row["sequence"] for row in authority], [1, 2, 3])
        self.assertEqual([row["deadline_ns"] for row in authority],
                         [stamp + DEADLINE_MS * 1000000 for stamp in acquired])
        self.assertEqual(summary["delivered_outputs"], 3)
        self.assertIsNone(summary["input_error"])

    def test_fresh_queued_and_sparse_records_keep_producer_timestamps(self):
        period_ms, deadline_ms = 1000, 900
        period_ns = period_ms * 1_000_000
        margin_ns = period_ns // 4
        acquired = []

        def produce(writer):
            first_ns = monotonic_ns()
            queued_ns = first_ns + period_ns - margin_ns
            sparse_ns = queued_ns + period_ns + margin_ns
            acquired.extend((first_ns, queued_ns, sparse_ns))
            for sequence, stamp in enumerate(acquired, 1):
                # Model fixed acquisition timestamps. A late producer wake-up
                # delays the pipe write without shifting the measurement.
                remaining_ns = stamp - monotonic_ns()
                while remaining_ns > 0:
                    time.sleep(remaining_ns / 1e9)
                    remaining_ns = stamp - monotonic_ns()
                writer.write(frame(sequence, stamp))

        code, rows, errors, _ = self.run_broker(produce, split=False,
                                                 period_ms=period_ms, deadline_ms=deadline_ms)
        self.assertEqual(code, 0, errors)
        self.assertEqual([row["acquired_ns"] for row in rows[:-1]], acquired)
        self.assertEqual(rows[1]["scheduled_release_offset_ns"] - rows[1]["acquired_offset_ns"], margin_ns)
        self.assertEqual(rows[1]["release_lateness_ms"], 0)
        self.assertEqual(rows[2]["acquired_offset_ns"] - rows[2]["scheduled_release_offset_ns"], margin_ns)
        meta = {"period_ms": period_ms, "deadline_ms": deadline_ms, "requested_inputs": 3,
                "input_source": "live-range-mm", "release_policy": "acquisition-relative"}
        self.assertTrue(validate_continuity(meta, rows[-1], rows[:-1]))

    def test_invalid_streams_produce_no_output(self):
        cases = (
            ("invalid_units", lambda w: w.write(b"m 1 100 10\n")),
            ("invalid_record", lambda w: w.write(frame(1, range_mm=-1))),
            ("invalid_record", lambda w: w.write(frame(1, acquired_ns=2**64))),
            ("out_of_range", lambda w: w.write(frame(1, range_mm=1000001))),
            ("sequence", lambda w: w.write(frame(2))),
            ("timestamp_order", lambda w: w.write(frame(1, acquired_ns=0))),
            ("future", lambda w: w.write(frame(1, acquired_ns=monotonic_ns() + 10**9))),
            ("stale", lambda w: w.write(frame(1, acquired_ns=monotonic_ns() - 10**9))),
            ("oversize", lambda w: w.write(b"x" * 64)),
            ("missing", lambda w: None),
            ("partial_timeout", lambda w: w.write(b"mm 1 ")),
            ("disconnected", lambda w: w.close()),
            ("truncated", lambda w: (w.write(b"mm 1 "), w.close())),
        )
        for reason, produce in cases:
            with self.subTest(reason=reason):
                code, rows, errors, authority = self.run_broker(produce)
                self.assertEqual(code, 5, errors)
                self.assertEqual(authority, [])
                self.assertEqual(len(rows), 1)
                self.assertEqual(rows[0]["input_error"], "live_range_" + reason)
                self.assertEqual(rows[0]["phase"], "failed")
                self.assertEqual(rows[0]["unprocessed_inputs"], 3)
                self.assertIn("expected_sequence=1", errors)

    def test_stops_after_initial_output_on_reused_timestamp(self):
        def produce(writer):
            stamp = monotonic_ns()
            writer.write(frame(1, stamp))
            writer.write(frame(2, stamp))

        code, rows, errors, authority = self.run_broker(produce)
        self.assertEqual(code, 5, errors)
        self.assertEqual([row["sequence"] for row in authority], [1])
        self.assertEqual(rows[-1]["input_error"], "live_range_timestamp_order")
        self.assertEqual(rows[-1]["unprocessed_inputs"], 2)
        self.assertIn("expected_sequence=2", errors)

    def test_rejects_regular_file_and_write_only_descriptors(self):
        read_fd, write_fd = os.pipe()
        try:
            with Path(__file__).open("rb") as regular:
                for fd in (regular.fileno(), write_fd):
                    result = subprocess.run(
                        [BUILD / "shadow-demo", "--live-range-fd", str(fd)],
                        pass_fds=(fd,), capture_output=True, timeout=3,
                    )
                    self.assertEqual(result.returncode, 2)
                    self.assertIn(b"dedicated read-only pipe", result.stderr)
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_rejects_stderr_alias_before_writing(self):
        read_fd, write_fd = os.pipe()
        try:
            for options in ([], ["--help"], ["--invalid-option"]):
                result = subprocess.run(
                    [BUILD / "shadow-demo", *options, "--live-range-fd", str(read_fd)],
                    pass_fds=(read_fd,), stdout=subprocess.PIPE, stderr=write_fd, timeout=3,
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
            os.set_blocking(read_fd, False)
            with self.assertRaises(BlockingIOError):
                os.read(read_fd, 1)
        finally:
            os.close(read_fd)
            os.close(write_fd)

    def test_rejects_read_write_alias(self):
        read_fd, write_fd = os.pipe()
        try:
            result = subprocess.run([BUILD / "shadow-demo", "--live-range-fd", str(read_fd),
                                     "--output-fd", str(write_fd), "--no-telemetry"],
                                    pass_fds=(read_fd, write_fd), capture_output=True, timeout=3)
            self.assertEqual(result.returncode, 2)
            self.assertIn(b"separate input pipe", result.stderr)
        finally:
            os.close(read_fd)
            os.close(write_fd)


if __name__ == "__main__":
    unittest.main()

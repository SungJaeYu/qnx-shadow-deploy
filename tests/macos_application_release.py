"""Check that macOS readiness preserves application release and receive deadlines."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile

source = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(source / "tools"))
from live_range_example import monotonic_ns

PERIOD_NS = 500_000_000
build = Path(sys.argv[1]).resolve()


def exercise(directory, case):
    read_fd, write_fd = os.pipe()
    output_read, output_write = os.pipe()
    with subprocess.Popen(
        [str(build / "shadow-demo"), "--worker", str(build / "shadow-scalar-worker"),
         "--config", str(source / "examples/temperature/profile.conf"),
         "--control-socket", str(directory / "control"), "--period-ms", "500",
         "--deadline-ms", "480", "--samples", "2", "--application-fd", str(read_fd),
         "--output-fd", str(output_write), "--phase-timing"],
        pass_fds=(read_fd, output_write), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ) as broker:
        os.close(read_fd)
        os.close(output_write)
        try:
            assert select.select([broker.stdout], [], [], 3)[0], f"{case}: broker readiness timed out"
            meta = broker.stdout.readline()
            assert meta, (case, broker.poll(), broker.stderr.read().strip())
            assert json.loads(meta)["type"] == "meta", case
            acquired = monotonic_ns()
            # Backdate the first synthetic frame by half a period so neither writer
            # sleep nor clock rounding is needed to place frame two before release.
            # Both frames start with about 110 ms of IPC age headroom at their reads.
            stamp = acquired - PERIOD_NS // 2 if case == "early" else acquired
            release = stamp + PERIOD_NS
            first = f"scalar enclosure-temp-v1 1 {stamp} 22.0\n".encode()
            writes = []

            def write_fragment(fragment):
                entry = {"started_ns": monotonic_ns(), "requested_bytes": len(fragment)}
                writes.append(entry)
                try:
                    entry["written_bytes"] = os.write(write_fd, fragment)
                except OSError as error:
                    entry["errno"] = error.errno
                finally:
                    entry["returned_ns"] = monotonic_ns()
                return "errno" not in entry

            if case == "early":
                frame = f"scalar enclosure-temp-v1 2 {acquired} 22.01\n".encode()
                if write_fragment(first + frame[:7]):
                    write_fragment(frame[7:])
            else:
                write_fragment(first)
            if case == "hangup":
                os.close(write_fd)
                write_fd = None
            stdout, stderr = broker.communicate(timeout=4)
            finished = monotonic_ns()
            with os.fdopen(output_read, closefd=False) as output:
                authority = [json.loads(line) for line in output]
        finally:
            os.close(output_read)
            if write_fd is not None:
                os.close(write_fd)
            if broker.poll() is None:
                broker.kill()
                broker.wait(timeout=3)
    rows = [json.loads(line) for line in stdout.splitlines()]
    samples = [row for row in rows if row["type"] == "sample"]
    summary = rows[-1]
    diagnostic = {
        "case": case, "broker_exit": broker.returncode, "input_error": summary.get("input_error"),
        "received_sequences": [row["sequence"] for row in authority],
        "scheduled_release_ns": release, "producer_writes": writes,
        "broker_timing": [line for line in stderr.splitlines() if '"type":"phase_timing"' not in line],
    }
    input_trace = [json.loads(line) for line in stderr.splitlines() if '"type":"application_input_timing"' in line]
    assert all("errno" not in entry for entry in writes), diagnostic
    if case == "early":
        assert len(writes) == 2 and writes[-1]["returned_ns"] < release, diagnostic
    assert [row["sequence"] for row in authority] == ([1, 2] if case == "early" else [1]), diagnostic
    if case == "early":
        assert broker.returncode == 0 and len(samples) == summary["delivered_outputs"] == 2, diagnostic
        second = samples[1]
        origin = samples[0]["acquired_ns"] - samples[0]["acquired_offset_ns"]
        assert second["acquired_ns"] == acquired
        assert origin + second["scheduled_release_offset_ns"] == release
        assert origin + second["decision_offset_ns"] >= release
        trace = input_trace[-1]
        assert trace["sequence"] == 2 and trace["scheduled_release_ns"] == release, diagnostic
        assert release <= trace["receive_start_ns"] <= trace["frame_completed_ns"] <= trace["admission_ns"], diagnostic
    else:
        expected_error = "application_input_disconnected" if case == "hangup" else "application_input_timeout"
        assert broker.returncode == 5 and summary["input_error"] == expected_error, diagnostic
        assert len(samples) == summary["delivered_outputs"] == 1, diagnostic
        trace = input_trace[-1]
        assert trace["sequence"] == 2 and trace["error"] == expected_error, diagnostic
        assert trace["frame_completed_ns"] is None and trace["admission_ns"] is None, diagnostic
        earliest_exit = release if case == "hangup" else release + PERIOD_NS
        assert finished >= earliest_exit, (case, finished - earliest_exit)


for input_case in ("early", "hangup", "silent"):
    with tempfile.TemporaryDirectory(prefix="shadow-release-", dir="/tmp") as scratch:
        exercise(Path(scratch), input_case)

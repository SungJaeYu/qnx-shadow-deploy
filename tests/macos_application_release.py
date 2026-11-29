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
         "--output-fd", str(output_write)],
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
            if case == "early":
                frame = f"scalar enclosure-temp-v1 2 {acquired} 22.01\n".encode()
                os.write(write_fd, first + frame[:7])
                os.write(write_fd, frame[7:])
                queued = monotonic_ns()
                assert queued < release, ("producer did not queue frame two before release", queued - release)
            else:
                os.write(write_fd, first)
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
    diagnostic = (case, broker.returncode, summary.get("input_error"), len(samples), stderr.strip())
    assert [row["sequence"] for row in authority] == ([1, 2] if case == "early" else [1]), diagnostic
    if case == "early":
        assert broker.returncode == 0 and len(samples) == summary["delivered_outputs"] == 2, diagnostic
        second = samples[1]
        origin = samples[0]["acquired_ns"] - samples[0]["acquired_offset_ns"]
        assert second["acquired_ns"] == acquired
        assert origin + second["scheduled_release_offset_ns"] == release
        assert origin + second["decision_offset_ns"] >= release
    else:
        expected_error = "application_input_disconnected" if case == "hangup" else "application_input_timeout"
        assert broker.returncode == 5 and summary["input_error"] == expected_error, diagnostic
        assert len(samples) == summary["delivered_outputs"] == 1, diagnostic
        earliest_exit = release if case == "hangup" else release + PERIOD_NS
        assert finished >= earliest_exit, (case, finished - earliest_exit)


for input_case in ("early", "hangup", "silent"):
    with tempfile.TemporaryDirectory(prefix="shadow-release-", dir="/tmp") as scratch:
        exercise(Path(scratch), input_case)

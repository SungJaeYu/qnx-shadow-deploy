"""Check a signalled resident broker and its independently received output prefix."""
import json
import os
from queue import Empty, Queue
import subprocess
import sys
import tempfile
from threading import Thread
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from verify_output_receipts import assess_receipts, read_receipts
from verify_qnx_logs import validate_continuity


def report_stop(terminal, lines, errors, receipts_path, exit_status):
    sequence = terminal["sequence"]
    summary = None
    for line in reversed(lines):
        if line.startswith('{"type":"summary",'):
            summary = json.loads(line)
            break
    phase = None
    for line in errors.read_text().splitlines():
        if line.startswith('{"type":"phase_timing",'):
            record = json.loads(line)
            if record["sequence"] == sequence:
                phase = record
                break
    receipts = list(read_receipts(receipts_path))
    print("Resident broker terminal diagnostics: " + json.dumps({
        "exit": exit_status,
        "sample": terminal,
        "phase_timing": phase,
        "summary": summary,
        "receipts": {
            "count": len(receipts),
            "last_sequence": receipts[-1][1]["sequence"] if receipts else None,
            "includes_terminal_sequence": any(record["sequence"] == sequence for _, record in receipts),
        },
    }), file=sys.stderr)


build = Path(sys.argv[1]).resolve()
broker = build / "shadow-demo"
for options in (["--samples", "1", "--until-stopped"], ["--until-stopped", "--samples", "2"],
                ["--sensor-trace", "finite", "--until-stopped"]):
    result = subprocess.run([broker, *options], capture_output=True)
    assert result.returncode == 2 and b"--until-stopped conflicts" in result.stderr

with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "receipts"
    read_fd, write_fd = os.pipe()
    with path.open("w") as output, os.fdopen(read_fd) as source:
        receiver = subprocess.Popen([build / "shadow-receive-authority"], stdin=source, stdout=output)
    try:
        errors = Path(tmp) / "broker.stderr"
        with os.fdopen(write_fd, "wb") as sink, errors.open("w") as stderr:
            args = [broker, "--worker", build / "shadow-worker", "--until-stopped", "--output-fd", str(write_fd),
                    "--candidate-manifest", build / "candidate.manifest", "--stage-at", "17",
                    "--phase-timing", "--deadline-ms", "75", "--period-ms", "100", "--qualify", "2", "--probation", "3"]
            proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=stderr, text=True, pass_fds=(write_fd,))
        lines = []
        pending = Queue()

        def drain_telemetry():
            try:
                with proc.stdout:
                    for line in proc.stdout:
                        lines.append(line)
                        pending.put(line)
            finally:
                pending.put(None)

        reader = Thread(target=drain_telemetry, daemon=True)
        reader.start()
        terminal = None
        try:
            # Allow the asynchronous stage its existing five-second preparation window
            # after sequence 17, followed by qualification and probation at 100 ms.
            deadline = time.monotonic() + 8
            samples_seen = 0
            committed = False
            terminal_events = {"preparation_failed", "command_rejected", "candidate_rejected",
                               "candidate_rolled_back", "output_stopped"}
            timeout_message = "resident broker did not commit and reach sequence 32 before shutdown"
            while not (samples_seen >= 32 and committed):
                remaining = deadline - time.monotonic()
                assert remaining > 0, timeout_message
                try:
                    line = pending.get(timeout=remaining)
                except Empty:
                    raise AssertionError(timeout_message) from None
                assert line is not None, f"broker closed telemetry before requested shutdown: {proc.poll()}"
                row = json.loads(line)
                if row.get("event") == "output_stopped":
                    terminal = row
                assert row.get("event") not in terminal_events, row
                if row["type"] == "sample":
                    samples_seen = row["sequence"]
                    committed |= row.get("event") == "candidate_committed"
            proc.terminate()
            assert proc.wait(timeout=4) == 130
        except Exception:
            if terminal is None:
                print(f"Resident broker telemetry tail: {''.join(lines[-8:])}", file=sys.stderr)
                print(f"Resident broker stderr: {errors.read_text()[-2000:]}", file=sys.stderr)
            else:
                try:
                    # Let the broker emit its terminal summary and buffered phases.
                    proc.wait(timeout=1)
                    reader.join(timeout=1)
                    receiver.wait(timeout=1)
                    report_stop(terminal, lines, errors, path, proc.returncode)
                except (subprocess.TimeoutExpired, ValueError, OSError) as error:
                    print(f"Resident broker terminal diagnostics incomplete: {error}", file=sys.stderr)
            raise
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=4)
            reader.join(timeout=4)
        assert not reader.is_alive(), "broker telemetry did not close after exit"
        rows = [json.loads(line) for line in lines]
        assert receiver.wait(timeout=4) == 0
    finally:
        if receiver.poll() is None:
            receiver.kill()
        receiver.wait(timeout=4)
    assert rows[0]["requested_inputs"] is None and rows[-1]["unprocessed_inputs"] is None
    assert rows[-1]["interrupted"] and rows[-1]["samples"] >= 32
    assert any(row.get("event") == "candidate_committed" for row in rows)
    samples = [r for r in rows if r["type"] == "sample"]
    validate_continuity(rows[0], rows[-1], samples)
    receipts = list(read_receipts(path))
    verdict = assess_receipts(rows, receipts)
    assert verdict["status"] == "pass" and verdict["requested_outputs"] is None, verdict
    assert verdict["received_outputs"] == len(samples) and verdict["acquired_inputs_without_receipt"] == 0
    assert assess_receipts(rows[:-1], receipts)["status"] == "inconclusive"
    for pid in {r[k] for r in samples for k in ("baseline_pid", "candidate_pid") if r[k] > 0}:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            continue
        raise AssertionError(f"owned worker {pid} still alive after broker exit")

#!/usr/bin/env python3
"""Exercise qualification dispositions without relying on scheduler timing."""
import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ANALYZER = Path(__file__).resolve().parents[1] / "tools/qualification/summarize.py"
PERIOD = 50_000_000
DEADLINE = 30_000_000
ORIGIN = 1_000_000_000


def jsonl(path, rows):
    path.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows))


def fixture(directory, case, omit_phases=(), tamper_receipt=False, late=False, interrupted=False,
            skip_counts=None, has_summary=True, control_args=(1, 2), event_generation=1,
            delay_reason="deadline_exceeded", delay_event="candidate_rejected",
            committed_status=0, rejected_late=False, rejected_end_missing=False,
            startup_drop_only=False, nonbaseline_delay=False):
    live = directory / "live"
    live.mkdir(parents=True)
    reader_loss = case == "reader-loss"
    saturated = case == "saturation"
    planned, acquired, received = (65, 21, 20) if reader_loss else (2, 2, 2)
    (directory / "source.sha").write_text("a" * 40 + "\n")
    (directory / "uname.txt").write_text("test host\n")
    (directory / "plan").write_text(f"case={case}\nprofile=range\nperiod_ms=50\ndeadline_ms=30\n"
                                  f"samples={planned}\nstage_after={0 if reader_loss or saturated else 1}\nload_processes=0\n")
    (directory / "harness-status").write_text("captured\n")
    for job, code in {"broker": 4 if reader_loss else 0, "producer": 1 if reader_loss else 0,
                      "receiver": 0, "telemetry": 0, "control": 0}.items():
        (live / f"{job}.status").write_text(f"{code}\n")
    if not reader_loss:
        if case == "delay":
            attempt_generation, exit_code = control_args
            (live / "v2.status").write_text(f"{exit_code}\n")
            jsonl(live / "v2.result", [{"outcome": "rejected", "generation": attempt_generation,
                                       "reason": delay_reason}])
        else:
            if committed_status is not None:
                (live / "v2.status").write_text(f"{committed_status}\n")
            jsonl(live / "v2.result", [{"outcome": "committed", "reason": "probation_passed"}])
    rows = [{"type": "meta", "requested_inputs": planned, "deadline_ms": 30, "period_ms": 50,
             "deployment": "continuous", "producer_run_id": "test-run", "input_source": "live-range-mm"}]
    phases, receipts, acquisitions = [], [], []
    error = "output_reader_disconnected" if reader_loss else None
    for seq in range(1, acquired + 1):
        offset = (seq - 1) * PERIOD
        stamp = ORIGIN + offset
        delivered = seq <= received
        generation = int(seq == 2 and not reader_loss and (case != "delay" or nonbaseline_delay))
        artifact = {"label": "range-v2" if generation else "baseline", "generation": generation,
                    "object": "generation-1" if generation else "baseline"}
        acquisitions.append(f"{seq} {seq} {stamp} {stamp} 1\n")
        rows.append({"type": "sample", "sequence": seq, "acquired_offset_ns": offset,
                     "decision_offset_ns": offset + 100, "acquired_ns": stamp, "publication_miss": False,
                     "source": "candidate" if generation else "baseline", "output": 10.25,
                     "output_artifact": artifact, "output_delivered": delivered,
                     "output_delivery_error": None if delivered else error})
        if case == "delay" and seq == 2:
            if delay_event == "preparation_failed":
                rows.insert(-1, {"type": "deployment", "event": delay_event, "reason": delay_reason,
                                 "generation": event_generation, "after_sequence": 1, "replayed": 1})
            else:
                rows[-1].update(event=delay_event, reason=delay_reason, generation=event_generation,
                                candidate_pid=12, baseline_pid=11)
        if seq not in omit_phases:
            write_end = stamp + 210
            if not delivered:
                if rejected_end_missing:
                    write_end = None
                elif rejected_late:
                    write_end = stamp + DEADLINE + 1
            phases.append({"type": "phase_timing", "sequence": seq, "acquired_ns": stamp,
                           "selected_ns": stamp + 100, "authority_write_start_ns": stamp + (200 if delivered else 205),
                           "authority_write_end_ns": write_end,
                           "authority_write_outcome": "accepted" if delivered else "rejected"})
        if delivered:
            output = {"type": "authoritative_output", "schema": 1, "sequence": seq,
                      "producer_run_id": "wrong-run" if tamper_receipt else "test-run",
                      "source": rows[-1]["source"], "position_m": 10.25, "output_artifact": artifact,
                      "deadline_ns": stamp + DEADLINE}
            receipts.append(f"{stamp + (DEADLINE + 1 if late else 220)} {json.dumps(output)}\n")
    rows.append({"type": "summary", "acquired_inputs": acquired, "selected_outputs": acquired,
                 "delivered_outputs": received, "last_delivered_sequence": received,
                 "last_selected_sequence": acquired, "output_delivery_error": error,
                 "telemetry_records_dropped": int(saturated), "interrupted": interrupted, "timing_origin_ns": ORIGIN})
    if skip_counts:
        rows[-1].update(zip(("initial_unoccupied_slots", "skipped_nominal_slots"), skip_counts))
    if not has_summary:
        rows.pop()
    jsonl(live / "telemetry.jsonl", rows)
    jsonl(live / "broker.stderr", phases)
    (live / "authority.receipts").write_text("".join(receipts))
    (live / "producer.log").write_text("".join(acquisitions))
    if startup_drop_only:
        for path in ("telemetry.jsonl", "authority.receipts", "producer.log"):
            (live / path).write_text("")
        (live / "broker.stderr").write_text("shadow-demo: telemetry_records_dropped=2\n")
        (live / "broker.status").write_text("5\n")
        (live / "v2.result").unlink(missing_ok=True)
        (live / "v2.status").unlink(missing_ok=True)


def run(root, name, code, timing, case="range", **changes):
    directory = root / name
    fixture(directory, case, **changes)
    result = subprocess.run([sys.executable, str(ANALYZER), str(directory)], capture_output=True, text=True)
    assert result.returncode == code, (result.returncode, result.stderr, result.stdout)
    report = json.loads(result.stdout)
    assert report["timing_status"] == timing, report
    return report


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    complete_report = run(root, "complete", 0, "no_overrun_observed", skip_counts=(2, 7))
    complete = complete_report["live"]
    for outcome, expected in (("attempted", None), ("accepted", 2)):
        timing = complete[f"decision_to_{outcome}_write_start"]
        assert timing == {"matched": 2, "expected": expected, "p50_ms": .0001,
                          "p95_ms": .0001, "p99_ms": .0001, "max_ms": .0001}
    for name, code in (("commit-bad-exit", 6), ("commit-missing-exit", None)):
        mismatch = run(root, name, 1, "no_overrun_observed", committed_status=code)
        assert "v2 control outcome does not match its exit status" in mismatch["issues"]
    assert complete["initial_unoccupied_slots"] == 2 and complete["skipped_nominal_slots"] == 7
    for name, has_summary in (("missing-slot-fields", True), ("missing-summary", False)):
        live = run(root, name, 0 if has_summary else 77,
                   "no_overrun_observed" if has_summary else "incomplete", has_summary=has_summary)["live"]
        assert live["initial_unoccupied_slots"] is None and live["skipped_nominal_slots"] is None
    run(root, "delay-live", 0, "no_overrun_observed", case="delay")
    startup = run(root, "delay-no-receipts", 1, "incomplete", case="delay", startup_drop_only=True)
    assert "no independently verified authority identity" in startup["issues"]
    assert "nonbaseline authority observed in rejection case" not in startup["issues"]
    leakage = run(root, "delay-nonbaseline-authority", 1, "no_overrun_observed",
                  case="delay", nonbaseline_delay=True)
    assert "nonbaseline authority observed in rejection case" in leakage["issues"]
    startup_saturation = run(root, "saturation-startup-drop", 1, "incomplete",
                             case="saturation", startup_drop_only=True)
    assert startup_saturation["fault_activation_unproven"]
    assert startup_saturation["live"]["telemetry_records_dropped"] == 2
    run(root, "delay-replay", 0, "no_overrun_observed", case="delay",
        delay_reason="replay_deadline_exceeded", delay_event="preparation_failed")
    for name, arguments in (("wrong-generation", (2, 2)), ("wrong-status", (1, 3))):
        run(root, name, 1, "no_overrun_observed", case="delay", control_args=arguments)
    run(root, "unrelated-timeout", 77, "no_overrun_observed", case="delay", event_generation=2)
    run(root, "nonterminal-timeout", 77, "no_overrun_observed", case="delay", delay_event="replay_complete")
    run(root, "tampered", 1, "no_overrun_observed", tamper_receipt=True)
    run(root, "late", 1, "observed_overrun", late=True)
    for case in ("range", "saturation", "reader-loss"):
        report = run(root, f"{case}-interrupted", 1, "no_overrun_observed", case=case, interrupted=True)
        assert report["live"]["receipt_check"]["status"] == "fail"
    run(root, "saturated", 0, "no_overrun_observed", case="saturation")
    reports = {"complete": complete_report}
    for name, excluded in (("no-phase", (1, 2)), ("partial-phase", (1,))):
        report = run(root, name, 77, "incomplete", omit_phases=excluded)
        reports[name] = report
        assert report["live"]["acquired_to_decision"]["matched"] == 2
        assert report["live"]["acquired_to_accepted_write_return"]["matched"] == 2 - len(excluded)
        timing = report["live"]["decision_to_accepted_write_start"]
        assert timing["matched"] == 2 - len(excluded) and timing["expected"] == 2
        if len(excluded) == 2:
            assert timing["p99_ms"] is timing["max_ms"] is None
    report = run(root, "reader-loss", 0, "no_overrun_observed", case="reader-loss")
    assert report["live"]["received"] == 20 and report["scenario_status"] == "pass"
    assert report["live"]["rejected_write_return_overruns"] == 0
    attempted = report["live"]["decision_to_attempted_write_start"]
    accepted = report["live"]["decision_to_accepted_write_start"]
    assert attempted["matched"] == 21 and attempted["max_ms"] == .000105
    assert accepted["matched"] == accepted["expected"] == 20 and accepted["max_ms"] == .0001
    late_rejected = run(root, "late-rejected-write", 1, "observed_overrun", case="reader-loss", rejected_late=True)
    assert late_rejected["live"]["write_return_overruns"] == 0
    assert late_rejected["live"]["rejected_write_return_overruns"] == 1
    reports["late-rejected-write"] = late_rejected
    missing_rejected = run(root, "missing-rejected-write", 77, "incomplete", case="reader-loss",
                           rejected_end_missing=True)
    assert missing_rejected["scenario_status"] == "pass"
    assert missing_rejected["live"]["rejected_write_return_matched"] == 0
    reports["missing-rejected-write"] = missing_rejected
    # Old analyzers may lack counters even with timing coverage.
    older = json.loads(json.dumps(complete_report))
    del older["live"]["decision_overruns"]
    del older["live"]["write_return_overruns"]
    reports["old"] = older
    summary_path = root / "summaries"
    summary_path.mkdir()
    for label, report in reports.items():
        (summary_path / f"{label}.summary.json").write_text(json.dumps(report))
    provenance = root / "provenance.tsv"
    provenance.write_text(
        "platform\tcapture_pattern\truntime_provenance\truntime_artifact_sha256\tbroker_override_sha256\t"
        "collector_sha256\tcapture_archive\n"
        "host\t*\ttest\t\t\t\ttest\n"
    )
    aggregate = subprocess.check_output(
        [sys.executable, str(ANALYZER.with_name("report.py")), "host", str(summary_path),
         "--provenance", str(provenance)], text=True
    )
    table = {row["capture"]: row for row in csv.DictReader(io.StringIO(aggregate), delimiter="\t")}
    assert table["complete"]["decision_overruns"] == table["complete"]["write_return_overruns"] == "0"
    assert table["partial-phase"]["write_matched"] == "1" and table["partial-phase"]["write_return_overruns"] == "0"
    assert table["no-phase"]["decision_overruns"] == "0" and table["no-phase"]["write_return_overruns"] == ""
    assert table["old"]["decision_overruns"] == table["old"]["write_return_overruns"] == ""
    assert table["late-rejected-write"]["rejected_write_return_overruns"] == "1"
    assert table["missing-rejected-write"]["rejected_write_return_overruns"] == ""


with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    collector = ANALYZER.with_name("run.sh")
    utilities = "cat cksum cp dd dirname grep mkdir mkfifo mktemp mv rm rmdir sed sleep uname".split()
    environment = root / "environment.txt"
    environment.write_text("restricted PATH preflight test\n")
    for missing in ("dd", "dirname"):
        path = root / f"path-without-{missing}"
        path.mkdir()
        for utility in utilities:
            if utility != missing:
                # Check PATH lookup without giving the collector working substitutes.
                (path / utility).symlink_to(sys.executable)
        capture = root / f"capture-without-{missing}"
        result = subprocess.run(
            ["/bin/sh", str(collector), "range", str(root), str(capture), "a" * 40, str(environment)],
            env={"PATH": str(path)}, capture_output=True, text=True, timeout=2
        )
        assert result.returncode == 2 and not result.stdout and not capture.exists(), result
        assert f"Missing qualification command: {missing}." in result.stderr, result.stderr

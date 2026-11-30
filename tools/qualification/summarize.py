#!/usr/bin/env python3
"""Check a qualification capture and print only derived results."""
import argparse
import json
import math
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from verify_output_receipts import assess_receipts, decode_record, read_receipts, validate_authority


OVERRUN_FIELDS = ("received_late", "decision_overruns", "write_return_overruns", "rejected_write_return_overruns")


def latency(values, expected=None):
    ordered = sorted(values)
    indices = len(ordered)
    return {"matched": indices, "expected": expected, **{
        label: round(ordered[math.ceil(indices * fraction) - 1] / 1_000_000, 6) if indices else None
        for label, fraction in (("p50_ms", .50), ("p95_ms", .95), ("p99_ms", .99), ("max_ms", 1))
    }}


def records(path, prefix=None):
    if not path.exists():
        return []
    with path.open() as stream:
        return [decode_record(line) for line in stream if prefix is None or line.startswith(prefix)]


def status(path):
    return int(path.read_text()) if path.exists() else None


def identity(record):
    label = record["output_artifact"]
    return (label["label"], label["generation"]) if isinstance(label, dict) else (label, record["output_generation"])


def scheduled_value(sequence):
    position = sequence % 100
    return 22 + .01 * min(position, 100 - position)


def correct(record, profile):
    sequence = record["sequence"]
    if profile == "range":
        return math.isclose(record["position_m"], 10.25, abs_tol=1e-9)
    if profile == "temperature":
        return (record["unit"] == "degC" and abs(record["value"] - scheduled_value(sequence)) <= .011
                and abs(record["rate_per_s"]) <= 2)
    expected = "2a" if ((sequence - 1) // 10) % 4 == 3 else "19"
    return record["payload_hex"] == expected


def analyze(run, profile, period, deadline, requested):
    deadline_ns = deadline * 1_000_000
    rows = records(run / "telemetry.jsonl")
    phases = records(run / "broker.stderr", '{"type":"phase_timing",')
    receipts_path = run / "authority.receipts"
    receipts = list(read_receipts(receipts_path)) if receipts_path.exists() else []
    journal_path = run / "producer.log"
    journal = {}
    if journal_path.exists():
        for line in journal_path.read_text().splitlines():
            index, wire, planned, acquired, written = map(int, line.split())
            previous = journal.get(index - 1)
            if (index != len(journal) + 1 or index > requested or not 0 < planned <= acquired or
                    written not in (0, 1) or (previous and (
                        planned - previous[1] != period * 1_000_000 or acquired <= previous[2] or not previous[3]))):
                raise ValueError("invalid producer journal")
            journal[index] = (wire, planned, acquired, written)

    sample_rows = {row["sequence"]: row for row in rows if row.get("type") == "sample"}
    meta = rows[0] if rows and rows[0]["type"] == "meta" else {}
    summary = rows[-1] if rows and rows[-1]["type"] == "summary" else {}
    issues = []
    if not meta or any(meta.get(key) != value for key, value in
                       (("period_ms", period), ("deadline_ms", deadline), ("requested_inputs", requested))):
        issues.append("missing or inconsistent workload metadata")
    try:
        receipt_check = assess_receipts(rows, receipts, phases)
    except (ValueError, TypeError, KeyError, AttributeError) as error:
        receipt_check = {"status": "invalid", "reason": str(error)}
        issues.append("receipt verifier rejected capture")
    receipt_ns = []
    received = []
    ids = {}
    valid_values = 0
    for stamp, record in receipts:
        sequence = record["sequence"]
        received.append(sequence)
        if sequence in journal:
            wire, _, acquired, written = journal[sequence]
            if wire == sequence and written and record["deadline_ns"] == acquired + deadline_ns and stamp >= acquired:
                receipt_ns.append(stamp - acquired)
            else:
                issues.append(f"receipt acquisition disagrees with producer at sequence {sequence}")
        else:
            issues.append(f"receipt without producer acquisition at sequence {sequence}")
        if meta:
            try:
                validate_authority(record, meta, meta.get("application") if meta.get("schema") == 3 else None)
                if correct(record, profile):
                    valid_values += 1
                label, generation = identity(record)
                ids[sequence] = (label, generation)
            except (ValueError, TypeError, KeyError, AttributeError):
                pass
    if valid_values != len(receipts):
        issues.append("receipt payload oracle failed")
    if len(receipt_ns) != len(receipts):
        issues.append("unmatched producer/receiver timestamps")
    if len(set(received)) != len(received):
        issues.append("duplicate receipts")
    phase_by_sequence = {row["sequence"]: row for row in phases}
    selection_ns, write_ns, rejected_write_ns, selected_only = [], [], [], []
    attempted_write_start_ns, accepted_write_start_ns = [], []
    telemetry_selection_count = 0
    for sequence, row in phase_by_sequence.items():
        acquired = row.get("acquired_ns")
        if sequence not in journal or journal[sequence][2] != acquired:
            issues.append(f"phase acquisition disagrees with producer at sequence {sequence}")
            continue
        selected = row.get("selected_ns")
        if selected is not None:
            selection_ns.append(selected - acquired)
        write_start = row.get("authority_write_start_ns")
        accepted_write = row.get("authority_write_outcome") in ("accepted", "accepted_late")
        if (type(acquired) is int and type(selected) is int and type(write_start) is int
                and acquired <= selected <= write_start):
            attempted_write_start_ns.append(write_start - selected)
            if accepted_write:
                accepted_write_start_ns.append(write_start - selected)
        if accepted_write:
            write_ns.append(row["authority_write_end_ns"] - acquired)
        else:
            if row.get("authority_write_outcome") == "rejected" and row.get("authority_write_end_ns") is not None:
                rejected_write_ns.append(row["authority_write_end_ns"] - acquired)
            if sequence in sample_rows and sample_rows[sequence].get("output") is not None:
                selected_only.append(sequence)

    transitions = [
        {key: row[key] for key in ("sequence", "event", "reason", "candidate_pid", "baseline_pid", "generation")}
        for row in sample_rows.values() if row.get("event") in
        {"candidate_promoted", "candidate_committed", "candidate_rejected", "candidate_rolled_back", "output_stopped"}
    ]
    deployments = [
        {key: row[key] for key in ("event", "after_sequence", "generation", "replayed", "reason")}
        for row in rows if row.get("type") == "deployment"
    ]
    controls = {}
    for name in ("v2", "v3"):
        result = records(run / f"{name}.result")
        if result:
            reply = result[0]
            code = status(run / f"{name}.status")
            controls[name] = {**reply, "status": code}
            expected_code = {"committed": 0, "rejected": 2, "rolled_back": 3, "refused": 4,
                             "unknown": 5, "failed": 6, "indeterminate": 6}.get(reply.get("outcome"))
            if expected_code is None or code != expected_code:
                issues.append(f"{name} control outcome does not match its exit status")
    drops = summary.get("telemetry_records_dropped")
    if drops is None and (run / "broker.stderr").exists():
        for line in (run / "broker.stderr").read_text().splitlines():
            if line.startswith("shadow-demo: telemetry_records_dropped="):
                drops = int(line.rsplit("=", 1)[1])
    for sequence, row in sample_rows.items():
        if sequence not in phase_by_sequence:
            if sequence not in journal:
                issues.append(f"decision telemetry without producer acquisition at sequence {sequence}")
                continue
            selection_ns.append(row["decision_offset_ns"] - row["acquired_offset_ns"])
            telemetry_selection_count += 1
    written_inputs = sum(row[-1] for row in journal.values())
    accepted = summary.get("acquired_inputs")
    write_accepted = summary.get("delivered_outputs")
    if accepted is not None and not len(receipts) <= accepted <= written_inputs:
        issues.append("broker accepted count disagrees with producer/receiver counts")
    result = {
        "run_id": meta.get("producer_run_id"),
        "broker_pid": status(run / "broker.pid"),
        "statuses": {name: status(run / f"{name}.status")
                     for name in ("broker", "producer", "receiver", "telemetry", "control")},
        "controls": controls,
        "transitions": transitions,
        "deployments": deployments,
        "ipc_budget_ms": meta.get("ipc_budget_ms"),
        "input_error": summary.get("input_error"),
        "input_error_observed": ((run / "broker.stderr").exists() and any(
            line.startswith("shadow-demo: live_range_sequence expected_sequence=21")
            for line in (run / "broker.stderr").read_text().splitlines())),
        "output_delivery_error": summary.get("output_delivery_error"),
        "interrupted": summary.get("interrupted"),
        "failed_sample_sequences": [seq for seq, row in sample_rows.items() if row.get("phase") == "failed"],
        "rejected_write_sequences": [seq for seq, row in phase_by_sequence.items()
                                     if row.get("authority_write_outcome") == "rejected"],
        "incumbent": summary.get("incumbent"),
        "planned": requested,
        "producer_acquired": len(journal),
        "producer_written": written_inputs,
        "producer_unsent": requested - written_inputs,
        "producer_cadence_completions": sum(
            right[2] - left[2] <= period * 1_000_000 for left, right in zip(journal.values(), list(journal.values())[1:])
        ),
        "producer_releases_one_period_late": sum(acquired - planned >= period * 1_000_000
                                                 for _, planned, acquired, _ in journal.values()),
        "invalid_inputs_written": [[index, wire] for index, (wire, _, _, written) in journal.items()
                                   if written and wire != index],
        "broker_accepted": accepted,
        "initial_unoccupied_slots": summary.get("initial_unoccupied_slots"),
        "skipped_nominal_slots": summary.get("skipped_nominal_slots"),
        "producer_written_not_accepted": None if accepted is None else written_inputs - accepted,
        "selected": summary.get("selected_outputs"),
        "write_accepted": summary.get("delivered_outputs"),
        "received": len(receipts),
        "correct_payloads": valid_values,
        "received_late": sum(item > deadline_ns for item in receipt_ns),
        "on_time_per_planned": (len(receipt_ns) - sum(item > deadline_ns for item in receipt_ns)) / requested,
        "on_time_per_received": ((len(receipt_ns) - sum(item > deadline_ns for item in receipt_ns)) / len(receipts)
                                 if receipts else None),
        "missing_receipts": requested - len(set(received)),
        "visible_selected_not_written": selected_only,
        "visible_samples": len(sample_rows),
        "missing_sample_telemetry": (summary["acquired_inputs"] - len(sample_rows) if summary else None),
        "written_without_receipt": (summary["delivered_outputs"] - len(receipts) if summary else None),
        "selected_without_write": (summary["selected_outputs"] - summary["delivered_outputs"] if summary else None),
        "phase_records": len(phase_by_sequence),
        "phase_records_expected": accepted,
        "decisions_from_sample_telemetry": telemetry_selection_count,
        "telemetry_records_dropped": drops,
        "first_identity": ids.get(1),
        "last_identity": ids.get(received[-1]) if received else None,
        "authority_counts": {f"{label}:{generation}": list(ids.values()).count((label, generation))
                             for label, generation in sorted(set(ids.values()))},
        "decision_overruns": sum(item > deadline_ns for item in selection_ns),
        "write_return_overruns": sum(item > deadline_ns for item in write_ns),
        "rejected_write_return_matched": len(rejected_write_ns),
        "rejected_write_return_overruns": sum(item > deadline_ns for item in rejected_write_ns),
        "receipt_check": receipt_check,
        "release_jitter": latency((acquired - planned for _, planned, acquired, _ in journal.values()), len(journal)),
        "acquired_to_decision": latency(selection_ns, accepted),
        "decision_to_attempted_write_start": latency(attempted_write_start_ns),
        "decision_to_accepted_write_start": latency(accepted_write_start_ns, write_accepted),
        "acquired_to_accepted_write_return": latency(write_ns, write_accepted),
        "acquired_to_independent_receipt": latency(receipt_ns, len(receipts)),
        "inter_receipt_gap": latency((right[0] - left[0] for left, right in zip(receipts, receipts[1:])),
                                     max(len(receipts) - 1, 0)),
        "issues": issues,
    }
    return result, received, ids


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    args = parser.parse_args()
    directory = args.capture
    try:
        source_sha = (directory / "source.sha").read_text().strip()
        plan = dict(row.split("=", 1) for row in (directory / "plan").read_text().splitlines())
        scenario, profile = plan["case"], plan["profile"]
        count, period, deadline = (int(plan[name]) for name in ("samples", "period_ms", "deadline_ms"))
        live, sequences, ids = analyze(directory / "live", profile, period, deadline, count)
        restart = None
        if scenario in ("rolling", "crash-restart") and (directory / "restart").exists():
            restart, restart_sequences, restart_ids = analyze(directory / "restart", profile, period, deadline, 20)
    except (OSError, ValueError, TypeError, KeyError) as error:
        parser.exit(1, f"invalid qualification capture: {error}\n")

    issues = list(live["issues"])
    broker_status = {"malformed": 5, "reader-loss": 4, "crash-restart": 137}.get(scenario, 0)
    prefix = {"malformed": 20, "reader-loss": 20, "crash-restart": 80}.get(scenario, count)
    if sequences != list(range(1, prefix + 1)):
        issues.append("authority does not match expected sequence prefix")
    if live["statuses"]["broker"] != broker_status or live["statuses"]["receiver"] != 0:
        issues.append("unexpected broker or receiver status")
    if broker_status == 0 and (live["statuses"]["producer"] != 0 or
                               live["producer_acquired"] != count or live["producer_written"] != count):
        issues.append("producer did not complete the declared workload")
    if live["statuses"]["telemetry"] != 0 or (int(plan["stage_after"]) and live["statuses"]["control"] != 0):
        issues.append("telemetry/control collector failed")
    capture_status = directory / "harness-status"
    if not capture_status.exists() or capture_status.read_text().strip() != "captured":
        issues.append("capture did not finish")
    expected_inconclusive = {"saturation", "crash-restart"}
    for run in (live, restart):
        if not run or run["receipt_check"]["status"] != "fail":
            continue
        deliberate_shutdown = (run is live and not run["interrupted"] and
                               run["receipt_check"]["receiver"] == "pass" and run["write_accepted"] == 20 and
                               not any(run[key] for key in OVERRUN_FIELDS))
        if deliberate_shutdown and scenario == "malformed":
            deliberate_shutdown = (run["input_error_observed"] and run["input_error"] == "live_range_sequence"
                                   and run["broker_accepted"] == run["selected"] == 20
                                   and not run["output_delivery_error"] and not run["failed_sample_sequences"]
                                   and not run["rejected_write_sequences"])
        elif deliberate_shutdown and scenario == "reader-loss":
            deliberate_shutdown = (run["output_delivery_error"] == "output_reader_disconnected"
                                   and run["broker_accepted"] == run["selected"] == 21
                                   and not run["input_error"] and set(run["failed_sample_sequences"]) <= {21}
                                   and run["rejected_write_sequences"] == [21])
        else:
            deliberate_shutdown = False
        if not deliberate_shutdown:
            issues.append("receipt verifier rejected delivery")
    if scenario == "malformed" and live["invalid_inputs_written"] != [[21, 22]]:
        issues.append("producer did not prove a malformed input was written in slot 21")
    if scenario != "malformed" and live["invalid_inputs_written"]:
        issues.append("unplanned invalid inputs written")
    control = live["controls"]
    load_status = directory / "load-status"
    load_verified = False
    if load_status.exists():
        load_verified = {"alive_before_run=yes", "alive_after_run=yes"}.issubset(load_status.read_text().splitlines())
    performance_load_unproven = int(plan["load_processes"]) > 0 and not load_verified
    needs_activation = False
    if scenario in ("incompatible", "delay"):
        terminal = control.get("v2", {})
        reason = terminal.get("reason")
        if scenario == "incompatible":
            needs_activation = (terminal.get("outcome"), reason, terminal.get("status")) != (
                "rejected", "manifest_contract_mismatch", 2
            )
        else:
            if terminal and (terminal.get("outcome"), terminal.get("generation"), terminal.get("status")) != (
                    "rejected", 1, 2):
                issues.append("delay control response did not reject generation 1 with status 2")
            terminal_evidence = {
                ("candidate_rejected", "deadline_exceeded"),
                ("candidate_rejected", "replay_deadline_exceeded"),
                ("preparation_failed", "replay_deadline_exceeded"),
            }
            needs_activation = not any(
                event["generation"] == 1 and event["reason"] == reason
                and (event["event"], reason) in terminal_evidence
                for event in live["deployments"] + live["transitions"]
            )
        if not ids:
            issues.append("no independently verified authority identity")
        elif set(ids.values()) != {("baseline", 0)}:
            issues.append("nonbaseline authority observed in rejection case")
    elif scenario == "reader-loss":
        needs_activation = live["output_delivery_error"] != "output_reader_disconnected"
    elif scenario == "malformed":
        needs_activation = not live["input_error_observed"]
    elif scenario == "saturation":
        active_workload = live["producer_written"] and (
            live["received"] or live["broker_accepted"] or live["visible_samples"] or live["phase_records"]
        )
        needs_activation = not (live["telemetry_records_dropped"] and active_workload)
    else:
        if control.get("v2", {}).get("outcome") != "committed" or (f"{profile}-v2", 1) not in ids.values():
            issues.append("first candidate did not commit")
        if live["first_identity"] != ("baseline", 0):
            issues.append("first receipt was not from the initial incumbent")
        if scenario == "rollback":
            terminal = control.get("v3", {})
            boundary = next((event["sequence"] for event in live["transitions"]
                             if event["event"] == "candidate_rolled_back" and event["generation"] == 2), None)
            needs_activation = (terminal.get("outcome"), terminal.get("reason"), terminal.get("status"), boundary) != (
                "rolled_back", "application_output_rejected", 3, 49)
            if (f"{profile}-v3", 2) not in ids.values() or any(
                    ids.get(sequence) != (f"{profile}-v2", 1) for sequence in range(49, count + 1)):
                issues.append("candidate was not exercised or the previous generation did not regain authority")
        elif scenario in ("rolling", "crash-restart"):
            first_commit = next((event for event in live["transitions"] if
                                 event["event"] == "candidate_committed" and event["generation"] == 1), {})
            second_commit = next((event for event in live["transitions"] if
                                  event["event"] == "candidate_committed" and event["generation"] == 2), {})
            if not first_commit or first_commit.get("candidate_pid") != second_commit.get("baseline_pid"):
                issues.append("first candidate PID was not preserved as second deployment incumbent")
            if scenario == "crash-restart":
                recovery = directory / "crash-recovery"
                if not recovery.exists():
                    needs_activation = True
                elif "worker_present=no" not in recovery.read_text().splitlines():
                    issues.append("old worker still present or unobserved after broker kill")
            if (control.get("v3", {}).get("outcome") != "committed" or live["last_identity"] != ("temperature-v3", 2)
                    or not restart or restart["issues"] or restart_sequences != list(range(1, 21))
                    or set(restart_ids.values()) != {("temperature-v3", 2)}
                    or not restart["run_id"] or restart["run_id"] == live["run_id"]
                    or restart["producer_written"] != 20 or restart["producer_acquired"] != 20
                    or restart["invalid_inputs_written"]
                    or any(restart["statuses"][job] != 0 for job in ("broker", "receiver", "producer", "telemetry"))):
                issues.append("successive commits and pinned restart were not both proven")
        elif live["last_identity"] != (f"{profile}-v2", 1):
            issues.append("committed candidate does not own the final receipt")

    timing_incomplete = any(
        run and (not run["received"] or run["phase_records_expected"] != run["phase_records"] or
                 run["rejected_write_return_matched"] != len(run["rejected_write_sequences"]) or
                 any(metric["expected"] is None or metric["matched"] != metric["expected"] for metric in
                     (run["acquired_to_decision"], run["acquired_to_accepted_write_return"],
                      run["acquired_to_independent_receipt"])))
        for run in (live, restart)
    )
    receiver_inconclusive = any(
        run and (run is restart or scenario not in expected_inconclusive) and
        run["receipt_check"]["status"] == "inconclusive" for run in (live, restart)
    )
    timing_overrun = any(run and any(run[key] for key in OVERRUN_FIELDS) for run in (live, restart))
    result = {
        "source_sha": source_sha,
        "target": (directory / "uname.txt").read_text().strip(),
        "plan": plan,
        "percentiles": "Nearest rank ceil(p*N); each metric uses its own matches, null if empty.",
        "scenario_status": "fail" if issues else "blocked" if needs_activation else "pass",
        "timing_status": ("observed_overrun" if timing_overrun else "incomplete" if timing_incomplete
                          else "no_overrun_observed"),
        "fault_activation_unproven": needs_activation,
        "issues": issues,
        "live": live,
        "restart": restart,
    }
    result["receiver_verification_incomplete"] = receiver_inconclusive
    result["performance_load_unproven"] = performance_load_unproven
    print(json.dumps(result, indent=2))
    if issues or timing_overrun:
        return 1
    return 77 if needs_activation or timing_incomplete or receiver_inconclusive or performance_load_unproven else 0


if __name__ == "__main__":
    raise SystemExit(main())

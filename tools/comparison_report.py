#!/usr/bin/env python3
"""Report candidate qualification and independently check incumbent-only output delivery."""
import argparse
import json
import math
import struct
from pathlib import Path

from verify_output_receipts import assess_receipts, decode_record, finite, read_receipts
from verify_qnx_logs import check


def compare(rows, receipts, *, receipts_available=True):
    check(rows and rows[0].get("deployment") == "observe", "expected observation-only metadata")
    delivery = assess_receipts(rows, receipts)
    samples = [r for r in rows if r.get("type") == "sample"]
    by_sequence = {r["sequence"]: r for r in samples}
    received = {record["sequence"]: (stamp, record) for stamp, record in receipts}
    summary = rows[-1] if rows[-1].get("type") == "summary" else {}
    candidate = summary.get("comparison_verdict", "incomplete")
    check(candidate in ("eligible", "rejected", "insufficient_evidence", "incomplete"), "unknown verdict")
    incumbent = rows[0]["incumbent"]
    def incumbent_output(r):
        if rows[0].get("application"):
            return r["output_generation"] == incumbent["generation"] and r["output_artifact"] == incumbent["label"]
        return r["output_artifact"] == incumbent
    check(all(r["source"] == "baseline" and incumbent_output(r) for _, r in receipts),
          "a non-incumbent output reached the receiver")
    check(all(s.get("source") in ("none", "baseline") and s.get("phase") not in
              ("probation", "committed", "rolled_back", "finalizing") for s in samples),
          "broker left observation-only operation")
    eligible = [s for s in samples if s.get("event") == "candidate_eligible"]
    complete = receipts_available and delivery["status"] == "pass"
    if complete and candidate == "eligible":
        check(bool(eligible), "eligible verdict without an eligibility event")
        check(samples[-1]["generation"] == eligible[-1]["generation"], "eligibility belongs to a previous candidate")
    deadline_ns = rows[0]["deadline_ms"] * 1_000_000
    max_decision_ms = max((s["decision_latency_ms"] for s in samples if "decision_latency_ms" in s), default=None)
    max_receipt_ns = max((stamp - record["deadline_ns"] + deadline_ns for stamp, record in receipts), default=None)
    failure = first_comparison_failure(samples, by_sequence, received, rows[0], summary, delivery, receipts_available)
    if (failure and failure["event"] == "candidate_rejected" and failure["artifact"] is None
            and failure["generation"] is not None):
        # Preparation can reject before the candidate identity reaches sample telemetry.
        label = next((row["artifact"] for row in rows
                      if row.get("type") == "deployment" and row.get("event") == "preparation_failed"
                      and row.get("generation") == failure["generation"] and row.get("reason") == failure["reason"]
                      and row.get("after_sequence") == failure["sequence"] - 1
                      and isinstance(row.get("artifact"), str) and row["artifact"]), None)
        if label:
            failure["artifact"] = {"label": label, "generation": failure["generation"]}
    annotations = {}
    for sample in samples:
        for rule in sample.get("recorded_rules", []):
            entry = annotations.setdefault(rule["name"], {"first_sequence": sample["sequence"], "samples": 0})
            entry["samples"] += 1
    result = {
        "schema": 1, "verdict": candidate if complete else "incomplete",
        "broker_verdict": candidate, "incumbent": incumbent, "backend": rows[0].get("backend"),
        "contract": rows[0].get("contract_id"), "decision_deadline_ms": rows[0]["deadline_ms"],
        "max_decision_latency_ms": max_decision_ms,
        "max_acquisition_to_receipt_ms": max_receipt_ns / 1_000_000 if max_receipt_ns is not None else None,
        "eligible_sequences": [s["sequence"] for s in eligible],
        "candidate_samples_observed": sum(candidate_observed(row) for row in samples),
        "skipped_nominal_slots": summary.get("skipped_nominal_slots"),
        "interrupted": summary.get("interrupted"),
        "input_error": summary.get("input_error"),
        "receipt_evidence_available": receipts_available,
        "receiver_status": delivery["receiver"] if receipts_available else "unavailable",
        "delivery_status": delivery["status"] if receipts_available else "inconclusive",
        "requested_outputs": delivery["requested_outputs"],
        "acquired_inputs": delivery["acquired_inputs"],
        "incumbent_receipts": delivery["received_outputs"] if receipts_available else None,
        "late_receipts": delivery["late_receipts"] if receipts_available else None,
        "independent_missing_receipts": delivery["missing_receipts"] if receipts_available else None,
        "missing_outputs": (delivery["acquired_inputs_without_receipt"] if rows[0].get("run_until_stopped")
                            else delivery["requested_outputs_without_receipt"]) if receipts_available else None,
        "first_failure": failure,
        "recorded_rules": annotations,
    }
    return result


def failure_at(category, reason, sample=None, *, sequence=None, event=None):
    sample = sample or {}
    failure = {key: sample.get(key) for key in
               ("generation", "acquired_ns", "input", "baseline", "candidate", "staged_artifact",
                "source", "decision_latency_ms", "output_artifact")}
    failure.update(category=category, reason=reason, sequence=sample.get("sequence", sequence),
                   event=event or sample.get("event") or "comparison_issue")
    failure["acquired_ns_text"] = str(failure["acquired_ns"]) if failure["acquired_ns"] is not None else None
    return failure


def classify_sample(sample):
    reason = sample.get("reason") or "failure_reason_unavailable"
    if sample.get("output_delivery_error"):
        return "output_delivery"
    if sample.get("publication_miss") or reason == "baseline_deadline_exceeded":
        return "broker_timing"
    if sample["event"] == "candidate_cancelled":
        return "candidate_cancelled"
    if reason in ("deadline_exceeded", "replay_deadline_exceeded", "state_preparation_deadline_exceeded"):
        return "candidate_timing"
    if reason in ("unavailable", "drained_without_validation", "insufficient_replay_history"):
        return "missing_candidate_observation"
    if reason in ("replay_measurement_residual_exceeded", "replay_application_output_rejected"):
        return "semantic"
    if reason in ("worker_disconnected", "protocol_mismatch") or reason.startswith(("manifest_", "replay_", "staging_", "Worker ")):
        return "candidate_fault"
    return "semantic"


def first_comparison_failure(samples, by_sequence, received, meta, summary, delivery, receipts_available):
    first_sample = next((row for row in samples if row.get("event") and row.get("phase") in ("rejected", "failed")), None)
    issues = []
    if first_sample:
        category = classify_sample(first_sample)
        issues.append(failure_at(category, first_sample.get("reason") or "failure_reason_unavailable", first_sample))
    if summary.get("input_error"):
        issues.append(failure_at("input", summary["input_error"], sequence=delivery["acquired_inputs"] + 1,
                                 event="input_stopped"))
    if receipts_available:
        first_late = next((seq for seq, (stamp, record) in received.items() if stamp > record["deadline_ns"]), None)
        if first_late is not None:
            issues.append(failure_at("output_delivery", "receiver_receipt_late", by_sequence.get(first_late),
                                     sequence=first_late, event="receiver_delivery_failed"))
        first_missing = min((seq for seq, row in by_sequence.items()
                             if row.get("output_delivered") is True and seq not in received), default=None)
        if delivery["missing_receipts"]:
            last_write = summary["last_delivered_sequence"]
            if delivery["broker_authority_writes"] == last_write:
                first_missing = next(seq for seq in range(1, last_write + 1) if seq not in received)
            elif first_missing is None and last_write not in received:
                first_missing = last_write
        if first_missing is not None or delivery["missing_receipts"]:
            issues.append(failure_at("output_delivery", "receiver_receipt_missing", by_sequence.get(first_missing),
                                     sequence=first_missing, event="receiver_delivery_failed"))
    else:
        issues.append(failure_at("output_delivery", "receipt_evidence_unavailable"))
    if not issues:
        if (summary.get("comparison_verdict") == "insufficient_evidence" and samples
                and samples[-1].get("event") == "promotion_held"):
            issues.append(failure_at("promotion_held", samples[-1]["reason"], samples[-1]))
        elif summary.get("comparison_verdict") == "insufficient_evidence":
            end = "candidate_observation_unavailable" if not any(candidate_observed(row) for row in samples) else "qualification_incomplete"
            issues.append(failure_at("missing_candidate_observation", end))
        elif delivery["status"] != "pass":
            issues.append(failure_at("missing_evidence", "comparison_evidence_incomplete"))
    if not issues:
        return None
    first = min(issues, key=lambda fail: (fail["sequence"] is None, fail["sequence"] or 0,
                                         fail["category"] != "output_delivery"))
    sequence = first["sequence"]
    if first["category"] in ("output_delivery", "broker_timing"):
        first["artifact"] = first["output_artifact"] or meta["incumbent"]
    else:
        first["artifact"] = first["staged_artifact"]
    if first["reason"].startswith("baseline_"):
        first["artifact"] = meta["incumbent"]
    if first["artifact"] and first["artifact"].get("generation") is not None:
        first["generation"] = first["artifact"]["generation"]
    if not receipts_available:
        first["receipt"] = {"status": "unavailable"}
    elif sequence in received:
        stamp, record = received[sequence]
        first["receipt"] = {"status": "late" if stamp > record["deadline_ns"] else "on_time",
                            "received_ns_text": str(stamp), "deadline_ns_text": str(record["deadline_ns"]),
                            "elapsed_ms": (stamp - record["deadline_ns"]) / 1_000_000 + meta["deadline_ms"],
                            "limit_ms": meta["deadline_ms"], "record": record}
    elif first["reason"] == "receiver_receipt_missing":
        first["receipt"] = {"status": "missing"}
    elif first["category"] == "input" or (sequence in by_sequence and by_sequence[sequence].get("output_delivered") is False):
        first["receipt"] = {"status": "no_output"}
    else:
        first["receipt"] = {"status": "unavailable"}
    if first["category"] == "candidate_timing":
        exchange = first["reason"] in ("deadline_exceeded", "replay_deadline_exceeded")
        first["rule"] = {"reference": "ipc_budget", "observed": (first["candidate"] or {}).get("latency_ms"),
                         "limit": meta.get("ipc_budget_ms") if exchange else None, "unit": "ms"}
    if first["reason"] in ("application_input_stale", "range_input_stale"):
        first["rule"] = {"reference": "ipc_budget", "observed": None, "limit": meta.get("ipc_budget_ms"), "unit": "ms"}
    if meta.get("application") == "scalar-v1" and first["reason"] in (
            "measurement_residual_exceeded", "baseline_measurement_residual_exceeded"):
        explain_scalar_residual(first, by_sequence, meta)
    row = by_sequence.get(sequence, {})
    if row.get("release_rule") and first["reason"] == row.get("reason"):
        first["rule"] = dict(row["release_rule"], reference="release_rule")
    return first


def candidate_observed(sample):
    candidate = sample.get("candidate") or {}
    return any(key in candidate for key in ("payload_hex", "value", "position")) and candidate.get("position", 0) is not None


def scalar_residual(sample, worker):
    measured = sample.get("input")
    observed = (sample.get(worker) or {}).get("value")
    delta = abs(observed - measured) if finite(measured) and finite(observed) else None
    return measured, observed, delta


def explain_scalar_residual(failure, samples, meta):
    worker = "baseline" if failure["reason"].startswith("baseline_") else "candidate"
    measured, observed, delta = scalar_residual(failure, worker)
    limit, required = meta.get("residual_allowance"), meta.get("residual_excess_samples")
    streak = None
    if finite(limit) and type(required) is int and 0 < required <= failure["sequence"]:
        for seq in range(failure["sequence"], failure["sequence"] - required, -1):
            row = samples.get(seq, {})
            _, _, excess = scalar_residual(row, worker)
            same_worker = worker == "baseline" or row.get("generation") == failure["generation"]
            if (excess is None or excess <= limit or not same_worker
                    or row.get(worker + "_check") not in ("ok", "measurement_residual_exceeded")):
                break
        else:
            streak = required
    failure["rule"] = {"reference": "measurement", "worker": worker, "field": meta.get("quantity"),
                       "measured": measured, "observed": observed, "absolute_residual": delta,
                       "limit": limit, "unit": meta.get("unit"), "consecutive": streak, "required": required}


def describe_failure(failure):
    rule = failure.get("rule")
    receipt = failure.get("receipt")
    details = []
    if failure.get("acquired_ns_text") is not None:
        details.append(f'Target acquisition time {failure["acquired_ns_text"]} ns.')
    elif failure["sequence"] is not None:
        details.append("Target acquisition time unavailable.")
    for violation in failure.get("violations", []):
        details.append(f'{violation["field"]}. Reference measurement {violation["measured"]:.6g} {violation["unit"]}. '
                       f'Observed {violation["candidate"]:.6g} {violation["unit"]}. '
                       f'Absolute residual {violation["absolute_residual"]:.6g} {violation["unit"]}. '
                       f'Limit {violation["limit"]:.6g} {violation["unit"]}.')
    if rule:
        unit = rule["unit"] or "unit unavailable"
        def number(key):
            item = rule.get(key)
            return f"{item:.6g}" if finite(item) else "unavailable"
        if rule["reference"] == "release_rule":
            details.append(f'Candidate {number("observed")} {unit}, reference {number("measured")} {unit}. '
                           f'Absolute error limit {number("limit")} {unit}. '
                           f'{number("count")} violations in a window of {number("window")}, '
                           f'{number("required")} required.')
        elif rule["reference"] == "measurement":
            details.append(
                f'{rule["field"] or "Scalar value"} ({rule["worker"]}). Reference measurement {number("measured")} {unit}. '
                f'Observed {number("observed")} {unit}. Absolute residual {number("absolute_residual")} {unit}. '
                f'Limit {number("limit")} {unit}. Consecutive violations {number("consecutive")} '
                f'of {number("required")} required.'
            )
        else:
            measured_interval = "Input age" if failure["category"] == "input" else "Candidate exchange"
            details.append(f'{measured_interval} {number("observed")} {unit}. IPC cutoff {number("limit")} {unit}.')
    if failure["category"] == "semantic" and not rule and not failure.get("violations"):
        details.append("Rule measurement or threshold unavailable.")
    if receipt:
        status = receipt["status"].replace("_", " ")
        if "record" in receipt:
            record = receipt["record"]
            if "value" in record:
                value = f'{record["value"]:.6g} {record["unit"]}'
            elif "payload_hex" in record:
                value = record["payload_hex"]
            else:
                value = f'{record["position_m"]:.6g} m'
            details.append(f'Independent receipt {status}. Received {value} at {receipt["received_ns_text"]} ns '
                           f'({receipt["elapsed_ms"]:.6g} ms from acquisition, limit {receipt["limit_ms"]} ms).')
        else:
            details.append(f'Independent receipt {status}.')
    return details


def decode_failure(report, schema):
    check(schema.get("contract") == report["contract"], "field dictionary belongs to another contract")
    failure = report["first_failure"]
    if not failure:
        return
    for column in ("input", "baseline", "candidate"):
        value = failure[column]
        hex_data = value if column == "input" else (value or {}).get("payload_hex")
        if not isinstance(hex_data, str):
            continue
        data = bytes.fromhex(hex_data)
        check(len(data) == schema["payload_bytes"], "field dictionary payload size mismatch")
        decoded = {}
        for field in schema["float64_le"]:
            present = data[schema["presence_byte"]] & field["mask"]
            reading = struct.unpack_from("<d", data, field["offset"])[0] if present else None
            decoded[field["field"]] = reading if reading is not None and math.isfinite(reading) else None
        failure[column + "_fields"] = decoded
    violations = []
    if failure.get("reason") == "application_output_rejected":
        for field in schema["float64_le"]:
            name = field["field"]
            measured = failure.get("input_fields", {}).get(name)
            proposed = failure.get("candidate_fields", {}).get(name)
            if measured is None or proposed is None:
                continue
            delta = abs(proposed - measured)
            if delta > field["max_input_residual"]:
                violations.append({"field": name, "reference": "input", "measured": measured,
                                   "candidate": proposed, "absolute_residual": delta,
                                   "limit": field["max_input_residual"], "unit": field["unit"]})
    failure["violations"] = violations


def describe(report):
    total = report["requested_outputs"] if report["requested_outputs"] is not None else report["acquired_inputs"]
    def available(key):
        value = report.get(key)
        return "unavailable" if value is None else value
    lines = [
        f'{report["contract"]}: {report["verdict"]}',
        f'Incumbent receipts {available("incumbent_receipts")}/{total if total is not None else "unavailable"}, '
        f'{available("late_receipts")} late, {available("missing_outputs")} planned or acquired without receipts '
        f'(deadline {report["decision_deadline_ms"]} ms).',
        f'Independent receiver status {report["receiver_status"]}.',
        f'Candidate observations {report["candidate_samples_observed"]}. '
        f'Eligible at {report["eligible_sequences"]}. Skipped nominal slots {report["skipped_nominal_slots"]}.',
    ]
    for name, entry in report.get("recorded_rules", {}).items():
        lines.append(f'Record-only rule {name}: active on {entry["samples"]} samples, first at {entry["first_sequence"]}.')
    if report.get("max_decision_latency_ms") is not None:
        lines.append(f'Maximum decision latency {report["max_decision_latency_ms"]:.3f} ms on the capture target.')
    if report.get("max_acquisition_to_receipt_ms") is not None:
        lines.append(f'Maximum acquisition-to-receiver latency {report["max_acquisition_to_receipt_ms"]:.3f} ms on the capture target.')
    if report.get("acquired_inputs") is not None:
        lines.append(f'Acquired {report["acquired_inputs"]} inputs. Planned: {report["requested_outputs"] if report["requested_outputs"] is not None else "open-ended"}.')
    if report.get("interrupted"):
        lines.append("Broker received a stop signal.")
    failure = report["first_failure"]
    if report.get("input_error") and (not failure or failure.get("event") != "input_stopped"):
        lines.append(f'Input stopped before sequence {report["acquired_inputs"] + 1} ({report["input_error"]}).')
    if report.get("field_rules_source") == "external_unverified":
        lines.append("Limits from an external dictionary. The recording does not confirm which limits were active.")
    lines.append(f'Broker writes without an independent receipt {available("independent_missing_receipts")}.')
    if report["delivery_status"] != "pass":
        lines.append(f'Independent delivery evidence: {report["delivery_status"]}. Broker verdict: {report["broker_verdict"]}.')
    if failure:
        location = f' at sequence {failure["sequence"]}' if failure["sequence"] is not None else " (sequence unavailable)"
        generation = f', generation {failure["generation"]}' if failure["generation"] is not None else ""
        lines.append(f'First failure{location}{generation} [{failure["category"]}]. {failure["reason"]}.')
        artifact = failure.get("artifact") or {}
        source = failure.get("source") or "unavailable"
        lines.append(f'Artifact {artifact.get("label", "unavailable")}. Selected source {source}.')
        if failure.get("recording_source_ns") is not None:
            lines.append(f'Recording source time {failure["recording_source_ns"]} ns.')
        lines.extend(failure.get("details", []))

    return lines


def validate_rules(rules, meta):
    check(isinstance(rules, dict) and rules.get("contract") == meta.get("contract_id")
          and meta.get("application") == "native-v1", "field dictionary belongs to another contract")
    size = rules.get("payload_bytes")
    presence = rules.get("presence_byte")
    check(type(size) is int and size == meta["input_size"] == meta["output_size"]
          and type(presence) is int and 0 <= presence < size, "invalid field dictionary layout")
    fields = rules.get("float64_le")
    check(isinstance(fields, list) and fields, "missing field definitions")
    names, masks, occupied = set(), set(), {presence}
    for field in fields:
        check(isinstance(field, dict), "invalid field definition")
        name, unit = field.get("field"), field.get("unit")
        start, mask, limit = field.get("offset"), field.get("mask"), field.get("max_input_residual")
        check(isinstance(name, str) and name and name not in names and isinstance(unit, str) and unit
              and type(start) is int and 0 <= start <= size - 8
              and type(mask) is int and 0 < mask <= 128 and mask & (mask - 1) == 0 and mask not in masks
              and type(limit) in (int, float) and math.isfinite(limit) and limit >= 0,
              "invalid field layout, unit or limit")
        offsets = range(start, start + 8)
        check(occupied.isdisjoint(offsets), "overlapping field layout")
        names.add(name)
        masks.add(mask)
        occupied.update(offsets)


def build_report(directory, fields=None):
    capture = directory / "raw" if (directory / "raw").is_dir() else directory
    with (capture / "telemetry.jsonl").open(encoding="utf-8") as stream:
        rows = [decode_record(line) for line in stream]
    check(all(isinstance(row, dict) for row in rows), "invalid telemetry record")
    receipts_available = True
    try:
        receipts = list(read_receipts(capture / "authority.receipts"))
    except FileNotFoundError:
        receipts_available, receipts = False, []
    check(all(isinstance(record, dict) for _, record in receipts), "invalid receipt record")
    report = compare(rows, receipts, receipts_available=receipts_available)
    meta = rows[0]
    external = decode_record(fields.read_text(encoding="utf-8")) if fields else None
    if "field_rules" in meta:
        rules = meta["field_rules"]
        if fields:
            validate_rules(external, meta)
        check(fields is None or external == rules, "external dictionary differs from the recorded field rules")
        source = "recorded"
    else:
        rules = external
        source = "external_unverified" if fields else "unavailable"
    report["field_rules_source"] = source
    if source != "unavailable":
        validate_rules(rules, meta)
        report["field_rules"] = rules
        decode_failure(report, rules)
    timestamps = capture / "source-timestamps.ns"
    failure = report["first_failure"]
    if failure and failure["sequence"] is not None and timestamps.exists():
        with timestamps.open(encoding="ascii") as stream:
            for sequence, value in enumerate(stream, 1):
                if sequence == failure["sequence"]:
                    failure["recording_source_ns"] = int(value)
                    failure["recording_source_ns_text"] = str(failure["recording_source_ns"])
                    break
    if failure:
        failure["details"] = describe_failure(failure)
    report["type"] = "comparison_report"
    report["lines"] = describe(report)
    return report


def exit_code(report):
    return {"eligible": 0, "rejected": 1}.get(report["verdict"], 2)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--fields", type=Path, help="external dictionary for older native recordings")
    parser.add_argument("--json", action="store_true", help="emit the versioned Workbench report")
    args = parser.parse_args()
    try:
        report = build_report(args.capture, args.fields)
        print(json.dumps(report, indent=2, allow_nan=False) if args.json else "\n".join(report["lines"]))
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, struct.error) as error:
        parser.exit(2, f"Comparison inconclusive: {error}\n")
    return exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Report candidate qualification and independently check incumbent-only output delivery."""
import argparse
import json
import math
import struct
from pathlib import Path

from verify_output_receipts import assess_receipts, decode_record, read_receipts
from verify_qnx_logs import check


def compare(rows, receipts):
    check(rows and rows[0].get("deployment") == "observe", "expected observation-only metadata")
    delivery = assess_receipts(rows, receipts)
    samples = [r for r in rows if r.get("type") == "sample"]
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
    failures = [s for s in samples if s.get("phase") in ("rejected", "failed") and s.get("event")]
    complete = delivery["status"] == "pass"
    if complete and candidate == "eligible":
        check(bool(eligible), "eligible verdict without an eligibility event")
        check(samples[-1]["generation"] == eligible[-1]["generation"], "eligibility belongs to a previous candidate")
    deadline_ns = rows[0]["deadline_ms"] * 1_000_000
    max_decision_ms = max((s["decision_latency_ms"] for s in samples if "decision_latency_ms" in s), default=None)
    max_receipt_ns = max((stamp - record["deadline_ns"] + deadline_ns for stamp, record in receipts), default=None)
    result = {
        "schema": 1, "verdict": candidate if complete else "incomplete",
        "broker_verdict": candidate, "incumbent": incumbent, "backend": rows[0].get("backend"),
        "contract": rows[0].get("contract_id"), "decision_deadline_ms": rows[0]["deadline_ms"],
        "max_decision_latency_ms": max_decision_ms,
        "max_acquisition_to_receipt_ms": max_receipt_ns / 1_000_000 if max_receipt_ns is not None else None,
        "eligible_sequences": [s["sequence"] for s in eligible],
        "candidate_samples_observed": sum(s.get("candidate") is not None and
                                          any(k in s["candidate"] for k in ("payload_hex", "value", "position"))
                                          and s["candidate"].get("position", 0) is not None for s in samples),
        "skipped_nominal_slots": summary.get("skipped_nominal_slots"),
        "interrupted": summary.get("interrupted"),
        "input_error": summary.get("input_error"),
        "delivery_status": delivery["status"], "requested_outputs": delivery["requested_outputs"],
        "acquired_inputs": delivery["acquired_inputs"],
        "incumbent_receipts": delivery["received_outputs"], "late_receipts": delivery["late_receipts"],
        "missing_outputs": (delivery["acquired_inputs_without_receipt"] if rows[0].get("run_until_stopped")
                            else delivery["requested_outputs_without_receipt"]),
        "first_failure": None,
    }
    if failures:
        sample = failures[0]
        result["first_failure"] = {key: sample.get(key) for key in
            ("sequence", "generation", "event", "reason", "acquired_ns", "input", "baseline", "candidate",
             "staged_artifact", "source", "decision_latency_ms")}
    elif summary.get("input_error"):
        result["first_failure"] = {"sequence": delivery["acquired_inputs"] + 1, "generation": None,
            "reason": summary["input_error"], "event": "input_stopped", "input": None,
            "baseline": None, "candidate": None}
    return result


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
    lines = [
        f'{report["contract"]}: {report["verdict"]}',
        f'Incumbent receipts {report["incumbent_receipts"]}/{total}, '
        f'{report["late_receipts"]} late, {report["missing_outputs"]} missing '
        f'(deadline {report["decision_deadline_ms"]} ms).',
        f'Candidate observations {report["candidate_samples_observed"]}. '
        f'Eligible at {report["eligible_sequences"]}. Skipped nominal slots {report["skipped_nominal_slots"]}.',
    ]
    if report.get("max_decision_latency_ms") is not None:
        lines.append(f'Maximum decision latency {report["max_decision_latency_ms"]:.3f} ms on the replay target.')
    if report.get("max_acquisition_to_receipt_ms") is not None:
        lines.append(f'Maximum acquisition-to-receiver latency {report["max_acquisition_to_receipt_ms"]:.3f} ms on the replay target.')
    if report.get("acquired_inputs") is not None:
        lines.append(f'Acquired {report["acquired_inputs"]} inputs. Planned: {report["requested_outputs"] if report["requested_outputs"] is not None else "open-ended"}.')
    if report.get("interrupted"):
        lines.append("Broker received a stop signal.")
    if report.get("input_error"):
        lines.append(f'Input stopped before sequence {report["acquired_inputs"] + 1} ({report["input_error"]}).')
    if report.get("field_rules_source") == "external_unverified":
        lines.append("Limits from an external dictionary. The recording does not confirm which limits were active.")
    if report["delivery_status"] != "pass":
        lines.append(f'Independent delivery evidence: {report["delivery_status"]}. Broker verdict: {report["broker_verdict"]}.')
    failure = report["first_failure"]
    if failure:
        if failure.get("event") != "input_stopped" or not report.get("input_error"):
            lines.append(f'First failure at sequence {failure["sequence"]}, generation {failure["generation"]}: '
                         f'{failure["reason"]}.')
        if failure.get("staged_artifact") or failure.get("source"):
            artifact = failure.get("staged_artifact") or {}
            lines.append(f'Candidate {artifact.get("label", "unavailable")}. Selected source: {failure.get("source") or "unavailable"}.')
        if failure.get("recording_source_ns") is not None:
            lines.append(f'Recording source time {failure["recording_source_ns"]} ns.')
        for v in failure.get("violations", []):
            lines.append(f'{v["field"]}: input {v["measured"]:.4g}, candidate {v["candidate"]:.4g}, '
                         f'absolute difference {v["absolute_residual"]:.4g}, limit {v["limit"]} {v["unit"]}.')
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
    receipts = list(read_receipts(capture / "authority.receipts"))
    check(all(isinstance(record, dict) for _, record in receipts), "invalid receipt record")
    report = compare(rows, receipts)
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
    if failure and timestamps.exists():
        with timestamps.open(encoding="ascii") as stream:
            for sequence, value in enumerate(stream, 1):
                if sequence == failure["sequence"]:
                    failure["recording_source_ns"] = int(value)
                    failure["recording_source_ns_text"] = str(failure["recording_source_ns"])
                    break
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

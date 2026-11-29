#!/usr/bin/env python3
"""Export reviewed qualification summaries as a compact aggregate TSV."""
import argparse
import csv
import fnmatch
import json
from pathlib import Path
import sys


COUNTS = (
    "planned", "producer_acquired", "producer_written", "broker_accepted", "selected", "write_accepted",
    "received", "missing_receipts", "received_late", "telemetry_records_dropped",
    "initial_unoccupied_slots", "skipped_nominal_slots", "producer_cadence_completions",
    "producer_releases_one_period_late",
)
METRICS = {
    "decision": "acquired_to_decision",
    "write": "acquired_to_accepted_write_return",
    "receipt": "acquired_to_independent_receipt",
}
STATISTICS = ("matched", "expected", "p50_ms", "p95_ms", "p99_ms", "max_ms")


PROVENANCE = ("runtime_provenance", "runtime_artifact_sha256", "broker_override_sha256",
              "collector_sha256", "capture_archive")


def rows(path, platform, provenance):
    result = json.loads(path.read_text())
    plan = result["plan"]
    capture = path.name.removesuffix(".summary.json")
    metadata = next((row for row in provenance if row["platform"] == platform
                     and fnmatch.fnmatchcase(capture, row["capture_pattern"])), None)
    if metadata is None:
        raise ValueError(f"missing provenance for {platform}/{capture}")
    for phase in ("live", "restart"):
        run = result[phase]
        if run is None:
            continue
        outcomes = [f"{name}:{control['outcome']}:{control['reason']}"
                    for name, control in run["controls"].items()]
        outcomes.extend(run[field] for field in ("input_error", "output_delivery_error") if run[field])
        yield [
            platform, result["source_sha"], capture, plan["case"], phase, run["run_id"],
            *[metadata[key] for key in PROVENANCE],
            plan["period_ms"], plan["deadline_ms"], run["ipc_budget_ms"],
            result["scenario_status"], result["timing_status"], run["statuses"]["broker"],
            result["fault_activation_unproven"], result["receiver_verification_incomplete"],
            result["performance_load_unproven"],
            *[run[key] for key in COUNTS],
            *[run[metric][key] for metric in METRICS.values() for key in STATISTICS],
            run.get("decision_overruns") if run[METRICS["decision"]]["matched"] else None,
            run.get("write_return_overruns") if run[METRICS["write"]]["matched"] else None,
            run.get("rejected_write_return_matched"),
            run.get("rejected_write_return_overruns") if run.get("rejected_write_return_matched") else None,
            "; ".join(outcomes), "; ".join(result["issues"]) or "none",
        ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("platform", help="evidence label, e.g. macOS-SITL, QNX-x86_64-QEMU or QNX-Pi4-HITL")
    parser.add_argument("summary_directory", type=Path, help="directory of analyzer *.summary.json files")
    parser.add_argument("--provenance", type=Path, required=True,
                        help="TSV mapping capture patterns to build, collector and archive identities")
    args = parser.parse_args()
    with args.provenance.open(newline="") as stream:
        provenance = list(csv.DictReader(stream, delimiter="\t"))
    inputs = sorted(args.summary_directory.glob("*.summary.json"))
    if not inputs:
        parser.error("no analyzer .summary.json files found")
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow([
        "platform", "declared_source_sha", "capture", "scenario", "phase", "run_id",
        *PROVENANCE,
        "period_ms", "deadline_ms", "ipc_budget_ms", "scenario_status", "timing_status", "broker_exit",
        "fault_activation_unproven", "receiver_verification_incomplete", "performance_load_unproven",
        *COUNTS,
        *[f"{prefix}_{key}" for prefix in METRICS for key in STATISTICS],
        "decision_overruns", "write_return_overruns",
        "rejected_write_return_matched", "rejected_write_return_overruns", "outcome", "issues",
    ])
    for path in inputs:
        writer.writerows(rows(path, args.platform, provenance))


if __name__ == "__main__":
    main()

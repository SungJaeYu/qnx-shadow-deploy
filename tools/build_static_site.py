#!/usr/bin/env python3
"""Build a static Workbench that replays recorded QNX target runs.

The output directory holds the web assets, the recordings and a catalog. It
needs no local server: run controls that require tools/serve.py are hidden.
Every number in the case summaries is recomputed from the committed evidence,
and the build stops if a recording no longer verifies as described.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "https://github.com/SungJaeYu/qnx-shadow-deploy/blob/main/"
PRESSURE_STOCK = ROOT / "docs/evidence/pi4-pressure-2026-12-03/stock"
PRESSURE_RECORD = ROOT / "docs/evidence/pi4-pressure-2026-12-04/record-only"
ROLLBACK = ROOT / "docs/evidence/pi4-rollback-demo"
PRESSURE_SOURCE = REPO + "docs/application-contracts.md#pressure-replay-on-a-physical-raspberry-pi-4b"
BOARD = "Recorded on Raspberry Pi 4B · QNX SDP 8.0.6"


def tool(*args):
    result = subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, cwd=ROOT)
    return result.returncode, result.stdout


def require(condition, message):
    if not condition:
        raise SystemExit(f"evidence check failed: {message}")


def pressure_report(capture, expected_code, expected_verdict):
    code, text = tool("tools/comparison_report.py", "--json", capture)
    report = json.loads(text)
    require(code == expected_code and report["verdict"] == expected_verdict, f"{capture} verdict")
    require(report["receiver_status"] == "pass" and report["delivery_status"] == "pass", f"{capture} delivery")
    require(report["late_receipts"] == 0 and report["independent_missing_receipts"] == 0, f"{capture} receipts")
    return report, text


def events(path):
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    return {row["event"]: row["sequence"] for row in rows if row.get("type") == "sample" and row.get("event")}


def ordinal(n):
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def delivery(report):
    return f"{report['incumbent_receipts']}/{report['requested_outputs']} on time"


def receiver_line(report):
    return (f"Independent receiver: {report['incumbent_receipts']}/{report['requested_outputs']} baseline "
            f"outputs on time, {report['late_receipts']} late, {report['independent_missing_receipts']} missing. "
            f"Slowest receipt {report['max_acquisition_to_receipt_ms']:.2f} ms after acquisition; "
            f"limit {report['decision_deadline_ms']:g} ms.")


def pressure_conditions(report, policy):
    return [
        "Raspberry Pi 4B, QNX SDP 8.0.6, QNX native message passing",
        f"{report['requested_outputs']} synthetic pressure inputs at 500 ms intervals, "
        f"{report['decision_deadline_ms']:g} ms decision deadline",
        "Observation mode: the baseline keeps the output even if the candidate qualifies",
        policy,
    ]


def build(out):
    if out.exists():
        raise SystemExit(f"{out} already exists; choose a new output directory")
    shutil.copytree(ROOT / "web", out)
    recordings = out / "recordings"
    recordings.mkdir()

    stock, stock_text = pressure_report(PRESSURE_STOCK, 1, "rejected")
    failure, rule = stock["first_failure"], stock["first_failure"]["rule"]
    require(failure["reason"] == "validation.pressure_tracking" and failure["source"] == "baseline", "rejection reason")
    limit, unit = rule["limit"], rule["unit"]
    (recordings / "pressure-rejected.json").write_text(stock_text)
    shutil.copyfile(PRESSURE_STOCK / "telemetry.jsonl", recordings / "pressure-rejected.jsonl")

    observed, observed_text = pressure_report(PRESSURE_RECORD, 0, "eligible")
    recorded = observed["recorded_rules"]
    eligible = observed["eligible_sequences"][0]
    require(set(recorded) == {"version_disagreement", "pressure_tracking"}, "record-only rules")
    (recordings / "pressure-record-only.json").write_text(observed_text)
    shutil.copyfile(PRESSURE_RECORD / "telemetry.jsonl", recordings / "pressure-record-only.jsonl")

    code, receipt_text = tool("tools/verify_output_receipts.py", ROLLBACK / "broker.jsonl",
                              ROLLBACK / "authority-receipts.txt")
    receipts = json.loads(receipt_text)
    require(code == 0 and receipts["status"] == "pass" and receipts["late_receipts"] == 0, "rollback receipts")
    rollback_events = events(ROLLBACK / "broker.jsonl")
    promoted, rolled_back = rollback_events.get("candidate_promoted"), rollback_events.get("candidate_rolled_back")
    require(promoted and rolled_back, "rollback events")
    shutil.copyfile(ROLLBACK / "broker.jsonl", recordings / "rollback.jsonl")

    threshold = f"Tracking threshold: input ±{limit:g} {unit}"
    sequence = failure["sequence"]
    error = abs(rule["observed"] - rule["measured"])
    catalog = [
        {
            "id": "rejection",
            "label": "Rejected by a validation rule",
            "title": "Run conditions",
            "kicker": BOARD,
            "headline": "Candidate rejected. Existing output continued.",
            "summary": (
                "The updated filter smooths pressure readings more strongly, but falls too far behind the "
                f"rising input. After its {ordinal(rule['count'])} deviation above {limit:g} {unit} within "
                f"{rule['window']} samples, ShadowDeploy rejects the candidate at sample {sequence}. "
                f"The independent receiver confirms all {stock['incumbent_receipts']} baseline outputs "
                "arrived on time. The result means this candidate failed the configured tracking rule; "
                "it does not measure accuracy against an independent reference."
            ),
            "facts": [
                ["Candidate decision", f"Rejected at #{sequence}"],
                ["Triggered rule", f"{rule['count']} deviations above {limit:g} {unit}"],
                ["Existing output", "Baseline remained active"],
                ["Delivery", delivery(stock)],
            ],
            "file": "recordings/pressure-rejected.jsonl",
            "report": "recordings/pressure-rejected.json",
            "band": {"limit": limit, "label": f"{threshold} · reject after {rule['required']} violations"},
            "inputLabel": "Synthetic input",
            "markers": {str(sequence): f"#{sequence} Rejected: {error:.2f} {unit} off, violation {rule['count']}"},
            "conditions": pressure_conditions(stock, "Policy: examples/scalar_replay/validation.yaml, unchanged"),
            "receiver": receiver_line(stock),
            "source": PRESSURE_SOURCE,
        },
        {
            "id": "record-only",
            "label": "Same input, record-only policy",
            "title": "Run conditions",
            "kicker": BOARD,
            "headline": "Differences recorded. Candidate qualified.",
            "summary": (
                "Same input and filters, with both rules changed to record_only. ShadowDeploy logs the "
                f"version disagreement from sample {recorded['version_disagreement']['first_sequence']} and the "
                f"tracking deviations from sample {recorded['pressure_tracking']['first_sequence']}, and the "
                f"candidate becomes eligible at sample {eligible}. Observation mode keeps the baseline on the "
                f"output, and the independent receiver confirms all {observed['incumbent_receipts']} outputs "
                "on time. Eligibility covers the configured checks only."
            ),
            "facts": [
                ["Candidate decision", f"Eligible at #{eligible}"],
                ["Recorded differences",
                 f"From #{recorded['version_disagreement']['first_sequence']} and "
                 f"#{recorded['pressure_tracking']['first_sequence']}"],
                ["Existing output", "Baseline remained active"],
                ["Delivery", delivery(observed)],
            ],
            "file": "recordings/pressure-record-only.jsonl",
            "report": "recordings/pressure-record-only.json",
            "band": {"limit": limit, "label": f"{threshold} · record only"},
            "inputLabel": "Synthetic input",
            "markers": {str(eligible): f"#{eligible} Eligible: differences recorded"},
            "conditions": pressure_conditions(
                observed, "Policy: validation.yaml with both actions set to record_only (run commit e521191)"),
            "receiver": receiver_line(observed),
            "source": PRESSURE_SOURCE,
        },
        {
            "id": "rollback",
            "label": "Candidate fails after taking over",
            "title": "Run conditions",
            "kicker": BOARD,
            "headline": "Candidate failed after taking over. The baseline resumed on the same sample.",
            "summary": (
                f"The candidate qualified on live input and took over the output at sample {promoted}. "
                f"At sample {rolled_back} it disconnected during the fallback window. The warm baseline "
                "supplied the result for that same sample, so no output was skipped. The independent "
                f"receiver recorded {receipts['received_outputs']}/{receipts['requested_outputs']} outputs "
                "before their deadlines."
            ),
            "facts": [
                ["Candidate took over", f"#{promoted}"],
                ["Candidate failure", f"Disconnected at #{rolled_back}"],
                ["Output after failure", "Baseline, same sample"],
                ["Delivery", f"{receipts['absolute_deadline_matches']}/{receipts['requested_outputs']} on time"],
            ],
            "file": "recordings/rollback.jsonl",
            "markers": {str(promoted): f"#{promoted} Candidate takes over",
                        str(rolled_back): f"#{rolled_back} Disconnected: baseline resumes"},
            "conditions": [
                "Raspberry Pi 4B, QNX SDP 8.0.6, QNX native message passing",
                "100 synthetic position inputs at 200 ms, 10 ms decision deadline, 7.5 ms IPC budget",
            ],
            "receiver": (
                f"Independent receiver: {receipts['received_outputs']}/{receipts['requested_outputs']} outputs "
                f"received, {receipts['absolute_deadline_matches']} deadline matches, "
                f"{receipts['late_receipts']} late, {receipts['missing_receipts']} missing."
            ),
            "source": REPO + "docs/evidence/pi4-rollback-demo/README.md",
        },
    ]
    (recordings / "catalog.json").write_text(json.dumps(catalog, indent=2) + "\n")

    index = out / "index.html"
    html = index.read_text()
    # Project pages are served below a path prefix, so assets must be relative.
    html = html.replace('href="/styles.css"', 'href="styles.css"').replace('src="/', 'src="')
    html = html.replace('class="brand" href="/"', 'class="brand" href="./"')
    html = html.replace("<body>", '<body data-static-catalog="recordings/catalog.json">', 1)
    if 'data-static-catalog' not in html or 'src="/' in html:
        raise SystemExit("index.html layout changed; update build_static_site.py")
    index.write_text(html)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="new output directory")
    build(parser.parse_args().out.resolve())

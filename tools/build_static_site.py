#!/usr/bin/env python3
"""Build a static Workbench that replays recorded QNX target runs.

The output directory holds the web assets, the recordings and a catalog. It
needs no local server: run controls that require tools/serve.py are hidden.
Each receiver summary is recomputed from the committed evidence at build time.
"""
import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO = "https://github.com/SungJaeYu/qnx-shadow-deploy/blob/main/"
PRESSURE = ROOT / "docs/evidence/pi4-pressure-2026-12-03/stock"
ROLLBACK = ROOT / "docs/evidence/pi4-rollback-demo"


def tool(*args):
    result = subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True, cwd=ROOT)
    return result.returncode, result.stdout


def build(out):
    if out.exists():
        raise SystemExit(f"{out} already exists; choose a new output directory")
    shutil.copytree(ROOT / "web", out)
    recordings = out / "recordings"
    recordings.mkdir()

    code, report_text = tool("tools/comparison_report.py", "--json", PRESSURE)
    report = json.loads(report_text)
    if code != 1 or report["verdict"] != "rejected" or report["receiver_status"] != "pass":
        raise SystemExit("pressure evidence no longer verifies as a rejection with on-time delivery")
    (recordings / "pi4-pressure-rejection.json").write_text(report_text)
    shutil.copyfile(PRESSURE / "telemetry.jsonl", recordings / "pi4-pressure-telemetry.jsonl")

    code, receipt_text = tool("tools/verify_output_receipts.py", ROLLBACK / "broker.jsonl",
                              ROLLBACK / "authority-receipts.txt")
    receipts = json.loads(receipt_text)
    if code != 0 or receipts["status"] != "pass":
        raise SystemExit("rollback evidence no longer verifies")
    shutil.copyfile(ROLLBACK / "broker.jsonl", recordings / "pi4-rollback.jsonl")

    catalog = [
        {
            "id": "rejection",
            "label": "Candidate rejected during validation",
            "title": "A pressure filter fails a validation rule",
            "file": "recordings/pi4-pressure-telemetry.jsonl",
            "report": "recordings/pi4-pressure-rejection.json",
            "conditions": [
                "Raspberry Pi 4B, QNX SDP 8.0.6, QNX native message passing",
                f"{report['requested_outputs']} recorded samples, "
                f"{report['decision_deadline_ms']:g} ms decision deadline, observation mode",
                "Policy: examples/scalar_replay/validation.yaml, unchanged",
            ],
            "receiver": (
                f"Independent receiver: {report['incumbent_receipts']}/{report['requested_outputs']} incumbent "
                f"outputs on time, {report['late_receipts']} late, "
                f"{report['independent_missing_receipts']} missing."
            ),
            "source": REPO + "docs/application-contracts.md#pressure-replay-on-a-physical-raspberry-pi-4b",
        },
        {
            "id": "rollback",
            "label": "Candidate fails after taking over",
            "title": "The baseline resumes on the same sample",
            "file": "recordings/pi4-rollback.jsonl",
            "conditions": [
                "Raspberry Pi 4B, QNX SDP 8.0.6, QNX native message passing",
                "100 synthetic inputs at 200 ms, 10 ms decision deadline, 7.5 ms IPC budget",
                "Candidate takes over at sample 21 and disconnects at 41",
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

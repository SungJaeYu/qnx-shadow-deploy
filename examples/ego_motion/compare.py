#!/usr/bin/env python3
"""Run the installed host motion kit, verify independent receipts, and save comparison.json."""
import argparse
import json
from pathlib import Path
import struct
import subprocess
import sys

from comparison_report import build_report, describe, exit_code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    parser.add_argument("capture", type=Path, help="new result directory")
    args = parser.parse_args()
    try:
        args.capture.mkdir()
    except OSError as error:
        parser.exit(2, f"Cannot create result directory: {error}\n")
    raw = args.capture / "raw"
    runner = Path(__file__).resolve().parents[1] / "bin/compare.sh"
    errors = []
    try:
        capture = subprocess.run(["sh", runner, args.trace, raw], stdout=subprocess.DEVNULL,
                                 stderr=subprocess.PIPE, text=True)
        if capture.returncode:
            errors.append(capture.stderr.strip() or f"Capture exited with status {capture.returncode}")
    except OSError as error:
        errors.append(str(error))
    try:
        report = build_report(raw)
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError, struct.error) as error:
        errors.append(str(error))
        report = {"schema": 1, "type": "comparison_report", "verdict": "incomplete", "lines": []}
    if errors:
        report["verdict"] = "incomplete"
        report["error"] = "\n".join(errors)
        report["lines"] = describe(report) if "delivery_status" in report else []
        report["lines"].append(f'Comparison inconclusive: {report["error"]}')
    result = args.capture / "comparison.json"
    pending = result.with_suffix(".tmp")
    try:
        pending.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        pending.replace(result)
    except (OSError, ValueError) as error:
        parser.exit(2, f"Could not save report: {error}\n")
    print("\n".join(report["lines"]))
    print(f"Report: {result}", file=sys.stderr)
    return exit_code(report)


if __name__ == "__main__":
    raise SystemExit(main())

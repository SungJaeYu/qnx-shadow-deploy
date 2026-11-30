#!/usr/bin/env python3
"""Compare ego-motion speed magnitude with NCLT GPS speed over ground offline."""
import argparse
from bisect import bisect_left
import csv
import json
import math
from pathlib import Path
import statistics
import struct


def read_gps(path):
    fixes = []
    with path.open(newline="", encoding="ascii") as stream:
        for row in csv.reader(stream):
            stamp, mode, speed = int(row[0]) * 1000, int(row[1]), float(row[7])
            if mode >= 2 and math.isfinite(speed) and speed >= 0:
                fixes.append((stamp, speed))
    if not fixes or any(b[0] <= a[0] for a, b in zip(fixes, fixes[1:])):
        raise ValueError("expected strictly increasing NCLT GPS fixes with finite speed")
    return fixes


def observation(packet):
    if not packet or "payload_hex" not in packet:
        return None
    speed, rate, valid, _ = struct.unpack("<ddBI", bytes.fromhex(packet["payload_hex"]))
    return (speed if valid & 1 and math.isfinite(speed) else None,
            rate if valid & 2 and math.isfinite(rate) else None)


def metrics(errors):
    return {
        "count": len(errors),
        "mae": statistics.fmean(abs(x) for x in errors) if errors else None,
        "rmse": math.sqrt(statistics.fmean(x * x for x in errors)) if errors else None,
    }


def evaluate(directory, gps, tolerance_ms):
    if (directory / "raw").is_dir():
        directory = directory / "raw"
    fix_times = [stamp for stamp, _ in gps]
    source_ns = [int(line) for line in (directory / "source-timestamps.ns").read_text().splitlines()]
    baseline_errors, paired_baseline_errors, paired_candidate_errors, fix_offsets = [], [], [], []
    speed_difference, rate_difference = [], []
    used_fixes = set()
    with (directory / "telemetry.jsonl").open(encoding="utf-8") as stream:
        meta = json.loads(next(stream))
        if meta.get("contract_id") != "ego-motion-v1":
            raise ValueError("NCLT GPS evaluation requires ego-motion-v1")
        acquired = 0
        for line in stream:
            sample = json.loads(line)
            if sample.get("type") != "sample":
                continue
            acquired += 1
            timestamp = source_ns[sample["sequence"] - 1]
            baseline = observation(sample.get("baseline"))
            candidate = observation(sample.get("candidate")) if sample.get("candidate_check") == "ok" else None
            if baseline and candidate:
                if baseline[0] is not None and candidate[0] is not None:
                    speed_difference.append(candidate[0] - baseline[0])
                if baseline[1] is not None and candidate[1] is not None:
                    rate_difference.append(candidate[1] - baseline[1])
            after = bisect_left(fix_times, timestamp)
            nearby = gps[max(0, after - 1):after + 1]
            stamp, speed = min(nearby, key=lambda fix: abs(fix[0] - timestamp))
            offset_ms = abs(stamp - timestamp) / 1e6
            if offset_ms > tolerance_ms or not baseline or baseline[0] is None or sample.get("baseline_check") != "ok":
                continue
            used_fixes.add(stamp)
            fix_offsets.append(offset_ms)
            baseline_errors.append(abs(baseline[0]) - speed)
            if candidate and candidate[0] is not None:
                paired_baseline_errors.append(baseline_errors[-1])
                paired_candidate_errors.append(abs(candidate[0]) - speed)
    return {
        "reference": "NCLT GPS mode >= 2 speed over ground",
        "model_quantity": "absolute forward speed",
        "speed_unit": "m/s", "angular_rate_unit": "rad/s",
        "match_tolerance_ms": tolerance_ms, "maximum_match_offset_ms": max(fix_offsets, default=None),
        "source_records": len(source_ns), "recorded_broker_samples": acquired, "distinct_matched_gps_fixes": len(used_fixes),
        "baseline_vs_gps": metrics(baseline_errors),
        "baseline_vs_gps_paired": metrics(paired_baseline_errors),
        "candidate_vs_gps_paired": metrics(paired_candidate_errors),
        "candidate_minus_baseline_speed": metrics(speed_difference),
        "candidate_minus_baseline_angular_rate": metrics(rate_difference),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("gps_csv", type=Path)
    parser.add_argument("--tolerance-ms", type=float, default=50)
    args = parser.parse_args()
    if not math.isfinite(args.tolerance_ms) or args.tolerance_ms <= 0:
        parser.error("--tolerance-ms must be finite and positive")
    try:
        print(json.dumps(evaluate(args.capture, read_gps(args.gps_csv), args.tolerance_ms), indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, IndexError, StopIteration, struct.error) as error:
        parser.exit(2, f"Cannot compare NCLT speed reference: {error}\n")


if __name__ == "__main__":
    main()

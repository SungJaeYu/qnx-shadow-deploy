#!/usr/bin/env python3
"""Summarize one joined producer and broker timing record from an opt-in capture."""
import argparse
import json
from pathlib import Path


def find_record(path, kind, sequence):
    with path.open(encoding="utf-8") as stream:
        prefix = '{"type":"' + kind + '",'
        for line in stream:
            if line.startswith(prefix):
                record = json.loads(line)
                if record["sequence"] == sequence:
                    return record
    return None


def paired_timing(directory, sequence):
    if (directory / "raw").is_dir():
        directory = directory / "raw"
    with (directory / "telemetry.jsonl").open(encoding="utf-8") as stream:
        meta = json.loads(next(stream))
        summary = next((json.loads(line) for line in stream if line.startswith('{"type":"summary",')), {})
    if sequence is None:
        if not summary.get("input_error"):
            raise ValueError("specify --sequence for a capture without an input error")
        sequence = summary["acquired_inputs"] + 1
    producer = find_record(directory / "producer.log", "replay_input_timing", sequence)
    broker_log = directory / "broker.log"
    broker = find_record(broker_log, "application_input_timing", sequence)
    if broker is None:
        broker = find_record(broker_log, "broker_input_timing", sequence)
    source_ns = previous = None
    with (directory / "source-timestamps.ns").open(encoding="ascii") as stream:
        for index, line in enumerate(stream, start=1):
            if index == sequence - 1:
                previous = int(line)
            if index == sequence:
                source_ns = int(line)
                break
    if producer and producer["source_ns"] != source_ns:
        raise ValueError("producer timing belongs to a different recording")
    result = {
        "sequence": sequence,
        "target_backend": meta.get("backend"),
        "source_ns": source_ns,
        "source_gap_ms": None if previous is None or source_ns is None else (source_ns - previous) / 1e6,
        "input_wait_ms": meta.get("input_wait_ms"),
        "ipc_budget_ms": meta.get("ipc_budget_ms"),
        "decision_deadline_ms": meta.get("deadline_ms"),
        "producer": producer,
        "broker": broker,
    }
    if producer and broker:
        expiry = broker.get("receive_deadline_ns", broker.get("wait_expiry_ns"))
        result.update(scheduled_minus_expiry_ms=(producer["scheduled_ns"] - expiry) / 1e6,
                      wake_minus_expiry_ms=(producer["wake_ns"] - expiry) / 1e6 if producer["wake_ns"] else None,
                      write_end_minus_expiry_ms=(producer["write_end_ns"] - expiry) / 1e6 if producer["write_end_ns"] else None)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("--sequence", type=int, help="one sequence, defaults to the broker's failed input")
    args = parser.parse_args()
    if args.sequence is not None and args.sequence < 1:
        parser.error("--sequence must be positive")
    try:
        print(json.dumps(paired_timing(args.capture, args.sequence), indent=2))
    except (OSError, ValueError, KeyError, StopIteration) as error:
        parser.exit(2, f"Timing evidence unavailable: {error}\n")


if __name__ == "__main__":
    main()

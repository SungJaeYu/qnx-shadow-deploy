#!/usr/bin/env python3
"""Verify model identity and recorded input equality for a motion comparison."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import statistics


def digest(path):
    with path.open("rb") as stream:
        checksum = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            checksum.update(chunk)
    return checksum.hexdigest()


def summarize(capture, trace, worker, manifest, model):
    expected = digest(model)
    metadata = dict(line.split("=", 1) for line in manifest.read_text(encoding="ascii").splitlines())
    if metadata.get("artifact") != expected or metadata.get("arg_0") != expected:
        raise ValueError("manifest does not identify the supplied model bytes")
    if (manifest.parent / metadata["executable"]).resolve() != worker.resolve():
        raise ValueError("manifest does not name the supplied worker")
    with trace.open(newline="", encoding="ascii") as stream:
        reader = csv.reader(stream)
        if next(reader, None) != ["source_ns", "payload_hex[ego-motion-v1]"]:
            raise ValueError("expected an ego-motion-v1 trace")
        inputs = [(int(stamp), bytes.fromhex(payload)) for stamp, payload in reader]
    with (capture / "source-timestamps.ns").open(encoding="ascii") as stream:
        if [int(line) for line in stream] != [stamp for stamp, _ in inputs]:
            raise ValueError("capture source timestamps differ from the supplied trace")
    with (capture / "telemetry.jsonl").open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream]
    if not rows or rows[-1].get("type") != "summary" or rows[0].get("deployment") != "observe":
        raise ValueError("expected a terminal observation capture")
    samples = [row for row in rows if row.get("type") == "sample"]
    sequences = [row["sequence"] for row in samples]
    if sequences != list(range(1, rows[-1]["acquired_inputs"] + 1)) or any(
            bytes.fromhex(row["input"]) != inputs[sequence - 1][1]
            for sequence, row in zip(sequences, samples)):
        raise ValueError("captured motion packets differ from the supplied trace prefix")
    events = [{key: row[key] for key in ("event", "after_sequence", "replayed", "reason")}
              for row in rows if row.get("type") == "deployment"]
    identities = {row["artifact"] for row in rows if row.get("type") == "deployment" and row.get("artifact")}
    identities.update(row["staged_artifact"]["label"] for row in samples if row.get("staged_artifact"))
    if identities != {expected}:
        raise ValueError("capture does not identify the expected model")
    steady = [row["candidate"]["latency_ms"] for row in samples if row.get("candidate_check") == "ok"
              and row.get("candidate") and row["candidate"].get("latency_ms") is not None]
    return {"model_sha256": expected, "manifest_sha256": digest(manifest), "worker_sha256": digest(worker),
            "source_sha256": digest(trace), "source_records": len(inputs), "matched_motion_packets": len(samples),
            "staging_events": events, "valid_candidate_latency_ms": {"count": len(steady),
                "mean": statistics.fmean(steady) if steady else None, "max": max(steady, default=None)}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("capture", "trace", "worker", "manifest", "model"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(summarize(args.capture, args.trace, args.worker, args.manifest, args.model),
                         indent=2, allow_nan=False))
    except (OSError, ValueError, IndexError, KeyError) as error:
        parser.exit(2, f"Cannot verify model comparison: {error}\n")


if __name__ == "__main__":
    main()

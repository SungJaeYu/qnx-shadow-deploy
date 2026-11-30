#!/usr/bin/env python3
"""Train a wheel-speed correction or embed a versioned model in a worker."""
import argparse
from bisect import bisect_left
import csv
import hashlib
import json
import math
from pathlib import Path
import struct

from evaluate_nclt import read_gps


PREPROCESSING = "ego-motion-wheel-speed-v1"
FEATURE_COUNT = 4
MIN_INTERVAL_NS = 50_000_000
MAX_INTERVAL_NS = 250_000_000
GPS_TOLERANCE_NS = 50_000_000
RIDGE = 0.01


def training_examples(trace, gps):
    times = [stamp for stamp, _ in gps]
    previous_ns, previous_speed = -1, None
    with trace.open(newline="", encoding="ascii") as stream:
        reader = csv.reader(stream)
        if next(reader, None) != ["source_ns", "payload_hex[ego-motion-v1]"]:
            raise ValueError("expected an ego-motion-v1 trace")
        for stamp, payload in reader:
            stamp = int(stamp)
            if not previous_ns < stamp < 2**64:
                raise ValueError("expected increasing unsigned nanosecond timestamps")
            speed, rate, presence, _ = struct.unpack("<ddBI", bytes.fromhex(payload))
            if presence not in (1, 2, 3) or not all(map(math.isfinite, (speed, rate))):
                raise ValueError("invalid training motion packet")
            dt = stamp - previous_ns
            last = previous_speed
            previous_ns, previous_speed = stamp, abs(speed) if presence == 3 else None
            if last is None or presence != 3 or not speed or not MIN_INTERVAL_NS <= dt <= MAX_INTERVAL_NS:
                continue
            after = bisect_left(times, stamp)
            reference_ns, reference_speed = min(gps[max(0, after - 1):after + 1], key=lambda fix: abs(fix[0] - stamp))
            if abs(reference_ns - stamp) <= GPS_TOLERANCE_NS:
                magnitude = abs(speed)
                features = (1.0, magnitude / 3.0, (magnitude - last) / (6e-9 * dt), abs(rate) / 2.0)
                yield features, reference_speed - magnitude


def fit(examples):
    """Solve the ridge normal equations by Cholesky factorization."""
    if len(examples) < FEATURE_COUNT:
        raise ValueError("insufficient matched, steady-state GPS examples")
    count = len(examples)
    indices = range(FEATURE_COUNT)
    matrix = [[math.fsum(x[i] * x[j] for x, _ in examples) / count for j in indices] for i in indices]
    target = [math.fsum(x[i] * y for x, y in examples) / count for i in indices]
    for i in range(1, FEATURE_COUNT):
        matrix[i][i] += RIDGE
    lower = [[0.0] * FEATURE_COUNT for _ in indices]
    for i in indices:
        for j in range(i + 1):
            remainder = matrix[i][j] - math.fsum(lower[i][k] * lower[j][k] for k in range(j))
            lower[i][j] = math.sqrt(remainder) if i == j else remainder / lower[j][j]
    forward = [0.0] * FEATURE_COUNT
    weights = [0.0] * FEATURE_COUNT
    for i in indices:
        forward[i] = (target[i] - math.fsum(lower[i][j] * forward[j] for j in range(i))) / lower[i][i]
    for i in reversed(indices):
        weights[i] = (forward[i] - math.fsum(lower[j][i] * weights[j] for j in range(i + 1, FEATURE_COUNT))) / lower[i][i]
    return weights


def read_model(raw):
    if len(raw) > 4096:
        raise ValueError("model exceeds 4096 bytes")
    model = json.loads(raw.decode("ascii"))
    if (not isinstance(model, dict) or set(model) != {"format", "preprocessing", "weights"}
            or type(model["format"]) is not int or model["format"] != 1
            or model["preprocessing"] != PREPROCESSING):
        raise ValueError("incompatible model format or preprocessing version")
    weights = model["weights"]
    if (not isinstance(weights, list) or len(weights) != FEATURE_COUNT
            or not all(type(w) in (int, float) and abs(w) <= 64 for w in weights)):
        raise ValueError("expected four finite model weights in [-64, 64]")
    return weights


def train(trace, gps_csv, output, bias_shift):
    examples = list(training_examples(trace, read_gps(gps_csv)))
    weights = fit(examples)
    weights[0] += bias_shift
    model = {"format": 1, "preprocessing": PREPROCESSING, "weights": [round(w, 12) for w in weights]}
    raw = (json.dumps(model, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("ascii")
    read_model(raw)
    output.write_bytes(raw)
    print(f"Fitted {len(examples)} matched examples. Model SHA-256 {hashlib.sha256(raw).hexdigest()}.")


def embed(path, header):
    raw = path.read_bytes()
    weights = read_model(raw)
    digest = hashlib.sha256(raw).hexdigest()
    values = ", ".join(float(w).hex() for w in weights)
    bytes_csv = ", ".join(str(byte) for byte in raw)
    header.write_text(f'#pragma once\nnamespace model_artifact {{\n'
                      f'constexpr char sha256[] = "{digest}";\n'
                      f'constexpr double weights[] = {{{values}}};\n'
                      f'constexpr unsigned char bytes[] = {{{bytes_csv}}};\n'
                      f'}} // namespace model_artifact\n', encoding="ascii")
    print(digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    training = commands.add_parser("train")
    training.add_argument("trace", type=Path)
    training.add_argument("gps", type=Path)
    training.add_argument("output", type=Path)
    training.add_argument("--bias-shift-mps", type=float, default=0.0, help="inject a known regression for qualification")
    embedding = commands.add_parser("embed")
    embedding.add_argument("model", type=Path)
    embedding.add_argument("header", type=Path)
    args = parser.parse_args()
    try:
        if args.command == "train":
            train(args.trace, args.gps, args.output, args.bias_shift_mps)
        else:
            embed(args.model, args.header)
    except (OSError, ValueError, csv.Error, struct.error) as error:
        parser.exit(2, f"Cannot {args.command} motion model: {error}\n")


if __name__ == "__main__":
    main()

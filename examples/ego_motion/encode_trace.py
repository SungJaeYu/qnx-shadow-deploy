#!/usr/bin/env python3
"""Convert recorded vehicle or robot motion to timestamped ego-motion-v1 packets."""
import argparse
import calendar
import csv
from contextlib import ExitStack
import datetime
import itertools
import math
import struct
import sys
import zipfile


def stamp_ns(text):
    seconds, fraction = text.split(".")
    if len(fraction) != 9 or not fraction.isascii() or not fraction.isdigit():
        raise ValueError(f"expected nanosecond timestamp, got {text!r}")
    stamp = datetime.datetime.strptime(seconds, "%Y-%m-%d %H:%M:%S")
    return calendar.timegm(stamp.timetuple()) * 1_000_000_000 + int(fraction)


def packet(timestamp, speed, rate, rate_age_us=0):
    channels = (speed, rate)
    if not all(math.isfinite(value) for value in channels if value is not None):
        raise ValueError("nonfinite motion channel")
    mask = sum(1 << i for i, value in enumerate(channels) if value is not None)
    return timestamp, struct.pack("<ddBI", speed or 0.0, rate or 0.0, mask, rate_age_us)


def kitti(archive, drive, start, count):
    base = f"data_poses/{drive}/oxts/"
    fields = [line.split(":", 1)[0].strip() for line in archive.read(base + "dataformat.txt").decode().splitlines()]
    speed_index, rate_index = fields.index("vf"), fields.index("wu")
    times = archive.read(base + "timestamps.txt").decode().splitlines()
    if start < 0 or not 1 <= count <= 1_000_000 or start + count > len(times):
        raise ValueError("requested frames outside the recording")
    for frame in range(start, start + count):
        values = archive.read(base + f"data/{frame:010d}.txt").split()
        timestamp = stamp_ns(times[frame])
        speed, rate = float(values[speed_index]), float(values[rate_index])
        yield packet(timestamp, speed, rate)


def imu_rates(stream):
    previous = -1
    for row in csv.reader(stream):
        if len(row) != 10:
            raise ValueError("expected ten NCLT ms25.csv fields")
        timestamp = int(row[0])
        if timestamp < previous:
            raise ValueError("NCLT IMU timestamps out of order")
        previous = timestamp
        # NCLT Microstrain is body-aligned, with positive angular rate about z-down.
        yield timestamp, -float(row[9])


def wheels(stream, start, count, interval_ms, gyro):
    following = next(gyro, None)
    latest = None
    # Retain the first real observation after each interval. Never fill gaps.
    previous_row = last_emitted = None
    emitted = 0
    for row in itertools.islice(csv.reader(stream), start, None):
        stamp_us, left, right = row
        stamp = int(stamp_us) * 1000
        if previous_row is not None and stamp <= previous_row:
            raise ValueError("NCLT wheel timestamps out of order")
        previous_row = stamp
        if last_emitted is not None and stamp - last_emitted < interval_ms * 1_000_000:
            continue
        while following is not None and following[0] <= stamp // 1000:
            latest = following
            following = next(gyro, None)
        age = stamp // 1000 - latest[0] if latest else 0
        rate = latest[1] if latest and age <= 30_000 else None
        yield packet(stamp, (float(left) + float(right)) / 2, rate, age if rate is not None else 0)
        last_emitted = stamp
        emitted += 1
        if emitted == count:
            return
    raise ValueError("requested wheel segment extends beyond the recording")


def normalized(stream):
    reader = csv.reader(stream)
    if next(reader, None) != ["source_ns", "forward_mps", "up_rate_radps"]:
        raise ValueError("expected source_ns,forward_mps,up_rate_radps")
    for timestamp, speed, rate in reader:
        yield packet(int(timestamp), float(speed) if speed else None, float(rate) if rate else None)


def write_trace(records, output):
    print("source_ns,payload_hex[ego-motion-v1]", file=output)
    previous = -1
    for stamp, payload in records:
        if not previous < stamp < 2**64:
            raise ValueError("expected increasing unsigned nanosecond timestamps")
        print(f"{stamp},{payload.hex()}", file=output)
        previous = stamp
    if previous < 0:
        raise ValueError("empty recording")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_subparsers(dest="source", required=True)
    k = source.add_parser("kitti", help="official KITTI-360 OXTS zip")
    k.add_argument("--drive", default="2013_05_28_drive_0000_sync")
    w = source.add_parser("nclt", help="NCLT wheels.csv")
    w.add_argument("--imu", help="matching session ms25.csv, optional")
    w.add_argument("--min-interval-ms", type=int, default=100)
    for dataset in (k, w):
        dataset.add_argument("--start", type=int, required=True, help="zero-based source row or frame")
        dataset.add_argument("--count", type=int, required=True, help="number of output observations")
    n = source.add_parser("csv", help="named motion channels in SI units, blank for missing channels")
    for dataset in (k, w, n):
        dataset.add_argument("input")
    args = parser.parse_args()
    try:
        if args.source != "csv" and (args.start < 0 or not 1 <= args.count <= 1_000_000):
            raise ValueError("invalid segment range")
        if args.source == "kitti":
            with zipfile.ZipFile(args.input) as archive:
                write_trace(kitti(archive, args.drive, args.start, args.count), sys.stdout)
        else:
            with ExitStack() as files:
                stream = files.enter_context(open(args.input, newline="", encoding="utf-8"))
                gyro = iter(())
                if args.source == "nclt" and args.imu:
                    gyro = imu_rates(files.enter_context(open(args.imu, newline="", encoding="utf-8")))
                if args.source == "nclt" and args.min_interval_ms < 0:
                    raise ValueError("invalid decimation interval")
                records = (wheels(stream, args.start, args.count, args.min_interval_ms, gyro)
                           if args.source == "nclt" else normalized(stream))
                write_trace(records, sys.stdout)
    except (OSError, ValueError, IndexError, KeyError, zipfile.BadZipFile) as error:
        parser.exit(2, f"conversion failed: {error}\n")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Import decoded CAN signals or stamped ROS 2 messages into the motion trial on the host."""
import argparse
import csv
from itertools import groupby, islice
import math
from pathlib import Path
import sys

from encode_trace import packet, write_trace

MAX_AGE_NS = 30_000_000


def motion_tick(stamp, speed, latest):
    if latest is None or latest[1] is None or stamp - latest[0] > MAX_AGE_NS:
        return packet(stamp, speed, None)
    age = stamp - latest[0]
    if age < 0:
        raise ValueError("future gyro observation")
    return packet(stamp, speed, latest[1], age // 1000)


def can_records(stream, args):
    reader = csv.DictReader(stream)
    fields = [args.time_field, args.signal_field, args.value_field]
    if len(set(fields)) != 3 or not all(field in (reader.fieldnames or []) for field in fields):
        raise ValueError(f"expected distinct decoded CAN columns {fields!r}")
    if args.speed_signal == args.rate_signal:
        raise ValueError("speed and angular rate need distinct signal names")
    time_scale = {"ns": 1, "us": 1000, "ms": 1_000_000}[args.time_unit]
    latest = None
    previous = -1
    for stamp, rows in groupby(reader, lambda row: int(row[args.time_field]) * time_scale):
        if stamp <= previous:
            raise ValueError("decoded CAN timestamps must be in order")
        previous = stamp
        signals = {}
        for row in rows:
            name = row[args.signal_field]
            if name not in (args.speed_signal, args.rate_signal):
                continue
            if name in signals:
                raise ValueError(f"duplicate {name} at {stamp}")
            value = row[args.value_field].strip()
            signals[name] = float(value) if value else None
        if args.rate_signal in signals:
            rate = signals[args.rate_signal]
            if rate is not None:
                rate = (math.radians(rate) if args.rate_unit == "deg/s" else rate) * args.rate_sign
            latest = stamp, rate
        speed = signals.get(args.speed_signal)
        if speed is not None:
            yield motion_tick(stamp, speed / 3.6 if args.speed_unit == "km/h" else speed, latest)


def stamped_messages(reader, topic, msgtype):
    connections = [c for c in reader.connections if c.topic == topic]
    if not connections or any(c.msgtype != msgtype for c in connections):
        raise ValueError(f"expected {msgtype} on {topic}")
    previous = -1
    for connection, _, data in reader.messages(connections=connections):
        msg = reader.deserialize(data, connection.msgtype)
        clock = msg.header.stamp
        if not 0 <= clock.nanosec < 1_000_000_000:
            raise ValueError(f"invalid header stamp on {topic}")
        stamp = clock.sec * 1_000_000_000 + clock.nanosec
        if stamp <= previous:
            raise ValueError(f"nonmonotonic header stamps on {topic}")
        previous = stamp
        yield stamp, msg


def gyro_messages(reader, args):
    for stamp, msg in stamped_messages(reader, args.imu_topic, "sensor_msgs/msg/Imu"):
        if msg.header.frame_id != (args.imu_frame or args.body_frame):
            raise ValueError(f"unexpected IMU frame {msg.header.frame_id!r}")
        axis = args.gyro_axis[-1]
        sign = -1 if args.gyro_axis.startswith("-") else 1
        rate = None if msg.angular_velocity_covariance[0] == -1 else sign * getattr(msg.angular_velocity, axis)
        yield stamp, rate


def ros_records(args):
    try:
        from rosbags.highlevel import AnyReader
    except ImportError as error:
        raise ValueError("install the host dependency with python -m pip install rosbags==0.11.0") from error
    # Independent cursors let IMU messages be joined by acquisition time even
    # when recorder arrival order differs between the two topics.
    with AnyReader([args.input]) as odom, AnyReader([args.input]) as imu:
        gyro = gyro_messages(imu, args)
        following = next(gyro, None)
        latest = None
        for stamp, msg in stamped_messages(odom, args.odom_topic, "nav_msgs/msg/Odometry"):
            if msg.child_frame_id != args.body_frame:
                raise ValueError(f"unexpected odometry twist frame {msg.child_frame_id!r}")
            while following is not None and following[0] <= stamp:
                latest = following
                following = next(gyro, None)
            yield motion_tick(stamp, msg.twist.twist.linear.x, latest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    can = sub.add_parser("can", help="decoded long-format CAN CSV")
    can.add_argument("--time-field", default="timestamp")
    can.add_argument("--signal-field", default="signal")
    can.add_argument("--value-field", default="value")
    can.add_argument("--time-unit", required=True, choices=["ns", "us", "ms"])
    can.add_argument("--speed-signal", required=True)
    can.add_argument("--speed-unit", required=True, choices=["m/s", "km/h"])
    can.add_argument("--rate-signal", required=True)
    can.add_argument("--rate-unit", required=True, choices=["rad/s", "deg/s"])
    can.add_argument("--rate-sign", required=True, type=int, choices=[-1, 1])
    ros = sub.add_parser("ros2", help="recorded ROS 2 odometry and IMU")
    ros.add_argument("--odom-topic", required=True)
    ros.add_argument("--imu-topic", required=True)
    ros.add_argument("--body-frame", required=True, help="forward-x body frame used for odometry twist")
    ros.add_argument("--imu-frame", help="expected sensor frame, defaults to the body frame")
    ros.add_argument("--gyro-axis", choices=["x", "y", "z", "-x", "-y", "-z"], default="z",
                     help="signed sensor axis corresponding to the output up axis")
    for mode in (can, ros):
        mode.add_argument("input", type=Path)
        mode.add_argument("--start", type=int, default=0, help="skip this many speed/odometry ticks")
        mode.add_argument("--count", type=int, help="maximum output observations")
    args = parser.parse_args()
    if args.start < 0 or (args.count is not None and args.count < 1):
        parser.error("invalid segment")
    def write(records):
        stop = None if args.count is None else args.start + args.count
        write_trace(islice(records, args.start, stop), sys.stdout)
    try:
        if args.mode == "ros2":
            write(ros_records(args))
        else:
            with args.input.open(newline="", encoding="utf-8") as stream:
                write(can_records(stream, args))
    except (OSError, ValueError, RuntimeError, KeyError, csv.Error) as error:
        parser.exit(2, f"conversion failed: {error}\n")


if __name__ == "__main__":
    main()

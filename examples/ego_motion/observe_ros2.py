#!/usr/bin/env python3
"""Capture a read-only ROS 2 Odometry topic with the installed Linux motion kit."""
import argparse
import csv
import ctypes
import errno
import os
import signal
from contextlib import ExitStack, contextmanager
from pathlib import Path
import subprocess
import sys
import time

import rclpy
from nav_msgs.msg import Odometry
from rclpy.signals import SignalHandlerOptions
from rclpy.qos import QoSProfile, ReliabilityPolicy


@contextmanager
def child(command, **kwargs):
    process = subprocess.Popen(command, start_new_session=True, **kwargs)
    try:
        yield process
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def capture(args, node):
    kit = Path(__file__).resolve().parents[1]
    binaries = kit / "bin"
    write = ctypes.CDLL(str(kit / "lib/libshadow-ros2-motion.so"), use_errno=True).shadow_write_odometry
    write.argtypes = (ctypes.c_int, ctypes.c_uint64, ctypes.c_uint64, ctypes.c_double, ctypes.c_double)
    write.restype = ctypes.c_int
    profile = kit / "share/shadowdeploy/ego_motion/profile-arrival-125.conf"
    manifest = binaries / "motion.manifest"
    broker = binaries / "shadow-application"
    stage = int(subprocess.check_output([broker, "--inspect-candidate", profile, manifest], text=True))
    if args.samples <= stage:
        raise ValueError(f"--samples must exceed the candidate replay count ({stage})")

    received = None

    def receive(msg):
        nonlocal received
        received = (time.monotonic_ns(), msg)
        if msg.child_frame_id != args.body_frame:
            raise ValueError(f"expected child_frame_id {args.body_frame!r}, received {msg.child_frame_id!r}")

    qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
    node.create_subscription(Odometry, args.topic, receive, qos)
    deadline = time.monotonic() + args.discovery_timeout
    while received is None:
        if time.monotonic() >= deadline:
            raise TimeoutError(f"no Odometry on {args.topic} within {args.discovery_timeout:g} s")
        rclpy.spin_once(node, timeout_sec=0.1)
    # Establish discovery before starting the broker's bounded first-input wait.
    received = None
    args.capture.mkdir()
    with ExitStack() as stack:
        def output(name):
            return stack.enter_context((args.capture / name).open("w", newline=""))

        stamps = csv.writer(output("ros-stamps.csv"))
        stamps.writerow(("sequence", "ros_header_ns", "callback_monotonic_ns"))
        recorder = stack.enter_context(child(["cat"], stdin=subprocess.PIPE, stdout=output("telemetry.jsonl")))
        stack.callback(recorder.stdin.close)
        receiver = stack.enter_context(child([binaries / "shadow-receive-authority"],
                                             stdin=subprocess.PIPE, stdout=output("authority.receipts")))
        stack.callback(receiver.stdin.close)
        authority_fd = receiver.stdin.fileno()
        read_fd, write_fd = os.pipe()
        input_reader = stack.enter_context(os.fdopen(read_fd, "rb"))
        input_writer = stack.enter_context(os.fdopen(write_fd, "wb"))
        service = stack.enter_context(child(
            [broker, "--config", profile, "--worker", binaries / "motion-incumbent",
             "--candidate-manifest", manifest, "--stage-at", str(stage), "--samples", str(args.samples),
             "--application-fd", str(read_fd), "--output-fd", str(authority_fd)],
            pass_fds=(read_fd, authority_fd), stdin=subprocess.DEVNULL, stdout=recorder.stdin,
            stderr=output("broker.log")))
        receiver.stdin.close()
        recorder.stdin.close()
        input_reader.close()
        fd = input_writer.fileno()
        os.set_blocking(fd, False)
        sequence = 0
        while sequence < args.samples and service.poll() is None:
            rclpy.spin_once(node, timeout_sec=0.1)
            if received is None:
                continue
            timestamp, msg = received
            received = None
            sequence += 1
            twist = msg.twist.twist
            if write(fd, sequence, timestamp, twist.linear.x, twist.angular.z) != 0:
                error = ctypes.get_errno()
                if error == errno.EPIPE:
                    break  # Read the broker's original error after the output streams drain.
                raise OSError(error, f"observation pipe at sample {sequence}: {os.strerror(error)}")
            stamp = msg.header.stamp
            stamps.writerow((sequence, stamp.sec * 1_000_000_000 + stamp.nanosec, timestamp))
        input_writer.close()
        status = service.wait(timeout=5)
        if recorder.wait(timeout=5):
            raise RuntimeError("telemetry recording failed")
        if receiver.wait(timeout=5):
            raise RuntimeError("independent receiver failed")
        if status:
            log = args.capture / "broker.log"
            detail = log.read_text().strip()
            raise RuntimeError(f"broker exited with status {status}: {detail} ({log})")
    return subprocess.run([sys.executable, kit / "host/comparison_report.py", args.capture]).returncode


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, help="new capture directory")
    parser.add_argument("--topic", default="/odom")
    parser.add_argument("--body-frame", default="base_link", help="child frame with x forward, z up")
    parser.add_argument("--samples", type=int, default=40)
    parser.add_argument("--discovery-timeout", type=int, default=15, metavar="SECONDS")
    args = parser.parse_args()
    if args.capture.exists() or args.discovery_timeout <= 0:
        parser.error("use a new capture directory and a positive discovery timeout")
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    node = rclpy.create_node("shadow_odometry_observer")
    try:
        return capture(args, node)
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Observation failed: {exc}", file=sys.stderr)
        return 2
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    sys.exit(main())

"""Exercise the installed Linux observer with a live 10 Hz ROS 2 publisher."""
import argparse
import csv
import json
from pathlib import Path
import signal
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from contextlib import ExitStack

from nav_msgs.msg import Odometry
import rclpy
from rclpy.qos import qos_profile_sensor_data


def verify(kit, root):
    topic = "/shadow_test_" + uuid.uuid4().hex
    node = rclpy.create_node("shadow_observer_test")
    try:
        publisher = node.create_publisher(Odometry, topic, 10)
        seen = []

        def receive(msg):
            seen.append(msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec)

        node.create_subscription(Odometry, topic, receive, qos_profile_sensor_data)

        def publish():
            msg = Odometry()
            msg.header.stamp = node.get_clock().now().to_msg()
            msg.child_frame_id = "base_link"
            msg.twist.twist.linear.x = 1.0
            msg.twist.twist.angular.z = 0.4
            publisher.publish(msg)

        node.create_timer(0.1, publish)

        def spin_until(condition, seconds=20):
            deadline = time.monotonic() + seconds
            while not condition():
                if time.monotonic() >= deadline:
                    raise RuntimeError("timed out waiting for ROS observation")
                rclpy.spin_once(node, timeout_sec=0.1)

        def start(stack, capture, count):
            observer = subprocess.Popen([sys.executable, kit / "bin/observe_ros2.py", capture,
                                         "--topic", topic, "--samples", str(count)])
            def stop():
                if observer.poll() is None:
                    observer.terminate()
                    try:
                        observer.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        observer.kill()
                        observer.wait()
            stack.callback(stop)
            return observer

        with ExitStack() as stack:
            capture = root / "complete"
            observer = start(stack, capture, 24)
            spin_until(lambda: observer.poll() is not None)
            assert observer.returncode == 0, "healthy comparison failed"
            report = json.loads(subprocess.check_output(
                [sys.executable, kit / "host/comparison_report.py", capture, "--json"]))
            assert report["verdict"] == "eligible" and report["incumbent_receipts"] == 24
            with (capture / "ros-stamps.csv").open() as stream:
                stamps = list(csv.DictReader(stream))
            assert len(stamps) == 24 and all(int(s["ros_header_ns"]) in seen for s in stamps)
            records = [json.loads(line) for line in (capture / "telemetry.jsonl").read_text().splitlines()]
            samples = [row for row in records if row["type"] == "sample"]
            assert len(samples) == 24
            for sample, stamp in zip(samples, stamps):
                assert sample["acquired_ns"] == int(stamp["callback_monotonic_ns"])
                assert struct.unpack("<ddBI", bytes.fromhex(sample["input"])) == (1.0, 0.4, 3, 0)
            trial = root / "interrupted"
            observer = start(stack, trial, 1000)
            receipts = trial / "authority.receipts"
            spin_until(lambda: observer.poll() is not None or (receipts.exists() and receipts.stat().st_size > 0))
            assert observer.poll() is None, "observer exited before interruption"
            observer.send_signal(signal.SIGTERM)
            spin_until(lambda: observer.poll() is not None)
            assert observer.returncode == 130, "observer did not stop cleanly"
            stopped = node.get_clock().now().nanoseconds
            spin_until(lambda: sum(stamp > stopped for stamp in seen) >= 3, seconds=5)
            print("Independent subscriber received three newly stamped messages after observer shutdown.")
    finally:
        node.destroy_node()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path)
    args = parser.parse_args()
    rclpy.init(args=[])
    try:
        with tempfile.TemporaryDirectory() as root:
            verify(args.kit.resolve(), Path(root))
    finally:
        rclpy.shutdown()

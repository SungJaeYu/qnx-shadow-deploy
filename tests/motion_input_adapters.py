"""Test decoded CAN mapping and a round trip through a real ROS 2 SQLite bag container."""
import importlib.util
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

EXAMPLE = Path(__file__).resolve().parents[1] / "examples/ego_motion"


def convert(*args):
    return subprocess.run([sys.executable, EXAMPLE / "stack_trace.py", *args], text=True, capture_output=True)


def records(run):
    if run.returncode:
        raise AssertionError(run.stderr)
    lines = run.stdout.splitlines()
    assert lines[0] == "source_ns,payload_hex[ego-motion-v1]"
    return [(int(t), struct.unpack("<ddBI", bytes.fromhex(payload)))
            for t, payload in (line.split(",") for line in lines[1:])]


class MotionInputs(unittest.TestCase):
    def test_can_units_alignment_and_availability(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "decoded.csv"
            path.write_text("time_us,signal,value\n100000,speed,36\n100000,gyro,-90\n"
                            "110000,speed,18\n160000,speed,0\n170000,gyro,\n175000,speed,9\n")
            args = ["can", path, "--time-field", "time_us", "--time-unit", "us",
                    "--speed-signal", "speed", "--speed-unit", "km/h", "--rate-signal", "gyro",
                    "--rate-unit", "deg/s", "--rate-sign", "-1"]
            data = records(convert(*args))
            self.assertEqual(data[0], (100000000, (10.0, math.pi / 2, 3, 0)))
            self.assertEqual(data[1][1], (5.0, math.pi / 2, 3, 10000))
            self.assertEqual(data[2][1], (0.0, 0.0, 1, 0))
            self.assertEqual(data[3][1], (2.5, 0.0, 1, 0))
            with path.open("a") as f:
                f.write("100000,speed,3\n")
            self.assertNotEqual(convert(*args).returncode, 0)

    def test_offline_gps_uses_valid_nearby_fixes_and_compares_same_samples(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "source-timestamps.ns").write_text("100000000\n200000000\n300000000\n")
            gps = root / "gps.csv"
            gps.write_text("65000,2,0,0,0,0,0,2.5\n94000,1,0,0,0,0,0,15\n"
                           "200000,3,0,0,0,0,0,2\n300000,3,0,0,0,0,0,nan\n")
            def result(speed, rate):
                return {"payload_hex": struct.pack("<ddBI", speed, rate, 3, 0).hex()}
            rows = [{"type": "meta", "contract_id": "ego-motion-v1"}]
            for seq in range(1, 4):
                rows.append({"type": "sample", "sequence": seq,
                             "baseline": result(-2, 0.0), "baseline_check": "ok",
                             "candidate": result(-3, 0.5) if seq != 1 else None,
                             "candidate_check": "ok" if seq != 1 else "not_running"})
            (root / "telemetry.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
            run = subprocess.run([sys.executable, EXAMPLE / "evaluate_nclt.py", root, gps], text=True, capture_output=True)
            self.assertEqual(run.returncode, 0, run.stderr)
            report = json.loads(run.stdout)
            self.assertEqual(report["baseline_vs_gps"]["count"], 2)
            self.assertEqual(report["baseline_vs_gps"]["mae"], 0.25)
            self.assertEqual(report["baseline_vs_gps_paired"], {"count": 1, "mae": 0, "rmse": 0})
            self.assertEqual(report["candidate_vs_gps_paired"], {"count": 1, "mae": 1, "rmse": 1})
            self.assertEqual(report["maximum_match_offset_ms"], 35)
            self.assertEqual(report["candidate_minus_baseline_angular_rate"]["mae"], 0.5)

    @unittest.skipUnless(importlib.util.find_spec("rosbags"), "optional rosbags host dependency")
    def test_ros2_sqlite_bag(self):
        import numpy as np
        from rosbags.rosbag2 import Writer
        from rosbags.typesys import Stores, get_typestore
        types = get_typestore(Stores.ROS2_HUMBLE)
        g = lambda name: types.types["geometry_msgs/msg/" + name]
        vec = g("Vector3")(0., 0., 0.)
        q = g("Quaternion")(0., 0., 0., 1.)
        pose = g("PoseWithCovariance")(g("Pose")(g("Point")(0., 0., 0.), q), np.zeros(36))
        twist = g("TwistWithCovariance")(g("Twist")(g("Vector3")(3., 0., 0.), vec), np.zeros(36))
        header = types.types["std_msgs/msg/Header"]
        time = types.types["builtin_interfaces/msg/Time"]
        with tempfile.TemporaryDirectory() as directory:
            bag = Path(directory) / "motion"
            with Writer(bag, version=9) as writer:
                odom = writer.add_connection("/odom", "nav_msgs/msg/Odometry", typestore=types)
                imu = writer.add_connection("/imu", "sensor_msgs/msg/Imu", typestore=types)
                # Recorder arrival order differs from header acquisition order across topics.
                for arrival, (topic, ms) in enumerate([(odom, 100), (imu, 90), (imu, 105),
                                                        (odom, 110), (odom, 170), (imu, 175), (odom, 180)]):
                    stamp = time(1, ms * 1_000_000)
                    if topic == imu:
                        covariance = np.zeros(9)
                        if ms == 175:
                            covariance[0] = -1.
                        message = types.types[imu.msgtype](header(stamp, "imu_down"), q, np.zeros(9),
                            g("Vector3")(0., 0., -ms / 1000), covariance, vec, np.zeros(9))
                    else:
                        message = types.types[odom.msgtype](header(stamp, "map"), "base_link", pose, twist)
                    writer.write(topic, 2_000_000_000 + arrival, types.serialize_cdr(message, topic.msgtype))
            args = ["ros2", bag, "--odom-topic", "/odom", "--imu-topic", "/imu", "--body-frame", "base_link",
                    "--imu-frame", "imu_down", "--gyro-axis=-z"]
            data = records(convert(*args))
            self.assertEqual(data[0], (1100000000, (3., .09, 3, 10000)))
            self.assertEqual(data[1], (1110000000, (3., .105, 3, 5000)))
            self.assertEqual([row[1] for row in data[2:]], [(3., 0., 1, 0)] * 2)
            self.assertNotEqual(convert(*args, "--body-frame", "map").returncode, 0)


if __name__ == "__main__":
    unittest.main()

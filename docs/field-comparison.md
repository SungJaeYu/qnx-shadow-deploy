# Compare a vehicle or robot module on a recording

This trial compares two stateful C++ estimators that feed a localization or diagnostic consumer. Each sees the same forward-speed and angular-rate measurements. The incumbent uses a 50 ms filter time constant and the candidate uses 200 ms. Both use acquisition intervals and reset a channel when it becomes available again. A separate receiver timestamps each incumbent output. [Measured host results](evidence/field-comparison.md)

## Run on the host

On Linux or macOS, start at the repository root with CMake 3.20+, C11 and C++17 compilers, and Python 3.9+. Build the kit and replay its 20 bundled synthetic samples:

```sh
cmake -S examples/ego_motion -B build-motion -DBUILD_TESTING=OFF
cmake --build build-motion --parallel 2
cmake --install build-motion --prefix "$PWD/motion-kit"
python3 motion-kit/host/compare.py motion-kit/share/shadowdeploy/ego_motion/reference.csv host-capture
```

Look for `eligible` and `Incumbent receipts 20/20` with zero late receipts. In the [Workbench](../README.md#run-the-host-demo), select **Run evidence → Open recording or report** and open `host-capture/comparison.json`. The original broker recording and receiver log are in `host-capture/raw/`. Choose a new capture directory for each run. Exit codes are 0 for eligible, 1 for rejected and 2 for incomplete, insufficient or invalid evidence.

To use your own recording, supply a CSV named `team.csv` with the header `source_ns,forward_mps,up_rate_radps` and run:

```sh
python3 motion-kit/host/encode_trace.py csv team.csv > motion.csv
python3 motion-kit/host/compare.py motion.csv team-capture
```

The host CLI and Workbench read the same versioned report. The report identifies the earliest confirmed failure sequence across input, candidate and delivery events. If two failures share a sequence, the independent delivery failure takes precedence. A short comparison can end with insufficient evidence and an unavailable failure sequence. The report keeps processed and planned inputs, valid candidate observations, and independent receipt evidence distinct. An absent receipt file means receipt evidence is unavailable. A missing receipt on a confirmed broker write is a delivery failure. The capture's source clock, the target's acquisition and decision times, and independent receiver times carry separate labels.

For a scalar residual failure the report shows the source measurement, candidate or incumbent value, absolute residual, limit, unit and required consecutive violation count. It reports the observed streak only when the recorded samples establish the complete streak. Missing telemetry or unseen replay history can leave the count unavailable. Preparation failures can identify a candidate through the matching deployment event even when replay output values are unavailable. Candidate IPC cutoffs, stale input and receiver deadlines have separate reasons. For a late independent receipt the report includes the value or payload the receiver got and its receipt time.

To inspect individual samples, open `telemetry.jsonl` in the same file picker. The native recording view opens at the first failure or eligibility event and shows input, incumbent and candidate fields for the selected sample. Independent delivery requires the receiver log. Capture-only instructions for a QNX target are below.

## Import measured data

Use the original archives from the dataset owners. These commands select the same segments as the measured run.

```sh
python3 motion-kit/host/encode_trace.py kitti data_poses_oxts.zip \
  --drive 2013_05_28_drive_0000_sync --start 1000 --count 60 > car.csv

tar -xzf 2012-01-08_sen.tar.gz 2012-01-08/wheels.csv 2012-01-08/ms25.csv
python3 motion-kit/host/encode_trace.py nclt 2012-01-08/wheels.csv \
  --imu 2012-01-08/ms25.csv --start 15000 --count 60 > robot.csv

python3 motion-kit/host/compare.py car.csv car-capture
python3 motion-kit/host/compare.py robot.csv robot-capture
```

| Source | Forward speed in m/s | Angular rate in rad/s | Alignment |
| --- | --- | --- | --- |
| KITTI-360 OXTS | `vf`, forward parallel to the earth surface | `wu`, about the upward axis | Named fields in the same OXTS record, using its nanosecond timestamp |
| NCLT Segway | Mean of signed left and right wheel speeds | Negative of Microstrain column 10, converting body z-down to positive about body up | On retained wheel ticks, take the latest IMU time at or before the tick. Clear the gyro presence bit above 30 ms age. |
| Synchronous team CSV | Signed forward speed | Positive about the defined up axis | Supply strictly increasing integer nanoseconds. Leave a missing channel blank. |

NCLT emits the first real wheel sample at least 100 ms after the previous retained one by default. Adjust `--min-interval-ms` for another profile. Wheel odometry can slip and the body-up axis can tilt with the platform. Compare estimates in the frame defined for each integration. The presence bits mean a measurement was supplied. They carry no estimate of accuracy. Source archives, session IDs and hashes are in the [evidence record](evidence/field-comparison.md). [KITTI-360](https://www.cvlibs.net/datasets/kitti-360/download.php) · [NCLT sensor archives](https://robots.engin.umich.edu/nclt/) · [NCLT sensor frames and fields, tables 4 and 8](https://robots.engin.umich.edu/nclt/nclt.pdf)

## Evaluate speed against the separate NCLT GPS stream

Keep GPS outside the worker input. Use the GPS fixes as an offline reference after the wheel and Microstrain comparison. Table 7 specifies the acquisition clock in microseconds, fix mode and speed over ground in m/s. [NCLT data documentation](https://robots.engin.umich.edu/nclt/nclt.pdf)

```sh
tar -xzf 2012-01-08_sen.tar.gz 2012-01-08/gps.csv
python3 motion-kit/host/evaluate_nclt.py robot-capture 2012-01-08/gps.csv
```

The evaluator converts reference times to the recorded input's nanosecond clock. It matches the nearest mode-2 or better fix with a finite nonnegative speed within 50 ms, with no interpolation. It reports matched coverage and the maximum clock offset, and computes MAE and RMSE against the magnitude of forward speed. The paired metrics use the exact same observations for both workers. GPS ground speed is a proxy because lateral motion and terrain can separate it from body-forward speed. It carries no forward/reverse sign or independent angular-rate reference. For angular rate, use the reported candidate–incumbent agreement. The car importer uses both channels from OXTS, so its comparison reports agreement against the input and output continuity.

## Connect your application

Copy `examples/ego_motion` into your project and configure with `-DSHADOWDEPLOY_SOURCE=/absolute/path/to/qnx-shadow-deploy`. Replace `update()` in the worker or pass separate `-DMOTION_INCUMBENT_SOURCE=...` and `-DMOTION_CANDIDATE_SOURCE=...` files. The worker wrapper handles IPC. The application-owned adapter validates samples, outputs and handoff continuity. For a different schema update the contract ID, sizes, manifest arguments and host field dictionary together.

The `ego-motion-v1` input and output are each 21 bytes. Offsets 0 and 8 contain little-endian binary64 speed and angular rate. Byte 16 contains the presence bits, 1 for speed and 2 for rate. Offset 17 holds a little-endian uint32 angular-rate age in microseconds. A missing channel is encoded as zero with its bit cleared. The adapter rejects a completely empty measurement, values outside the configured physical range, and changes to the declared availability. Its trial output residual limits are 2 m/s and 0.35 rad/s relative to the same input. To change the built-in adapter limits shown in the video, edit `motion-fields.json` and rebuild. To add a release rule over an always-present numeric field, compile a [YAML validation profile](application-contracts.md#named-validation-rules) and pass the generated profile to `examples/run_comparison.sh`. These additional rules run during live shadow qualification after the adapter accepts the sample. For channels whose presence changes between samples, keep the presence-bit check in the adapter. The broker uses those values to check the candidate and writes the dictionary into run metadata. The report uses the captured rules. When examining older captures, you can supply `--fields PATH`. The report labels those limits as externally supplied. A dictionary that conflicts with a recorded snapshot makes the comparison inconclusive.

For live inputs, see [Observe a copy of live inputs](#observe-a-copy-of-live-inputs). The application owns stack-specific CAN decoding and ROS subscriptions. One single-channel service can use [the scalar application profile](application-contracts.md) and a CSV header such as `source_ns,enclosure_temperature[degC]` with `deployment=observe`. Run `examples/run_comparison.sh BROKER RECEIVER PROFILE INCUMBENT CANDIDATE_MANIFEST CSV NEW_DIRECTORY` for either contract.

The runner validates the full CSV and records the original clock in `source-timestamps.ns`. Sequence 1 starts after broker and receiver readiness. Replay schedules subsequent inputs at their original relative intervals on the target monotonic clock. Late producer wakeups consume the deadline budget. A gap beyond the broker input wait ends the comparison with an input error. The report lists skipped nominal slots separately from missing receiver records. The 100 ms period and 65 ms deadline in this motion profile apply to this specific trial. A successful replay records eligibility for the observed window. A later deployment starts a new qualification run.

## Observe a copy of live inputs

Use a separate broker process and a profile with `deployment=observe`. Obtain a read-only subscription or mirror from the application. Keep the operational output on the existing service's path. The adapter sends copies to the observation broker on `--application-fd` and preserves each sample's target-local monotonic acquisition time. For native payloads, use `shadow_application_write` and a defined mapping from the source clock. Keep the mirror off the operational service's blocking path. If delivery of a copy fails, leave the gap visible in the diagnostic stream. Connect the observation broker's `--output-fd` only to a separate `shadow-receive-authority` process.

Run with `--control-stdin --until-stopped` for an operator-controlled trial, or use `--samples` for a bounded run. Give the incumbent executable to `--worker`. Once the broker has collected at least the manifest's `replay_samples` acquisitions, enter `stage /path/to/candidate.manifest` on the broker's stdin. The candidate builds its state from replay and has to pass the live qualification, switch and fallback checks. The broker records `deployment=observe` in metadata and keeps the incumbent on the benchmark output pipe throughout the trial.

Enter `cancel` to retire the candidate, including one that has become eligible. Wait for the terminal event before staging a replacement. If the broker reports that cleanup is pending, retry after cleanup finishes. Use SIGINT or SIGTERM on the broker to finish an open-ended trial. Preserve its stdout as `telemetry.jsonl` and the independent receiver's stdout as `authority.receipts` in the same capture directory. Run `python3 tools/comparison_report.py CAPTURE --json` to inspect candidate coverage, skipped nominal slots, and incumbent delivery. The report records the first comparison failure, any terminal input error, and whether the broker received a stop signal. A stopped open-ended run can retain eligibility if the current candidate passed and its delivery evidence is complete. An earlier stop can report insufficient evidence.

Observation starts its own incumbent worker. Only a durable deployment broker opens or replaces a durable service descriptor. A later deployment requires an explicit deployment run with the normal continuous or durable profile. That run qualifies the candidate again before probation and can roll back on a fault.

`ctest --test-dir build -R '^observe-comparison$' --output-on-failure` runs the host integration fixture. It mirrors scalar live samples from a simulated operational service, drives semantic rejection, a slow candidate, a disconnected candidate, cancellation and a healthy retry, and checks every benchmark receipt with the independent receiver. A separate run stops the observer and verifies that the simulated operational service continues producing outputs.

### Observe ROS 2 odometry on Linux

The optional ROS 2 Jazzy example runs the subscriber, comparison broker and independent receiver on the same Linux host. It subscribes to `nav_msgs/msg/Odometry` and compares two builds using copies of the received body twist. The operational publisher and its consumers keep their existing connection. No robot is needed for the walkthrough.

From the repository root on a Linux host with ROS 2 Jazzy, `rclpy`, `nav_msgs`, CMake and C/C++ compilers:

```sh
source /opt/ros/jazzy/setup.bash
cmake -S examples/ego_motion -B build-ros -DBUILD_TESTING=OFF -DMOTION_ROS2_OBSERVER=ON
cmake --build build-ros --parallel 2
cmake --install build-ros --prefix "$PWD/motion-kit-ros"
```

In a second ROS-sourced terminal, publish a steady 10 Hz test stream. Keep it running for the comparison. For a robot already publishing odometry, use its topic and skip this publisher.

```sh
ros2 topic pub -r 10 /shadow_demo/odom nav_msgs/msg/Odometry \
  '{header: auto, child_frame_id: base_link, twist: {twist: {linear: {x: 1.0}, angular: {z: 0.4}}}}'
```

In the first terminal, capture 24 messages in a new directory:

```sh
python3 motion-kit-ros/bin/observe_ros2.py ros-capture --topic /shadow_demo/odom --samples 24
python3 motion-kit-ros/host/comparison_report.py ros-capture --json > ros-capture/comparison.json
ros2 topic echo /shadow_demo/odom --once --field header.stamp
```

With the supplied workers and timely delivery, expect `eligible` and 24/24 on-time incumbent receipts. The final command subscribes after the observer exits and receives a fresh message from the original publisher. Load `comparison.json` in the Workbench. The observer returns 0 for eligibility, 1 for a verified rejection, and 2 for an inconclusive comparison or setup failure. The independent receipts belong to the observation broker's copy of the incumbent.

For your own topic, set `--topic /odom --body-frame base_link` to match its name and child frame. The frame must have x forward and z up. The example copies `twist.twist.linear.x` (m/s) and `twist.twist.angular.z` (rad/s) from the same message. A different frame requires an explicit transform before this mapping. Use a 10 Hz stream with the installed 100 ms period, 65 ms deadline and 125 ms input wait, or adapt the observe profile for your actual cadence. Supply your estimator with `-DMOTION_CANDIDATE_SOURCE=/absolute/path/to/worker.cpp` when configuring the kit.

The subscriber uses best-effort delivery with a single pending message. The first matching message establishes discovery. Sample 1 is the next callback. Sequence numbers count callbacks admitted to the observation stream; DDS may discard earlier messages. `ros-stamps.csv` preserves the original ROS header timestamp alongside the local monotonic callback time used by the broker. The reported timing starts at callback entry. Sensor acquisition, DDS latency and delivery to the robot's control consumers need their own measurements.

To exercise interruption while a comparison is active, run the integration test in the sourced shell. It starts its own publisher on a unique topic, checks the normal capture, terminates a second active observer and checks that a separate subscription receives three newly timestamped messages afterwards.

```sh
python3 tests/ros2_odometry.py motion-kit-ros
```

## Build a target kit

After sourcing the QNX SDP environment, run the following from the repository root. Use `qnx8-aarch64.cmake` for an AArch64 target. The [setup guide](qnx-setup.md) lists target runtime requirements.

```sh
cmake -S examples/ego_motion -B build-motion-qnx -DBUILD_TESTING=OFF \
  -DCMAKE_TOOLCHAIN_FILE="$PWD/cmake/qnx8-x86_64.cmake"
cmake --build build-motion-qnx --parallel 2
cmake --install build-motion-qnx --prefix "$PWD/motion-kit-qnx"
```

Copy or archive the complete install directory, then unpack it anywhere on a target with the matching QNX OS, architecture and runtime. Run the reference trial from the unpacked directory. The argument is a new capture directory under an existing parent.

```sh
cd '/data/relocated motion kit'
sh bin/compare.sh /data/reference-capture
```

The bundled `reference.csv` contains 20 synthetic observations with constant 2 m/s forward speed and 0.125 rad/s angular rate at 100 ms intervals. It uses the shipped 100 ms period and 65 ms deadline. To try a prepared recording, pass it first, for example `sh bin/compare.sh car.csv /data/car-capture`.

| Install directory | Contents and use |
| --- | --- |
| `bin/` | Target-native broker, two workers, independent receipt collector, candidate manifest and runner |
| `share/shadowdeploy/` | Target runner internals, observe profile, bundle OS and architecture, and reference CSV |
| `host/` | Python 3.9+ converters, report and receipt verification tools. Copy this directory to the analysis host. |

The runner checks the bundle platform and the manifest for the executing target. It checks the receiver can start and runs bounded incumbent and candidate handshakes without sending samples. Use the SDK-matched target libraries, including the QNX loader `ldqnx-64.so.2` and the linked C/C++ runtimes. Where available, target `ldd` helps identify an unresolved dependency. The target needs `sh` and the `mkdir`, `mkfifo`, `cat`, `rm`, `rmdir` and `sleep` utilities on `PATH`. Put the capture on a writable filesystem that supports named pipes, such as a mounted QNX6 `/data` volume. Observation uses FIFOs and native worker IPC, so the trial has no control socket to configure.

For a minimal QNX installation, set up missing utility names with the [target utility overlay](qualification.md#minimal-qnx-images). See the [relocated kit evidence](evidence/relocatable-motion-kit.md) for the completed reference captures and refused preflight cases.

A target exit status of 0 means capture completed. Copy the entire capture directory to a separate host and run:

```sh
python3 host/comparison_report.py reference-capture --json > reference-comparison.json
```

Open the report and the captured `telemetry.jsonl` in the Workbench. Use a new directory for each trial. Keep the kit and trace inputs fixed during a run. When recording results, include the kit revision and target architecture, SDK and BSP/image revision, runtime version, input hash, command, exit status and independent receipt check. Keep host, QEMU and physical Pi evidence separate. [Recorded Linux-host trials](evidence/field-comparison.md)

## Diagnose an input timeout on the target

Enable paired input timing explicitly. The strict profile keeps the original 100 ms period, 100 ms inter-record input wait, 48.75 ms worker IPC freshness cutoff and 65 ms decision deadline.

```sh
SHADOW_COMPARISON_TIMING=1 sh bin/compare.sh robot.csv /data/strict-robot
```

The producer records the source time, scheduled target time, wake, write begin and end, and write result for up to 4096 sequences. The broker separately records entry to the input wait, its absolute expiry, full-frame read completion and return. The run formats both journals after the measurement loop and the runner preserves them on timeout. A producer stopped before its scheduled wake records that state. An unavailable row or timestamp leaves the elapsed phase unknown. Copy the capture to a host and summarize the failed sequence with:

```sh
python3 host/replay_timing.py strict-robot
python3 host/replay_timing.py strict-robot --sequence 13
```

The optional `profile-arrival-125.conf` explicitly gives the broker 125 ms to wait for an inter-record arrival. The 100 ms period, 48.75 ms freshness budget, 65 ms decision deadline and original source intervals still apply. Keep it as a separate capture so its result can be compared with the strict trial.

```sh
SHADOW_COMPARISON_TIMING=1 SHADOW_TRIAL_CHECK_WORKERS=1 \
  sh share/shadowdeploy/run_comparison.sh bin/shadow-application bin/shadow-receive-authority \
    share/shadowdeploy/ego_motion/profile-arrival-125.conf bin/motion-incumbent bin/motion.manifest \
    robot.csv /data/arrival125-robot
```

For the deliberate sign regression, copy the whole `examples/ego_motion` project outside the checkout and point CMake to its included `reversed_axis.cpp` using `-DMOTION_CANDIDATE_SOURCE=/absolute/path/to/copied/reversed_axis.cpp`. Use the same SDK toolchain, contract, profile and pinned car CSV. Keep the standard kit and its captures separately.

## Import a team's decoded CAN capture or ROS 2 bag

The host adapters feed the same motion kit. Both retain the speed observation timestamp and attach the most recent available angular rate from at or before that tick. The payload carries its age. After 30 ms without a fresh rate, the rate presence bit clears. Gaps between retained speed observations remain visible on replay.

For CAN, export a long-format CSV from the team's DBC decoder. Each row needs an integer timestamp, signal name and decoded numeric value. Supply the source time unit, actual signal names, decoded units and the sign mapping for positive rotation about the chosen up axis. The example command converts clockwise-positive angular rate to the chosen up-axis convention. A vehicle-speed magnitude signal requires a separate direction source if reverse motion matters.

```sh
python3 motion-kit/host/stack_trace.py can decoded.csv --time-field timestamp_us --time-unit us \
  --speed-signal VehicleForwardSpeed --speed-unit km/h \
  --rate-signal YawRateClockwise --rate-unit deg/s --rate-sign -1 > car.csv
```

For ROS 2, install the optional reader into a host Python 3.10+ environment and pass the recorded bag directory. Odometry uses the forward component of twist in its child frame. The IMU rate must be expressed in an axis aligned with the chosen up direction. Declare a calibrated signed axis for an axis-aligned mount. For an arbitrary 3D mounting rotation, transform the input into the body frame upstream. Header stamps on both topics must share a clock and advance within each stream. The reader uses header time for the join even if recorder arrival order differs. A gyro with unavailable angular-velocity covariance is marked absent. [Reader documentation](https://ternaris.gitlab.io/rosbags/topics/highlevel.html)

```sh
python3 -m pip install 'rosbags==0.11.0'
python3 motion-kit/host/stack_trace.py ros2 recording --odom-topic /odom --imu-topic /imu/body \
  --body-frame base_link --count 60 > robot.csv
python3 motion-kit/host/compare.py robot.csv robot-capture
```

`tests/motion_input_adapters.py` exercises CAN unit conversion, equal-time updates, stale sensors and timestamp errors. With the optional reader installed it writes and reads a ROS 2 SQLite/CDR bag with deliberately reordered recorder timestamps, a frame mismatch and missing IMU measurements.

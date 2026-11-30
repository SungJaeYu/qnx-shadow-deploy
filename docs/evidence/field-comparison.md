# Recorded motion comparisons on a Linux host

The same application-owned broker profile ran the two stateful filters on measured car and robot data. The broker used POSIX pipes, a 100 ms nominal period, a 65 ms decision deadline, a five-sample replay and five qualifying live samples. A separate native process read and timestamped the incumbent outputs. The report verifier matched sequence, payload, artifact and deadline to the broker capture.

| Input and candidate | Candidate observations | Candidate outcome | On-time incumbent receipts | Skipped nominal slots |
| --- | ---: | --- | ---: | ---: |
| KITTI-360, 200 ms filter | 54/60 | Eligible at 12 | 60/60 | 2 |
| NCLT wheels and IMU, 200 ms filter | 54/60 | Eligible at 12 | 60/60 | 11 |
| Same KITTI-360 input, deliberate reversed-axis worker | 14/60 | Eligible at 12, rejected at 20 | 60/60 | 2 |

The rejected candidate returned −0.3404 rad/s when the input was +0.3404 rad/s. Its absolute residual was 0.6808 rad/s against the application's 0.35 rad/s limit. The incumbent returned +0.3456 rad/s on that sample. Each run reported zero missed or late receiver records. The source intervals vary, so a skipped nominal grid slot can coexist with a receipt for every recorded observation. These numbers describe agreement and host delivery within the chosen segments. Independent trajectory accuracy and QNX timing require their own measurements.

Download a report and load it under **Run evidence** in the Workbench. [Car](field-comparison/drive.json) · [Robot](field-comparison/robot.json) · [Reversed axis](field-comparison/axis.json)

## Workbench reports with recorded rules

Download a JSON report and open it in **Run evidence**. These Linux replays used the input hashes below and the same motion profile. The broker recorded the active field dictionary at startup.

| Recording | Verdict | Independent incumbent receipts |
| --- | --- | --- |
| [KITTI-360 reversed axis](field-comparison/recorded-axis.json) | Rejected at sequence 20. The rate difference was 0.6808 rad/s and the recorded limit was 0.35 rad/s. | 60/60 on time |
| [NCLT first attempt](field-comparison/robot-timeout.json) | Incomplete. The broker timed out waiting for input 27. | 26/60 planned, all 26 acquired inputs received on time |
| [NCLT repeat](field-comparison/recorded-robot.json) | Eligible at sequence 12 on the same input and settings. | 60/60 on time |

The source interval between NCLT observations 26 and 27 was 199.573 ms. The two captures establish different outcomes on this host. The cause of the timing difference remains open in [#57](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/57).

## Data provenance

- **Car.** KITTI-360 OXTS, drive `2013_05_28_drive_0000_sync`, source frames 1000–1059. Source timestamps expressed on the importer's archive clock run from `1369730867219522844` to `1369730873379390571` ns. The importer takes `vf` and `wu` by name from the archive's field dictionary. [KITTI-360 download](https://www.cvlibs.net/datasets/kitti-360/download.php) · [OXTS archive used](https://s3.eu-central-1.amazonaws.com/avg-projects/KITTI-360/89a6bae3c8a6f789e12de4807fc1e8fdcf182cf4/data_poses_oxts.zip)
- **Robot.** University of Michigan NCLT, Segway session `2012-01-08`, starting at zero-based wheel row 15000. Sixty retained observations span `1326031435083186000` through `1326031442107070000` ns. All 60 had a preceding or simultaneous IMU rate within the 30 ms limit. The oldest selected gyro was 28.274 ms old. [NCLT collection](https://robots.engin.umich.edu/nclt/) · [Sensor archive used](https://s3.us-east-2.amazonaws.com/nclt.perl.engin.umich.edu/sensor_data/2012-01-08_sen.tar.gz)

| Artifact | SHA-256 |
| --- | --- |
| KITTI-360 OXTS source zip | `f54689c336056d5236db71349f0d8c01b72e8627052d337de4f678d08f5a1c34` |
| Encoded car CSV | `25d2bd077aee30e73551b35125e1be955045312bb28e3e227f011f449ee7b48e` |
| NCLT sensor source tar.gz | `13a0d43bd41402a38bbedf7d59e4ebf37bb304f535fdae3e69828dac0f12414c` |
| Encoded robot CSV | `a7d6cbfeb9da235de26a8164fce5778a713da405718db3fcc2bd8c720cf9df0a` |

## Reproduce the rejection

Generate `car.csv` using the [trial guide](../field-comparison.md). The regression worker deliberately reverses the angular axis beginning at sequence 20. It builds as a replacement application candidate.

```sh
cmake -S examples/ego_motion -B build-axis -DBUILD_TESTING=OFF \
  -DMOTION_CANDIDATE_SOURCE="$PWD/tests/motion_reversed_axis.cpp"
cmake --build build-axis --parallel 2
cmake --install build-axis --prefix "$PWD/axis-kit"
python3 axis-kit/host/compare.py car.csv axis-capture
```

The final command returns 1 for a verified candidate rejection. Source frame 1019 is replay sequence 20. The initial replay and scheduling can affect the first eligibility sequence on a different machine.

The hosted macOS 15 runner stopped a separate functional fixture on stale input. With the original recorded timestamps, the producer measured a 151.368 ms late wake on one scalar input, above the configured 45 ms IPC freshness cutoff. The motion profile also saw a stale acquisition. The macOS functional fixtures use a 500 ms source interval and 475 ms deadline to exercise worker semantics on that runner. A separate regression uses the original 100/65 ms motion timing, feeds an explicitly stale acquisition and requires zero authoritative outputs. The shipped profile and the two measured Linux input streams retain their original timing. [Hosted failure log](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46319333496/job/141523545881)

## Failure explanations from recorded comparisons

The offline CLI at revision `25bbfe8` processed native QNX x86-64 guest
captures and a separate host scalar capture. The 480-pixel-wide Chrome
Workbench displayed the same guest verdicts, failure sequences, reasons,
and detail lines. The following outcomes distinguish an incorrect estimate,
a late candidate exchange, incomplete qualification, input loss, and late
delivery. Times use the monotonic clock of the capture target.

| Capture | Verdict | First affected sample | Explanation |
| --- | --- | --- | --- |
| Guest reference | Eligible | — | The independent receiver recorded 20 of 20 incumbent outputs. |
| Guest reversed yaw axis | Rejected | 20 | The yaw-rate residual reached 0.680804 rad/s against the 0.35 rad/s limit. The incumbent supplied all 60 receipts. |
| Guest delayed candidate fixture | Rejected | 20 | Candidate exchange took 56.010 ms against the 48.750 ms IPC cutoff. The incumbent receipt arrived in 8.371 ms against the 65 ms decision deadline. |
| Guest delayed receiver fixture | Incomplete | 20 | The receiver observed the selected output 163.738 ms after acquisition against the 65 ms deadline. All 60 receipts were present. |
| Guest short recording | Insufficient evidence | Unavailable | All eight inputs had receipts. The recording ended before the qualification window completed. |
| Guest robot recording | Incomplete | 27 | The input wait timed out. The receiver recorded all 26 acquired inputs in the 60-sample recording. |
| Host scalar regression | Rejected | 14 | Candidate temperature was 25.5 °C and the measurement was 26 °C. This was the third consecutive residual over 0.05 °C. The incumbent supplied 18 of 18 receipts. |

Run `python3 tools/comparison_report.py CAPTURE --json` on a host with
the capture’s telemetry and authority receipts. Open the resulting file
with **Open a recording** in the Workbench. The candidate-delay and
receiver-delay fixtures deliberately inject different faults. Neither
measurement estimates the fault frequency of the production workers.

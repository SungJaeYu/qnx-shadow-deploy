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

## QNX guest strict-clock attempts

The unchanged KITTI-360 and NCLT CSVs were replayed with the QNX x86-64 kit built from `48c9505` in a QEMU guest at 100 ms nominal period, 65 ms decision deadline and 48.75 ms IPC freshness cutoff. The source input locks and import windows above apply. These are guest observations.

| Run | Broker result | On-time incumbent receipts |
| --- | --- | ---: |
| Car first attempt | Eligible | 60/60 |
| Car second attempt | Eligible | 60/60 |
| Robot first attempt | Input timeout at sequence 14 after a 195.211 ms source interval | 13/13 acquired, 60 planned |
| Robot second attempt | Input timeout at sequence 23 after a 198.235 ms source interval | 22/22 acquired, 60 planned |

The older broker used a 100 ms inter-record wait after entering receive near the next nominal release. The original producer logs did not provide a paired wake, write and broker wait timeline. The gaps are observed near both failure boundaries. The available evidence leaves the cause of each timeout unresolved.

The pinned car segment includes signed speeds from −1.161 to 2.951 m/s with one sample below 0.05 m/s in magnitude. Its upward angular rate spans −0.013 to 0.606 rad/s. The robot segment has no sample below 0.05 m/s in magnitude. Its speeds span 1.230–1.697 m/s and angular rates span −0.193 to 0.206 rad/s.

### Offline independent NCLT speed reference

The evaluation uses GPS `2012-01-08/gps.csv` from the same checksum-pinned sensor archive. GPS data were excluded from wheel and gyro inputs. The analysis matches the nearest valid GPS speed over ground within 50 ms of the wheel observation clock. Paired error metrics use only samples with valid estimates from both workers and an available reference. GPS ground speed compares against absolute forward speed and can differ due to lateral motion or terrain. Angular rate has no independent reference in this comparison. [NCLT data documentation, Table 7](https://robots.engin.umich.edu/nclt/nclt.pdf)

| Guest robot attempt | GPS matches on incumbent observations | Paired incumbent MAE / RMSE (m/s) | Paired candidate MAE / RMSE (m/s) | Candidate–incumbent angular-rate MAE (rad/s) |
| --- | ---: | ---: | ---: | ---: |
| First (timeout at 14) | 10/13, 5 paired | 0.1655 / 0.1764 | 0.1356 / 0.1419 | 0.0124 (7 pairs) |
| Second (timeout at 23) | 15/22, 10 paired | 0.2083 / 0.2183 | 0.1925 / 0.2038 | 0.0246 (16 pairs) |

The maximum matched GPS offset was 44.729 ms in both guest captures. These partial segments describe agreement with the independent proxy on the matched observations. Completion and full-window proxy error remain unevaluated in these initial attempts.

## Paired replay and receiver evidence

Runtime revision `092f80f` was replayed on a macOS Arm64 host and a QNX x86-64 guest with the pinned 60-record inputs above. The QNX guest reported `8.0.0` and build timestamp `2026/10/30-09:10:05EDT` on the x86pc BSP. The exported guest capture archive passed a target-side POSIX checksum comparison and has SHA-256 `ed79d45be6b7c161cfc420503c902236c4067bc643c6a0305de09efa4d2b73a0`. The producer and broker share the target monotonic clock. The source timestamps remain on the recording clock.

| Environment and trial | Capture / report exit | Verdict or first failure | Independent on-time receipts |
| --- | --- | --- | ---: |
| macOS strict car | 0 / 0 | Eligible at sequence 12 | 60/60 |
| macOS strict robot | 0 / 0 | Eligible at sequence 12 | 60/60 |
| macOS 125 ms arrival-only robot | 0 / 0 | Eligible at sequence 12 | 60/60 |
| macOS copied-project reversed-input car | 0 / 1 | Angular residual at sequence 20 | 60/60 |
| QNX/QEMU strict car | 0 / 0 | Eligible at sequence 12 | 60/60 |
| QNX/QEMU strict robot | 5 / 2 | Input timeout at sequence 27 | 26/26 acquired, 60 planned |
| QNX/QEMU 125 ms arrival-only robot | 0 / 0 | Eligible at sequence 12 | 60/60 |
| QNX/QEMU post-filter reversed-axis car | 0 / 1 | Angular residual at sequence 20 | 60/60 |

The copied-project regression uses `reversed_axis.cpp` to reverse the input angular rate. At sequence 20 it returned −0.340402 rad/s for a +0.340402 rad/s input. The guest regression fixture instead applies the sign reversal to the 200 ms candidate filter output just before encoding and retaining its state. It returned −0.399874 rad/s on that sequence. The absolute residuals were 0.680804 and 0.740276 rad/s respectively against the same 0.35 rad/s recorded limit. The incumbent retained output authority and the independent receiver verified its bytes in both runs.

At QNX/QEMU robot sequence 27, the source interval is 199.573 ms. The strict producer's scheduled release was 1.111 ms before the absolute broker wait expiry. It woke 0.738 ms after expiry, began the write 0.744 ms after expiry and finished the write 1.564 ms after expiry. The full frame read completed 1.854 ms after expiry and the broker returned timeout 1.937 ms after expiry. The retained journals establish that the producer sent the frame and it reached the broker after the arrival deadline. The earlier uninstrumented failures have no equivalent timeline. The paired run identifies the exhausted arrival budget at this boundary. The cause of the late wake remains undetermined.

In the separate 125 ms arrival-only guest run, the write ended 21.955 ms before the wait expiry and the broker accepted sequence 27. This run preserved the source intervals, 100 ms nominal period, 48.75 ms input freshness cutoff and 65 ms decision deadline. Its observed maximum decision and acquisition-to-receiver latencies were 9.550 ms and 10.216 ms. The strict robot run's corresponding maxima before the timeout were 12.727 ms and 13.329 ms. These measured maxima are specific to the guest captures.

| Paired robot GPS evaluation | Incumbent matches | Common GPS samples | Incumbent MAE / RMSE (m/s) | Candidate MAE / RMSE (m/s) |
| --- | ---: | ---: | ---: | ---: |
| QNX/QEMU strict (timeout at 27) | 19/26 | 14 | 0.2362 / 0.2468 | 0.2222 / 0.2342 |
| QNX/QEMU arrival-only 125 ms | 43/60 | 38 | 0.2375 / 0.2514 | 0.2338 / 0.2485 |
| macOS strict | 43/60 | 38 | 0.2375 / 0.2514 | 0.2338 / 0.2485 |

The complete-run maximum GPS match offset was 48.253 ms. Incumbent–candidate agreement over the 54 valid pairs in the complete runs had 0.0133 m/s speed MAE and 0.0459 rad/s upward angular-rate MAE. The GPS member's SHA-256 is `4495c3aa2f597ff51335194d207d5e25ff5bf74af62ce1c17807a74a8d766553`. The available reference supports speed-magnitude evaluation on these windows. Broader improvement and independent angular-rate accuracy remain open. The evidence here covers controlled recordings on host and QNX/QEMU. Physical Pi and live integrations require their own results.

## GCP-hosted QNX/QEMU strict replay

The QNX guest executables built from `1282997` replayed the pinned inputs above with a 100 ms nominal period, 100 ms inter-record arrival wait, 65 ms decision deadline and 48.75 ms IPC freshness cutoff. An axis regression capture counts as complete when it reports the expected rejection at sequence 20 and delivers all 60 incumbent outputs. Across the two groups and one additional guarded diagnostic smoke run, the independent receiver verified all 852 acquired incumbent outputs on time in 19 captures.

| Diagnostic mode and runner | Clean KITTI-360 | Clean NCLT | Reversed-axis KITTI-360 |
| --- | --- | --- | --- |
| Enabled, original runner | 3/3 eligible | 2/3 eligible, one input timeout at 27 | 3/3 rejected at 20 |
| Disabled, guarded runner on a separate boot | 2/3 eligible, one stale input at 6 | 0/3 eligible, two stale inputs at 6 and one input timeout at 27 | 2/3 rejected at 20, one stale input at 6 |

Nine additional disabled attempts with the original runner stopped before capture. The target shell rejected the unset quoted optional arguments with `set -u`. Guarding the optional arguments let the same executables start. The physical Pi's QNX 8.0.0 shell also reproduced the nounset error and accepted the guarded expression in isolation. These shell probes measure process setup.

The instrumented timeout at sequence 27 followed a 199.573 ms source interval. Relative to the broker's wait expiry, the scheduled acquisition was −0.953 ms, producer wake −0.255 ms, write entry −0.243 ms, write return +0.151 ms, full-frame completion +0.310 ms and broker receive return +0.404 ms. The independent receiver verified all 26 acquired incumbent outputs on time of 60 planned observations. The joined trace establishes that the producer attempted the packet and the complete frame arrived after the strict wait in this run.

The enabled producer uses an interruptible `nanosleep` loop and retains wake and write timestamps. The disabled producer uses `std::this_thread::sleep_for`. This changes how the producer waits even though the requested source schedule and broker budgets are the same. The uninstrumented attempts also ran on a separate boot and have no paired journal. The groups support the recorded outcomes and the causal boundary in the joined trace. Earlier Linux, macOS-hosted QEMU and uninstrumented guest captures remain separate observations.

## Physical QNX Raspberry Pi 4B

The Pi ran QNX 8.0.0 AArch64LE. The relocated `1282997` kit used the guarded runner and the strict 100 ms period, 100 ms arrival wait and 65 ms deadline. The kit identity, `rmdir` preflight and QNX shell probe are recorded in the [relocated kit evidence](relocatable-motion-kit.md). All three runs used the pinned recording windows and independent incumbent receiver. Producer diagnostics were disabled.

| Trial | Acquired / planned | Verdict and first failure | On-time incumbent receipts | Skipped nominal slots | Max decision / acquisition-to-receiver |
| --- | ---: | --- | ---: | ---: | ---: |
| KITTI-360 stock | 60/60 | Eligible at 12 | 60/60 | 2 | 1.111 / 1.156 ms |
| Same car trace, reversed input axis | 60/60 | Rejected at 20 | 60/60 | 2 | 1.091 / 1.135 ms |
| NCLT stock | 26/60 | Incomplete, input timeout at 27 | 26/26 acquired | 6 | 1.065 / 1.122 ms |

At car sequence 20, the candidate returned −0.340402 rad/s for a +0.340402 rad/s upward angular-rate input. The residual was 0.680804 rad/s against the 0.35 rad/s recorded limit. All car receipts remained incumbent-owned. NCLT reported candidate eligibility at sequence 12, then stopped at sequence 27 after a 199.573 ms source interval. All 26 acquired incumbent outputs were timely, and 34 planned inputs remained unprocessed. The cause of this timeout remains open for the physical target.

| Physical capture archive | SHA-256 |
| --- | --- |
| `p57-car-stock.tar.gz` | `ece5fdaf931d3815742af6e19472b324c3dc054d32a4c2c9795b46260da9850b` |
| `p57-car-axis.tar.gz` | `343203c39f7f5373534c21ab704272415184ceaedd15fb8db6462aed597ad41a` |
| `p57-robot-stock.tar.gz` | `bcc802a998cede53d651b0279ce77ad35affecd3925797b9472a8e18634e558c` |

## Reproduce the rejection

Generate `car.csv` using the [trial guide](../field-comparison.md). The regression worker deliberately reverses the angular axis beginning at sequence 20. It builds as a replacement application candidate.

```sh
cp -R examples/ego_motion /tmp/ego-motion-axis
cmake -S /tmp/ego-motion-axis -B build-axis -DBUILD_TESTING=OFF \
  -DSHADOWDEPLOY_SOURCE="$PWD" \
  -DMOTION_CANDIDATE_SOURCE=/tmp/ego-motion-axis/reversed_axis.cpp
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

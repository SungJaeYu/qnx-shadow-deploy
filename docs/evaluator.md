# Evaluator evidence and release handoff

ShadowDeploy governs the application output selected for each sample. An OTA
delivery system distributes installation artifacts. QNX High Availability
Manager (HAM) supervises services and can trigger recovery actions such as a
restart. ShadowDeploy gives the baseline and candidate the same stream,
checks candidate outputs for semantic and timing validity, and switches
authority at a sequence boundary. During probation, it can fall back to the
current valid baseline sample. After commit retires the baseline, loss of
valid authority stops output. Delivery, supervision and output selection are
complementary responsibilities. [QNX High Availability Framework](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.ham/topic/hamover.html)

## Physical QNX qualification example

Use the result below as a reference when planning qualification of your own
QNX target and workload. The recorded campaign used a Raspberry Pi 4B (2 GB),
a QNX SDP 8.0.6 / BSP 837 Debug image, and ShadowDeploy revision
[6474d5a](https://github.com/SungJaeYu/qnx-shadow-deploy/commit/6474d5ac37184be57f47397c9bf540f253142050).
Input was a deterministic trace without a physical range sensor.

Five runs of 10,000 samples each covered idle, two round-robin priority-5 CPU
loops, a 384 MiB memory holder, a five-second post-commit telemetry-reader
pause, and the combined CPU, memory, and reader-pause condition. All 25 runs
used a 20 ms period, a 10 ms decision deadline, and a 7.5 ms IPC cutoff. The
independent authority receiver recorded 250,000/250,000 on-time deliveries.
The campaign recorded zero decision misses and skipped slots, 500
cancellations and retirements, and 25 successful commits. Separate runs
covered rollback, reattachment, and replay rejection.

The deliberate reader pauses caused 1,720 telemetry rows to be dropped.
Independent monotonic receipt timestamps and nominal slot bounds established
on-time delivery for those sequences. The observed results apply to this
image, revision, deterministic input, and these workloads. Worst-case timing,
physical sensor integration, and recovery from a disconnected cable require
separate qualification. [Public qualification result](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/5#issuecomment-7251293048) ·
[Pi 4B reproduction procedure](qnx-pi4-qualification.md)

## Recorded physical Pi 4B rollback

[Play the English MP4](pi4-rollback-demo.mp4). The workbench replays a physical
Raspberry Pi 4B run over QNX native IPC with synthetic input at a 200 ms
period and a 10 ms decision deadline. The candidate takes output authority
at sequence 21, and the baseline supplies the current result at sequence 41
after the candidate disconnects. The board's independent authority receiver
recorded 100/100 on-time receipts. [Run identity, replay files and receipt
verification](evidence/pi4-rollback-demo/README.md)

## Recorded same-broker lifecycle

[Play the 40-second English MP4](qnx-lifecycle-demo.mp4). The illustrated
summary follows one recorded QNX x86-64 guest run under QEMU TCG. It shows
replay, fresh qualification, promotion at sequence 25, rollback at 27, and
the second candidate's promotion at 32 and commit at 55. The strict timing
verifier failed on one skipped nominal slot despite selecting all 90
requested outputs.
[November 26 lifecycle observations](evidence/live-lifecycle-2026-11-26.md#qnx-x86-64-guest-observation)

Regenerate the MP4 from the repository root with Python 3.9+, ImageMagick
(a `magick` executable with SVG support), a sans-serif font such as DejaVu
Sans, and FFmpeg with libx264. The renderer reads the Markdown summary.
Font and encoder choices may change the file bytes.

```sh
python3 tools/render_lifecycle_demo.py docs/qnx-lifecycle-demo.mp4
```

## Archived native demo

[Play the 44-second H.264 MP4](native-qnx-demo.mp4). English captions present
individual decisions from original recordings in an edited sequence. The
source is the QNX x86-64 guest running in QEMU TCG on an ARM64 macOS host on
2026-11-23, with archived runtime revision
`af72fba664ec813e071572ac80495bf0e70c6edb`. See the
[export checksums and original capture record](evidence/qnx-validation-2026-11-23/README.md)
and [environment, configuration and reported outcomes](verification.md#native-qnx-execution-2026-11-23).

| Archive trace | Shown sequence and event | SHA-256 |
| --- | --- | --- |
| [default-reject-delay](evidence/qnx-validation-2026-11-23/shadow-validation/default-reject-delay.jsonl) | 23, output stopped after exceeding the 10 ms decision budget | `043b6eff3d53d61ea3409757bf6f285b237b4cf8f73b444e7599960fddb7bb6a` |
| [functional-reject-units](evidence/qnx-validation-2026-11-23/shadow-validation/functional-reject-units.jsonl) | 2, candidate rejected for invalid position | `8a25b1f34f75370943aac7fce9e336625cd7b8030fe45653b6cdf8184ddad444` |
| [functional-reject-delay](evidence/qnx-validation-2026-11-23/shadow-validation/functional-reject-delay.jsonl) | 2, candidate rejected after bounded IPC wait | `f0201004b6fa56befb62b2665f8c25c59fd43d1e4cc14a4515dbae91ecb9c20d` |
| [functional-rollback](evidence/qnx-validation-2026-11-23/shadow-validation/functional-rollback.jsonl) | 4 and 8, candidate promoted and then disconnected during probation | `bca3bec4066665fb58c781f7c8dfb0e98820a60018c183c99ffa5e7f6322c933` |
| [functional-live](evidence/qnx-validation-2026-11-23/shadow-validation/functional-live.jsonl) | 81, candidate committed after promotion at 42 | `2cc8318e0b8b9702c1dd7d6e5bc945bc9dab44cc50fc2f234a4db042d81c92fe` |

The three functional scenario traces use a 100 ms period, 75 ms decision
budget and 56.25 ms IPC cutoff. The separate live attachment trace uses
200/150 ms. The default trace uses 20/10 ms with a 7.5 ms IPC cutoff. It
rejected a slow candidate at sequence 2, then stopped at sequence 23 with a
30.306 ms decision. Its summary records 22 selected outputs and one missing.
Observed guest latencies describe these runs.

Regenerate locally with Python, Pillow and an OpenCV/NumPy installation whose
video backend supports H.264 encoding. Supply a TrueType font such as Arial
and an output path. Font and encoder choices may change the file bytes.

```sh
python3 tools/render_native_demo.py --font /path/to/font.ttf docs/native-qnx-demo.mp4
```

## QNX validation and release gates

| Issue | Evidence available | Acceptance still required |
| --- | --- | --- |
| [#1](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/1) Timing diagnosis | The baseline alone missed the default 10 ms budget both before IPC entry and after a completed exchange. Later guest traces identified READY waits and bounded host vCPU off-core time in specific trials. [Guest timing record](qnx-guest-timing-2026-11-27.md) | Characterize timing on each intended target. |
| [#3](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/3) Native IPC and cancellation | Direct procfs observation passed 12/12 cases at each of the 7.5 ms and 112.5 ms cutoffs. The native fixtures also verified the order of cancellation near expiry and during replay handoff, retry, and cleanup. [Native boundary cases](qnx-cancel-boundaries.md) | The stock delayed worker also passed the same-request replay check and cleanup on QNX x86-64. Physical timing is tracked separately. |
| [#4](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/4) Active-path isolation | The dedicated pipe delivered 300/300 authority records with 104 dropped telemetry records in a QNX guest. Closing the authority reader stopped output with exit 4. The physical campaign independently verified delivery under its declared load and telemetry-reader pauses. [Dedicated output contract](architecture.md#dedicated-authoritative-output) | Determine CPU and memory admission limits for the intended application and target. |
| [#5](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/5) Repeatability | The [physical campaign](#physical-qnx-qualification-example) completed the five-condition workload matrix. All six earlier direct-file QEMU trials missed strict cadence despite 90/90 selected outputs. A separate default-budget cancellation run recorded 640/640 selected outputs, zero decision misses, and 68 skipped slots. [Cancellation campaign](evidence/qnx-qualification-follow-up.md#same-broker-cancellation-and-retry) · [Guest trial results](evidence/qnx-preboard-campaign-2026-11-26.md#follow-up-on-the-loaded-crash-driver) | Requalify for other images, revisions, and workloads. |
| [#10](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/10) Supported build host | On a GCP x86-64 Ubuntu 24.04.5 Server image with the full Desktop package, QSC 2.0.4 installed a fresh Conservative baseline. All 260 package versions matched, and the build produced 21 ELF executables. The file verifier exited 4 on a header shared by two packages. Its contents matched both manifests. [Build and QEMU validation](evidence/qnx-gcp-host-2026-11-30.md) · [Earlier Mac audit](evidence/qnx-release-audit-2026-11-23/README.md) | Closed for this host configuration. |

For [#6](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/6),
the [single-broker lifecycle driver](../tools/lifecycle_checks.sh) supplies a
repeatable rollback and retry sequence shown in the
[recorded guest recap](#recorded-same-broker-lifecycle). A physical-target
recording can show target identity and the deployment lifecycle, with the
same exported trace available for workbench replay. For
[#8](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/8), attach each
run to its platform, source revision, image/binary hashes and verdict.
For [#13](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/13), the local
walkthrough and reproduction command are available above. Final publication
and submission depend on the intended release scope and its evidence.

## Isolation design and workload recipe

Treat the selected output as its own channel with a bounded delivery contract.
Place telemetry on a finite, preallocated queue drained by a separate writer.
A full queue drops the incoming telemetry record, increments a monotonic
counter and preserves the sample sequence. Include a run ID and the latest
drop counter in later records so a reader can detect and quantify gaps. A
writer stall, disconnect or filesystem error must remain confined to that
writer. Track selected-output misses independently from telemetry drops.
Reject an invalid or late selected result as the existing authority rules
require.

Give the baseline path its own time reservation. Calculate the shadow cutoff
from the absolute decision deadline minus a measured reserve for policy and
publication. During qualification, skip shadow work whenever that reserve
cannot be protected. During probation, select a timely, valid standby result
under the existing rollback policy if the candidate fails or misses its
cutoff. Tag asynchronous results with generation and sequence so late
completions can be discarded. Admit one candidate only after checking its
manifest and target-specific CPU, memory and IPC resource allowance, and
rate-limit background staging and replay. Test admission rejection and
resource return before admitting another generation. Priorities, affinity,
resource limits and reserve values require target measurements.

Declare five trials of at least 10,000 samples and 20 cancel/retry cycles per
condition at 20/10 ms. Run baseline idle, fixed CPU workers, fixed
memory-pressure workers, a rate-limited telemetry consumer, and combined
load. Include a disconnected consumer in the telemetry isolation check.
For each platform fix the CPU worker count and affinity, memory limit and
touch rate, consumer byte rate and queue limits before collecting results.
Start load before acquisition and verify its actual duration and rates.
Retain the exact commands, achieved load, revision, artifact hashes, clock,
scheduling configuration and all failed or inconclusive attempts. Report
release lateness, acquisition-to-decision latency, IPC time, sequence gaps,
selected-output misses, and resource cleanup. Use a provisioned target
with a verified image, console access and the declared load sources.
[Pi 4B example procedure](qnx-pi4-qualification.md)

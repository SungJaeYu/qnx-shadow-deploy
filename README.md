# QNX ShadowDeploy

On a physical Raspberry Pi 4B, the candidate took output authority at sample 21 and disconnected during probation at sample 41. The standby worker supplied the output for that same sample. An independent receiver on the Pi verified 100/100 on-time outputs. This run used synthetic inputs at a 200 ms period and 10 ms decision deadline. [Watch the rollback](docs/pi4-rollback-demo.mp4) · [Replay and verify the recording](docs/evidence/pi4-rollback-demo/README.md)

ShadowDeploy gives two workers the same sensor inputs and checks their estimates and response times. Use observation mode to qualify a change with the incumbent publishing throughout. In a deployment, the broker can switch output authority at a sample boundary and fall back during probation.

- [Same-broker lifecycle · 40 seconds](docs/qnx-lifecycle-demo.mp4) follows replay and qualification through promotion, crash, rollback, retry, and commit in one recorded QNX guest run.
- [Failure-first demo · 44 seconds](docs/native-qnx-demo.mp4) shows deadline failure and other decisions from separate archived QNX guest runs.

[Video sources, reproduction, and release gates](docs/evaluator.md)

## Integrate your application

Build and install the [vehicle and mobile-robot trial kit](docs/field-comparison.md#run-on-the-host). Wrap your C or C++ estimator in the worker’s `update` callback and pass its source as `MOTION_CANDIDATE_SOURCE` to CMake. The starter maps timestamped forward speed and body yaw rate with units and validity bits. Set `deployment=observe` in the service profile. A separate receiver timestamps the incumbent’s output.

On the host, run the installed example with a new capture directory:

```sh
python3 motion-kit/host/compare.py motion-kit/share/shadowdeploy/ego_motion/reference.csv host-capture
```

On QNX, unpack the matching [target kit](docs/field-comparison.md) and run from its top-level directory. Use a writable filesystem that supports FIFOs:

```sh
sh bin/compare.sh /data/reference-capture
```

Copy the capture to the analysis host and create the Workbench report.

```sh
python3 motion-kit/host/comparison_report.py reference-capture --json > reference-comparison.json
```

Open `reference-comparison.json` in the Workbench to inspect the verdict. The QNX guest reference run qualified with 20/20 incumbent receipts. On the recorded car input, the reversed-axis candidate failed at sample 20 with a 0.680804 rad/s residual against a 0.35 rad/s limit. The incumbent kept authority, with 60/60 independent receipts. Edit the yaw-rate limit in `motion-fields.json` and rebuild to try a different rule. [Recorded field comparisons](docs/evidence/field-comparison.md)

For a single measured quantity, start with the [copyable scalar replay project](docs/application-contracts.md#compare-a-recording-with-two-application-builds). The [independent developer trial](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/49) has a 30-minute target after SDK and QEMU setup. Measured onboarding time is pending.

Use a settings file for scalar measurements such as temperature, or link a C or C++ adapter for structured messages such as a digital interlock. Both paths use the broker's replay, qualification, authority and rollback. [Application integration guide and runnable examples](docs/application-contracts.md)

## Run on QNX

Start with [QNX build and setup](docs/qnx-setup.md). Use the BSP and SDK target
components for your hardware, then measure your application under its own
timing and load requirements.

## Evaluator overview

- **Physical QNX example.** On Raspberry Pi 4B (2 GB), an independent receiver recorded 250,000/250,000 on-time authority receipts over 25 runs with a deterministic trace and no physical sensor. The configured period, decision deadline, and IPC cutoff were 20 ms, 10 ms, and 7.5 ms. There were zero decision misses and skipped slots under the declared workloads. [Qualification scope](docs/evaluator.md#physical-qnx-qualification-example) · [Public result](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/5#issuecomment-7251293048)

- [Application qualification recipes](docs/qualification.md) and [case results](docs/evidence/application-qualification-2026-11-29.md) for host, QEMU, and physical Pi runs.
- **Host.** The local workbench runs the compiled broker and separate worker processes over POSIX pipes. The recorded crash-and-retry run selected all 90 outputs and skipped one nominal slot. [Host lifecycle record](docs/evidence/live-lifecycle-2026-11-26.md#host-functional-observation)
- **QNX x86-64 in QEMU.** Native IPC validation passed the policy and staging checks, live deployment, and all 11 functional scenarios. The 11 scenarios used a 100 ms period and a 75 ms decision budget. At the default 20 ms period, 10 ms budget, and 7.5 ms IPC cutoff, five scenarios stopped early on deadline failures. [Original verification record](docs/verification.md#native-qnx-execution-2026-11-23)

![ShadowDeploy workbench during a host run](docs/workbench.jpg)

<details>
<summary>November 26 QNX guest results</summary>

- **Crash, rollback, and retry.** The same broker rolled back to its baseline after the promoted candidate crashed, then staged and committed a fresh candidate. The run used a 200 ms period and a 150 ms decision budget. The strict timing check failed on one skipped nominal slot. A separate protocol v2 check accepted all 4 canonical replies and rejected all 73 noncanonical replies in its test matrix. [Lifecycle and protocol evidence](docs/evidence/live-lifecycle-2026-11-26.md)
- **Cancellation and timing.** The broker accepted operator cancellation at a sample boundary and selected the baseline. With a 10 ms decision budget, two guest busy loops reproduced a first-input miss even with only the baseline running. In a separate gated IPC test at the unchanged 7.5 ms cutoff, direct thread-state observation passed 12/12 cases. The external `pidin` observer was inconclusive in all 12. [IPC fixture comparison](docs/qnx-ipc-fixture.md#observer-comparison-on-qnx-x86-64) · [Default-budget diagnosis](docs/evidence/qnx-preboard-campaign-2026-11-26.md#default-budget-guest-and-host-clock-comparison)

</details>

## Run the host demo

On Linux or macOS, use CMake 3.20+, C11 and C++17 compilers, and Python 3.9+.

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel 2
python3 tools/serve.py
```

Open <http://127.0.0.1:8765>. Select **Attach a candidate to a running baseline** and click **Run demonstration**. The broker attaches the candidate after 20 inputs. Watch **Deployment decisions** for replay completion, promotion, and commit. **Output owner** switches to the candidate during probation, and the baseline retires at commit. Inspect **Missing outputs** and save the trace with **Download JSONL**.

Choose per-service timing and a residual policy in the [service configuration](docs/service-config.md).

Use [the local deployment hook](docs/deployment-hook.md) to attach a candidate from an installer while the broker is running.

<details>
<summary>Operator-controlled staging and cancellation</summary>

```sh
./build/shadow-demo --worker ./build/shadow-worker --control-stdin \
  --samples 1000000 > deployment.jsonl
```

After 16 inputs, enter `stage ./build/candidate.manifest` on stdin. Enter `cancel` during replay, qualification, or probation. After cleanup, enter `stage` with the manifest again.

</details>

<details>
<summary>Dedicated authoritative output</summary>

This example sends authoritative positions to a dedicated FIFO and disables
stdout telemetry. Start and keep a consumer running for the duration of the
demo.

```sh
output_dir=$(mktemp -d)
mkfifo "$output_dir/authority"
cat "$output_dir/authority" > authority.jsonl &
reader_pid=$!
./build/shadow-demo --worker ./build/shadow-worker --output-fd 3 \
  --no-telemetry 3>"$output_dir/authority"
demo_status=$?
wait "$reader_pid"
```

An output delivery failure returns status 4 and stops subsequent output.
The file records pipe deliveries. See the [output contract](docs/architecture.md#dedicated-authoritative-output)
for record expiry, best-effort telemetry and consumer responsibilities.

</details>

[Architecture](docs/architecture.md) · [QNX setup](docs/qnx-setup.md) · [Sensor replay and telemetry](docs/preboard-pipeline.md) · [Demo script](docs/demo.md) · [Roadmap](docs/roadmap.md)

Development was assisted by OpenAI Codex. The project makes no certification claim and is independent of QNX. QNX is a trademark of its respective owner. SDK use is subject to QNX's terms. [MIT license](LICENSE)

# QNX ShadowDeploy

QNX ShadowDeploy helps embedded teams evaluate a software update on a running device before the application depends on it. Both versions process the same inputs while the existing version supplies the output. Engineers can inspect where their results differ, check whether the candidate responds in time, and decide whether to give it control of the output.

**[Watch the 2:33 QNX demo](https://youtu.be/FLvYFK48N_U)** · [Inspect a rejected update at 1:38](https://youtu.be/FLvYFK48N_U?t=98) · [See the standby deliver the same sample at 2:08](https://youtu.be/FLvYFK48N_U?t=128)

**[Compare three recorded QNX runs in your browser](https://sungjaeyu.github.io/qnx-shadow-deploy/)**, with no installation required. Start with the two pressure runs on a Raspberry Pi 4B. Both use the same inputs and filters. The original policy rejects the candidate at sample 7. With both rules set to `record_only`, ShadowDeploy logs the differences and marks the candidate eligible at sample 8. The baseline supplies all 12 outputs on time in each run. The separate rollback recording shows an actual handover: the candidate takes over at sample 21, disconnects at sample 41, and the baseline supplies that same sample. The independent receiver gets all 100 outputs on time.

## Run the host demo

Run this example on Linux or macOS with CMake 3.20+, C11 and C++17 compilers, and Python 3.9+. It uses local worker processes and bundled inputs. If you already have the repository, start at its root. Otherwise, clone it first:

```sh
git clone https://github.com/SungJaeYu/qnx-shadow-deploy.git
cd qnx-shadow-deploy
```

Build the two workers and start the Workbench:

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel 2
python3 tools/serve.py
```

Open <http://127.0.0.1:8765>. Select **Attach a candidate to a running baseline** and click **Run demonstration**. The broker attaches the candidate after 20 inputs. Watch **Deployment decisions** for replay completion, promotion, and commit. **Output owner** switches to the candidate during probation, and the baseline retires at commit. A successful run shows **candidate committed** under **Deployment decisions** and **0** under **Missing outputs**. Leave the server running to open reports from the examples below.

On QNX 8, the broker sends each sample to both worker processes with `MsgSend()`. Each worker receives it with `MsgReceive()` and returns its estimate with `MsgReply()`. Before sending, the broker sets a kernel timeout with `TimerTimeout()` to bound the wait for each exchange. In observation mode the existing estimator keeps supplying the output. In deployment mode the broker can switch to a qualified candidate at a sample boundary. [Broker implementation](src/process.cpp#L169-L172) · [Worker implementation](src/application_worker.cpp#L65-L91)

On a physical Raspberry Pi 4B, the candidate took over at sample 21 and disconnected at sample 41 during its trial period. The original estimator had already processed that sample. The Pi’s independent receiver recorded its standby result **0.196 ms after sample 41 was acquired**. All 100 outputs arrived before their deadlines in this synthetic-input run (200 ms period, 10 ms decision deadline). [Replay and verify the recording](docs/evidence/pi4-rollback-demo/README.md)

[Verification records, reproduction, and release gates](docs/evaluator.md)

## Choose an example

- **Temperature — follow a successful update.** Start here to see a candidate smooth one numeric reading, qualify on fresh samples, and commit. [Source](examples/temperature) · [Host commands and expected result](docs/application-contracts.md#run-the-examples)
- **Pressure replay — configure your own validation policy.** Run the bundled pressure recording, edit `validation.yaml`, and replay the same input to see how the decision changes. This is the starting point for your own scalar recordings. [Source and sample data](examples/scalar_replay) · [Codelab](docs/codelab.md) · [Policy walkthrough](docs/application-contracts.md#run-the-pressure-policy-on-a-host)
- **Interlock — handle a custom message and test rollback.** A C adapter reads two contact bytes. The host runner injects an invalid candidate output during probation so you can watch the previous worker resume. [Source](examples/interlock) · [Host commands and expected result](docs/application-contracts.md#run-the-examples)
- **Ego-motion — compare two estimators.** Start with the bundled reference recording, then try a reversed-axis candidate on KITTI-360 or a learned wheel-speed correction on NCLT. [Source](examples/ego_motion) · [Bundled run](#run-the-bundled-reference-example) · [KITTI-360 rejection](#reproduce-the-wrong-turn-rejection) · [NCLT model guide](docs/guides/model-backed-motion.md)

## Integrate your application

1. Connect your current and candidate workers to the same input stream. For one measurement and estimate, start with a scalar profile. For a structured message, connect a C or C++ adapter. [Application contracts](docs/application-contracts.md)
2. Write rules against your own numeric fields. For example, reject the candidate when its pressure estimate differs from the measurement by more than 0.5 kPa on three of the last ten samples. A separate rule can hold promotion while the two versions disagree, then let qualification resume when the disagreement clears. [Runnable YAML example](docs/application-contracts.md#run-the-pressure-policy-on-a-host)
3. Run in observation mode and inspect the report. It identifies the first rejection, the rule that fired, and whether the existing version's outputs reached the receiver on time. The motion replay below shows this workflow on QNX.

### Try the motion example

Build and install the [vehicle and mobile-robot trial kit](docs/field-comparison.md#run-on-the-host). Wrap your C or C++ estimator in the worker’s `update` callback and pass its source as `MOTION_CANDIDATE_SOURCE` to CMake. The starter maps timestamped forward speed and body yaw rate with units and validity bits. Set `deployment=observe` in the service profile. A separate receiver timestamps the incumbent’s output.

### Run the bundled reference example

Follow [Run on the host](docs/field-comparison.md#run-on-the-host) to build the kit, replay its 20 bundled samples, and open the resulting report.

To run the same input on QNX, unpack the matching [target kit](docs/field-comparison.md#build-a-target-kit) and run from its top-level directory. Use a writable filesystem that supports FIFOs.

```sh
sh bin/compare.sh /data/reference-capture
```

Copy the capture to the analysis host and create the Workbench report.

```sh
python3 motion-kit/host/comparison_report.py reference-capture --json > reference-comparison.json
```

Open `reference-comparison.json` in the Workbench. In the recorded QNX guest run the candidate became eligible at sample 12, and all 20 incumbent outputs reached the independent receiver on time. [Reference run evidence](docs/evidence/relocatable-motion-kit.md)

### Reproduce the wrong-turn rejection

Follow the [KITTI-360 replay steps](docs/evidence/field-comparison.md#reproduce-the-rejection) to build the deliberately reversed-axis candidate and replay 60 samples from a recorded drive on the host. Open `axis-capture/comparison.json` in the Workbench. The command returns exit code 1 when the comparison verifies a rejection.

On the physical Pi replay, sample 20 had a measured yaw rate of +0.340402 rad/s. The candidate returned −0.340402 rad/s. The difference of 0.680804 rad/s exceeded the configured 0.35 rad/s limit, so the broker rejected the candidate. The independent receiver recorded all 60 outputs from the incumbent on time. To try another limit, edit `motion-fields.json` and rebuild the kit. [Physical Pi results](docs/evidence/field-comparison.md#physical-qnx-raspberry-pi-4b)

### Adapt the comparison to your inputs

For a single measured quantity, start with the [copyable scalar replay project](docs/application-contracts.md#compare-a-recording-with-two-application-builds). For an estimator with learned weights, the [model-backed motion example](docs/guides/model-backed-motion.md#prestarted-qnx-staging) shows a stock model qualifying in a QNX x86-64 guest and a replacement with a deliberate +3 m/s bias being rejected during replay.

A validation rule can also flag a disagreement for review with `action: record_only` while qualification continues. Workbench reports show release eligibility and delivery evidence. Assess estimator accuracy with a separate reference.

Use a settings file for scalar measurements such as temperature, or link a C or C++ adapter for structured messages such as a digital interlock. Both paths use the broker's replay, qualification, authority and rollback. [Application integration guide and runnable examples](docs/application-contracts.md)

## Run on QNX

Start with [QNX build and setup](docs/qnx-setup.md). Use the BSP and SDK target
components for your hardware, then measure your application under its own
timing and load requirements.

## Evaluator overview

- **Physical QNX example.** On Raspberry Pi 4B (2 GB), an independent receiver recorded 250,000/250,000 on-time authority receipts over 25 runs with a deterministic trace and no physical sensor. The configured period, decision deadline, and IPC cutoff were 20 ms, 10 ms, and 7.5 ms. There were zero decision misses and skipped slots under the declared workloads. [Qualification scope](docs/evaluator.md#physical-qnx-qualification-example) · [Qualification result](docs/evidence/pi4-physical-qualification-2026-11-29.md)

- [Application qualification recipes](docs/qualification.md) and [case results](docs/evidence/application-qualification-2026-11-29.md) for host, QEMU, and physical Pi runs.
- **Host.** The local workbench runs the compiled broker and separate worker processes over POSIX pipes. The recorded crash-and-retry run selected all 90 outputs and skipped one nominal slot. [Host lifecycle record](docs/evidence/live-lifecycle-2026-11-26.md#host-functional-observation)
- **QNX x86-64 in QEMU.** Native IPC validation passed the policy and staging checks, live deployment, and all 11 functional scenarios. The 11 scenarios used a 100 ms period and a 75 ms decision budget. At the default 20 ms period, 10 ms budget, and 7.5 ms IPC cutoff, five scenarios stopped early on deadline failures. [Original verification record](docs/validation/verification.md#native-qnx-execution-2026-11-23)

- **QNX timer behavior.** In a separate x86-64 QNX/QEMU comparison, the recorded-input producer requested a 50 µs thread-local timer tolerance for its final acquisition wait. With the same input and deadlines, the ordinary wait produced 9/12 expected outcomes and the revised wait produced 12/12. The independent receiver recorded 720/720 on-time incumbent outputs in the revised runs. [Matched runs and timing conditions](docs/evidence/strict-replay-timing.md#production-source-wait)

![ShadowDeploy workbench during a host run](docs/workbench.jpg)

<details>
<summary>November 26 QNX guest results</summary>

- **Crash, rollback, and retry.** The same broker rolled back to its baseline after the promoted candidate crashed, then staged and committed a fresh candidate. The run used a 200 ms period and a 150 ms decision budget. The strict timing check failed on one skipped nominal slot. A separate protocol v2 check accepted all 4 canonical replies and rejected all 73 noncanonical replies in its test matrix. [Lifecycle and protocol evidence](docs/evidence/live-lifecycle-2026-11-26.md)
- **Cancellation and timing.** The broker accepted operator cancellation at a sample boundary and selected the baseline. With a 10 ms decision budget, two guest busy loops reproduced a first-input miss even with only the baseline running. In a separate gated IPC test at the unchanged 7.5 ms cutoff, direct thread-state observation passed 12/12 cases. The external `pidin` observer was inconclusive in all 12. [IPC fixture comparison](docs/validation/qnx-ipc-fixture.md#observer-comparison-on-qnx-x86-64) · [Default-budget diagnosis](docs/evidence/qnx-preboard-campaign-2026-11-26.md#default-budget-guest-and-host-clock-comparison)

</details>

## Configure and operate a service

Choose per-service timing and a residual policy in the [service configuration](docs/guides/service-config.md).

Use [the local deployment hook](docs/guides/deployment-hook.md) to attach a candidate from an installer while the broker is running.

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

[Architecture](docs/architecture.md) · [QNX setup](docs/qnx-setup.md) · [Integration guides](docs/guides) · [Validation procedures and results](docs/validation)

Development was assisted by OpenAI Codex. The project makes no certification claim and is independent of QNX. QNX is a trademark of its respective owner. SDK use is subject to QNX's terms. [MIT license](LICENSE)

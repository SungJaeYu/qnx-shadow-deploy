# QNX ShadowDeploy

Test an update on a running QNX device before giving it control of the output. The broker sends each input to both versions and keeps the original worker active after handover. If the candidate drops out, the original worker can supply a result for that same input.

**[Watch the 2:33 QNX demo](https://youtu.be/FLvYFK48N_U)** · [Inspect a rejected update at 1:38](https://youtu.be/FLvYFK48N_U?t=98) · [See the standby deliver the same sample at 2:08](https://youtu.be/FLvYFK48N_U?t=128)

**[Compare three recorded QNX runs in your browser](https://sungjaeyu.github.io/qnx-shadow-deploy/)**, with no installation required. Start with the two pressure runs on a Raspberry Pi 4B. Both use the same inputs and filters. The original policy rejects the candidate at sample 7. With both rules set to `record_only`, ShadowDeploy logs the differences and marks the candidate eligible at sample 8. The baseline supplies all 12 outputs on time in each run. The separate rollback recording shows an actual handover: the candidate takes over at sample 21, disconnects at sample 41, and the baseline supplies that same sample. The independent receiver gets all 100 outputs on time.

## What happened when the candidate disconnected?

On a physical Raspberry Pi 4B, the candidate took over at sample 21 and disconnected at sample 41 during its trial period. The original estimator had already processed that sample. The Pi’s independent receiver recorded its standby result **0.196 ms after sample 41 was acquired**. All 100 outputs arrived before their deadlines in this synthetic-input run (200 ms period, 10 ms decision deadline). [Replay and verify the recording](docs/evidence/pi4-rollback-demo/README.md)

**Separate load test.** Across 25 runs on a Raspberry Pi 4B, the receiver recorded **250,000 of 250,000 outputs on time** with a 20 ms period and a 10 ms decision deadline. These results apply to the tested workloads and synthetic inputs. [Workload and timing details](#evaluator-overview)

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

![ShadowDeploy workbench during a host run](docs/workbench.jpg)

## How handover works

On QNX 8, the broker sends each sample to both worker processes with `MsgSend()`. Each worker receives it with `MsgReceive()` and returns its estimate with `MsgReply()`. Before sending, the broker sets a kernel timeout with `TimerTimeout()` to bound the wait for each exchange. In observation mode the existing estimator keeps supplying the output. In deployment mode the broker can switch to a qualified candidate at a sample boundary. [Broker implementation](src/process.cpp#L169-L172) · [Worker implementation](src/application_worker.cpp#L65-L91)

## Integrate your application

1. [Choose a recorded example](OPERATIONS.md#choose-an-example) to see how an update qualifies or fails.
2. [Connect your workers and configure comparison rules](OPERATIONS.md#integrate-your-application). Observe the candidate before enabling handover.
3. [Stage, cancel and monitor a service](OPERATIONS.md#configure-and-operate-a-service).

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

<details>
<summary>November 26 QNX guest results</summary>

- **Crash, rollback, and retry.** The same broker rolled back to its baseline after the promoted candidate crashed, then staged and committed a fresh candidate. The run used a 200 ms period and a 150 ms decision budget. The strict timing check failed on one skipped nominal slot. A separate protocol v2 check accepted all 4 canonical replies and rejected all 73 noncanonical replies in its test matrix. [Lifecycle and protocol evidence](docs/evidence/live-lifecycle-2026-11-26.md)
- **Cancellation and timing.** The broker accepted operator cancellation at a sample boundary and selected the baseline. With a 10 ms decision budget, two guest busy loops reproduced a first-input miss even with only the baseline running. In a separate gated IPC test at the unchanged 7.5 ms cutoff, direct thread-state observation passed 12/12 cases. The external `pidin` observer was inconclusive in all 12. [IPC fixture comparison](docs/validation/qnx-ipc-fixture.md#observer-comparison-on-qnx-x86-64) · [Default-budget diagnosis](docs/evidence/qnx-preboard-campaign-2026-11-26.md#default-budget-guest-and-host-clock-comparison)

</details>

[Verification records, reproduction, and release gates](docs/evaluator.md)

[Architecture](docs/architecture.md) · [QNX setup](docs/qnx-setup.md) · [Integration guides](docs/guides) · [Validation procedures and results](docs/validation)

Development was assisted by OpenAI Codex. The project makes no certification claim and is independent of QNX. QNX is a trademark of its respective owner. SDK use is subject to QNX's terms. [MIT license](LICENSE)

# Validate a software update on QNX 8.0 while keeping the existing application output

In this codelab you run a new version of a pressure filter beside the current one. Both versions receive the same samples. Only the current version drives the output. You write the rules that decide what happens when the two versions disagree, then replay the same recording to see how each rule changes the decision.

**Time:** about 30 minutes on a Linux or macOS host. Add about 20 minutes for the optional QNX target run.

## What you will learn

By the end you can explain and demonstrate the following:

- How ShadowDeploy runs a candidate worker as a separate process beside the incumbent and sends both the same input.
- How a YAML rule chooses one of three actions when results differ: **record** the difference, **hold** promotion, or **reject** the candidate.
- How to confirm with an independent receiver that every incumbent output arrived before its deadline while the candidate was under test.
- Where QNX message passing (`MsgSend`, `MsgReceive`, `MsgReply`) and `TimerTimeout` bound each exchange with a worker.

## What you need

- CMake 3.20 or later, a C11 compiler and a C++17 compiler
- Python 3.9 or later with PyYAML
- A clone of this repository. Run every command from the repository root.

If PyYAML is missing, install it in a virtual environment:

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install PyYAML
```

For the optional target step you also need QNX SDP 8.0 and a QNX 8.0 target. The recorded run below used a Raspberry Pi 4B. [QNX setup](qnx-setup.md)

## 1. Understand the example

[`examples/scalar_replay`](../examples/scalar_replay) contains four inputs:

| File | Purpose |
| --- | --- |
| [`worker.cpp`](../examples/scalar_replay/worker.cpp) | An exponential smoothing filter for coolant pressure. One source file builds two programs. The incumbent uses `alpha = 0.75`. The candidate uses `alpha = 0.5`, so it smooths more and lags further behind a rising signal. |
| [`recording.csv`](../examples/scalar_replay/recording.csv) | Twelve samples, 500 ms apart, that rise from 210 to 221 kPa. |
| [`profile.conf`](../examples/scalar_replay/profile.conf) | The contract, period (500 ms), decision deadline (475 ms) and `deployment=observe`. In observation mode the incumbent keeps the output, even when the candidate qualifies. |
| [`validation.yaml`](../examples/scalar_replay/validation.yaml) | The two rules you will edit. |

The worker contains only the filter logic. `shadow_application_worker()` handles the transport:

```cpp
int update(void* context, uint64_t, uint64_t acquired_ns, const uint8_t* input, uint8_t* output) {
    ...
    const double pressure_kpa = filter.update(measurement_kpa);
    ...
}

int main(int argc, char** argv) {
    ...
    return shadow_application_worker(contract_id, sizeof(double), 2 * sizeof(double), update, &filter);
}
```

The policy has two rules:

```yaml
- name: pressure_tracking          # candidate vs. measurement
  violation: {above: 0.5, unit: kPa}
  trigger: {mode: rolling_window, window_samples: 10, min_violations: 3}
  action: reject_candidate
- name: version_disagreement       # candidate vs. incumbent
  violation: {above: 0.25, unit: kPa}
  trigger: {mode: immediate}
  action: hold_promotion
```

## 2. Build and run the default policy

```sh
python3 tools/compile_validation_profile.py examples/scalar_replay/validation.yaml /tmp/pressure.conf
cmake -S examples/scalar_replay -B build-pressure -DBUILD_TESTING=OFF
cmake --build build-pressure --target pressure-comparison --parallel 2
sh examples/run_comparison.sh build-pressure/shadowdeploy/shadow-demo \
  build-pressure/shadowdeploy/shadow-receive-authority /tmp/pressure.conf \
  build-pressure/pressure-incumbent build-pressure/pressure.manifest \
  examples/scalar_replay/recording.csv capture-default
python3 tools/comparison_report.py capture-default
```

The compiler turns the YAML into a flat `.conf` file. The target reads only this file and needs no YAML library. `run_comparison.sh` starts the broker, the incumbent and the independent receiver, and stages the candidate partway through the recording. Each run needs a new capture directory.

**Expected result.** The report returns exit code 1 and prints:

```text
coolant-pressure-v1: rejected
Incumbent receipts 12/12, 0 late, 0 planned or acquired without receipts (deadline 475 ms).
Independent receiver status pass.
...
First failure at sequence 7, generation 1 [semantic]. validation.pressure_tracking.
...
Candidate 215.016 kPa, reference 216 kPa. Absolute error limit 0.5 kPa. 3 violations in a window of 10, 3 required.
```

Latency values depend on your machine.

**What happened.** The candidate is staged at sample 4. It replays recent history to rebuild its filter state, then receives live samples from sample 5. On the rising signal its estimate stays more than 0.5 kPa below the measurement. The third violation in the 10-sample window, at sample 7, rejects it. All 12 outputs came from the incumbent. A separate receiver process timestamped each one, and the report matched every receipt against its deadline.

Exit codes: **0** means the candidate is eligible and delivery was verified. **1** means a verified rejection. **2** means the evidence is incomplete.

## 3. Record instead of reject

A noisy sensor or an early prototype can still be worth observing after it fails a rule. Copy the policy:

```sh
cp examples/scalar_replay/validation.yaml examples/scalar_replay/review.yaml
```

Keep the copy beside `profile.conf`. The compiler resolves `base_profile` relative to the YAML file. In `review.yaml`, change **both** `action:` values to `record_only`. Then compile and replay the same recording:

```sh
python3 tools/compile_validation_profile.py examples/scalar_replay/review.yaml /tmp/pressure-review.conf
sh examples/run_comparison.sh build-pressure/shadowdeploy/shadow-demo \
  build-pressure/shadowdeploy/shadow-receive-authority /tmp/pressure-review.conf \
  build-pressure/pressure-incumbent build-pressure/pressure.manifest \
  examples/scalar_replay/recording.csv capture-review
python3 tools/comparison_report.py capture-review
```

**Expected result.** Exit code 0:

```text
coolant-pressure-v1: eligible
Incumbent receipts 12/12, 0 late, 0 planned or acquired without receipts (deadline 475 ms).
Candidate observations 8. Eligible at [8]. Skipped nominal slots 0.
Record-only rule version_disagreement: active on 8 samples, first at 5.
Record-only rule pressure_tracking: active on 6 samples, first at 7.
```

The input and the binaries are unchanged. Only the policy changed. The disagreement is still recorded, sample by sample, but qualification continues. Timing, contract and transport checks still apply. Because the profile is in observation mode, the incumbent still supplies all 12 outputs.

## 4. Your turn

Edit `review.yaml`, starting each time from a fresh copy of `validation.yaml`. Use a new capture directory for each run. Predict the result before you run it.

| Change | Result on the bundled recording |
| --- | --- |
| `pressure_tracking` trigger → `{mode: immediate}` | `rejected` at sample 5, the first live observation. Exit 1. |
| `pressure_tracking` limit → `above: 2.0` | `insufficient_evidence`. The tracking rule never fires, but `version_disagreement` holds promotion through sample 12. The report shows `[promotion_held]`. Exit 2. |
| `version_disagreement` action → `record_only` | Still `rejected` at sample 7. The reject rule is independent of the hold rule. |

The second row shows the difference between hold and reject. A hold does not end the trial. It prevents eligibility while the trigger is active, and qualification resumes when the disagreement clears. On a physical Pi 4B, a replay with a 2 kPa step held qualification at samples 9 and 10 and restored eligibility at 11. [Pi result](application-contracts.md#pressure-replay-on-a-physical-raspberry-pi-4b)

Rule reference: `consecutive` triggers, `baseline.` versus `input.` references, and mapping your own binary fields are described in [named validation rules](application-contracts.md#change-a-policy-and-see-the-difference).

## 5. Look at the QNX code path

On a host the broker talks to workers over pipes. Built for QNX, the same broker uses native message passing. Each worker is a separate process started with `posix_spawn`.

**Worker side** ([`src/application_worker.cpp`](../src/application_worker.cpp)). The worker creates a channel, sends its channel ID to the broker over stdout during the handshake, and then serves one request at a time:

```cpp
hello.channel = ChannelCreate(0);
...
const rcvid_t rcvid = MsgReceive(hello.channel, &request, sizeof(request), &info);
...  // size checks, then your update() callback
if (MsgReply(rcvid, sizeof(reply), &reply, sizeof(reply)) == -1) return 1;
```

**Broker side** ([`src/process.cpp`](../src/process.cpp)). The broker attaches to that channel with `ConnectAttach(ND_LOCAL_NODE, child, hello.channel, _NTO_SIDE_CHANNEL, 0)`. Before every exchange it arms a kernel timeout on the absolute monotonic deadline:

```cpp
// No intervening kernel call may clear the timeout before MsgSend.
if (TimerTimeout(CLOCK_MONOTONIC, _NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY | TIMER_ABSTIME,
                 nullptr, &deadline, nullptr) == -1) return TransportStatus::disconnected;
const long result = MsgSend(connection, request, length, &receive, sizeof(receive));
```

`_NTO_TIMEOUT_SEND | _NTO_TIMEOUT_REPLY` covers both blocked states. A worker that is busy and has not called `MsgReceive` yet (SEND-blocked) and a worker that received the request but has not replied (REPLY-blocked) both return `ETIMEDOUT` by the deadline. The broker marks that observation as a timeout and keeps the incumbent's output. The IPC budget therefore bounds how long a stalled candidate can block an exchange. Scheduling and timer granularity can still delay the return, so measure timing on your own target. A reply of the wrong size is a protocol error, and a dead peer is a disconnect.

The validation rules run in the broker after both replies arrive ([`src/policy.cpp`](../src/policy.cpp), `Supervisor::rules_allow`). Each rule keeps a bit history of its last N violations. When several rules fire on the same sample, a reject takes precedence over a hold.

## 6. Optional: run it on a QNX 8.0 target

Source the QNX SDP 8.0 environment and cross-build. Use `qnx8-x86_64.cmake` for an x86-64 target.

```sh
cmake -S examples/scalar_replay -B build-pressure-qnx -DBUILD_TESTING=OFF \
  -DCMAKE_TOOLCHAIN_FILE="$PWD/cmake/qnx8-aarch64.cmake"
cmake --build build-pressure-qnx --target pressure-comparison --parallel 2
```

Copy the following to one directory on the target: `shadowdeploy/shadow-demo`, `shadowdeploy/shadow-receive-authority`, `pressure-incumbent`, `pressure-candidate`, `pressure.manifest` from the build directory, plus `/tmp/pressure.conf`, `examples/scalar_replay/recording.csv` and `examples/run_comparison.sh`. On the target, from that directory:

```sh
sh run_comparison.sh ./shadow-demo ./shadow-receive-authority pressure.conf \
  ./pressure-incumbent pressure.manifest recording.csv capture-qnx
```

Copy `capture-qnx` back and run `python3 tools/comparison_report.py capture-qnx` on the host.

**Recorded result.** On a Raspberry Pi 4B with QNX SDP 8.0.6, the stock policy rejected the candidate at sample 7, the same as on Linux, and the receiver recorded 12/12 incumbent outputs on time. The record-only policy made the candidate eligible at sample 8 with the same rule annotations as in step 3. The original captures are in the repository. Recount them yourself:

```sh
python3 tools/verify_output_receipts.py \
  docs/evidence/pi4-pressure-2026-12-03/stock/telemetry.jsonl \
  docs/evidence/pi4-pressure-2026-12-03/stock/authority.receipts
python3 tools/comparison_report.py docs/evidence/pi4-pressure-2026-12-04/record-only
```

[All three Pi trials and their run conditions](application-contracts.md#pressure-replay-on-a-physical-raspberry-pi-4b)

## Summary

You ran a candidate beside the current version on identical input. With one recording and three policies you saw three outcomes: rejected at sample 7, eligible with recorded differences, and held. In every run the receiver showed that the existing output arrived on time. On QNX, the broker bounds each worker exchange with `TimerTimeout` on `MsgSend`.

**Next steps**

- Map your own fields and thresholds: [connect your own fields](application-contracts.md#connect-your-own-fields)
- Watch a candidate take over the output and then roll back: [interlock example](application-contracts.md#run-the-examples)
- Inspect a recorded Pi 4B rollback in the workbench: [rollback recording](evidence/pi4-rollback-demo/README.md)

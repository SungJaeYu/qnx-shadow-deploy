# Integrate a QNX application

ShadowDeploy accepts a same-host stream of acquisitions and runs the current and staged workers as separate processes. The broker checks sequence and time, replays bounded history, applies the application's acceptance rules, and owns the authority pipe throughout qualification, promotion, probation, rollback, and commit.

- Use a **scalar profile** for one numeric measurement and one estimated value and rate per acquisition. Set the contract, unit, and tolerances in the profile. The supplied scalar workers can run any such profile without code changes.
- Use a **native application adapter** for application-defined messages or acceptance rules. Link a small trusted C or C++ adapter into a broker target and use the public worker and producer helpers. The interlock example uses two independent contact bytes and returns an enumerated byte.

Both application types support [named validation rules](#named-validation-rules) during live shadow qualification. Existing range configurations, commands, and protocol-2 workers continue to use the range demonstration.

## Run the examples

Build on a POSIX host and run the end-to-end examples. The runner consumes the dedicated authority pipe and checks its output.

```sh
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug
cmake --build build --parallel 2
python3 examples/run_application.py temperature --build-dir build --recording /tmp/temperature.jsonl
python3 examples/run_application.py interlock --build-dir build
```

The temperature producer emits readings around 22 degC. The candidate smooths the input and commits after replay and fresh qualification. The interlock runner checks all four combinations of the two contacts and injects an invalid candidate enum during probation. The broker returns to the previous worker and continues publishing the expected bytes.

To view the saved temperature telemetry, start `python3 tools/serve.py`, open the Workbench, and load `/tmp/temperature.jsonl` as a recording. Its value chart uses `degC`. Interlock payloads remain in the JSON Lines records for the application to decode.

The same workers, broker and producer cross-build for QNX. On a local QNX target, copy the relevant binaries and manifest into one directory, including `shadow-example-producer` and `shadow-receive-authority`, and copy `examples/run_application.sh` and its selected `PROFILE/profile.conf` with the same relative layout. Run one of the following commands from that example directory.

```sh
sh run_application.sh temperature /path/to/bin /data/temperature-results
sh run_application.sh interlock /path/to/bin /data/interlock-results
```

The shell runner needs no Python or board-specific driver. It starts a continuous run, supplies the local producer, and stages after four acquisitions. It verifies the broker reports a commit and the last authority record belongs to the committed generation, then reports the paths of `telemetry.jsonl` and timestamp-prefixed `authority.receipts`. Choose a new output directory on a writable filesystem that supports local AF_UNIX sockets, for example a QNX6 volume. The QNX process must have local `io-sock` available. The runner creates a private runtime directory inside the output directory and checks its socket path length. The default QNX `/tmp` may be backed by `/dev/shmem`, which cannot be used for the control socket.

Copy the two files to a host and check the independent receipts. The verifier matches the original payload or scalar estimate, artifact generation, sequence, and broker deadline.

```sh
python3 tools/verify_output_receipts.py temperature-results/telemetry.jsonl \
    temperature-results/authority.receipts
```

These fixtures use an 80 ms period and 60 ms deadline. Measure the deployed application and choose limits on the target where it will run.

## Compare a recording with two application builds

Copy [the scalar replay example](../examples/scalar_replay) into a directory outside the ShadowDeploy checkout. It contains a CMake project, a stateful C++ pressure filter, a profile and a short synthetic recording. From the copied directory, set `SHADOWDEPLOY_SOURCE` to the absolute path of your checkout and build each worker in its own directory.

```sh
cmake -S . -B build-incumbent -DSHADOWDEPLOY_SOURCE="$SHADOWDEPLOY_SOURCE" -DBUILD_TESTING=OFF
cmake --build build-incumbent --parallel 2 --target pressure-incumbent shadow-demo shadow-receive-authority
cmake -S . -B build-candidate -DSHADOWDEPLOY_SOURCE="$SHADOWDEPLOY_SOURCE" -DBUILD_TESTING=OFF
cmake --build build-candidate --parallel 2 --target pressure-candidate

sh "$SHADOWDEPLOY_SOURCE/examples/run_comparison.sh" \
  build-incumbent/shadowdeploy/shadow-demo build-incumbent/shadowdeploy/shadow-receive-authority \
  profile.conf build-incumbent/pressure-incumbent build-candidate/pressure.manifest recording.csv capture
python3 "$SHADOWDEPLOY_SOURCE/tools/comparison_report.py" capture
python3 "$SHADOWDEPLOY_SOURCE/tools/comparison_report.py" capture --json > comparison.json
```

The runner accepts the incumbent executable and the candidate manifest generated beside its executable by `shadow_application_manifest`. Keep the manifest and that executable together when copying the build. The runner checks manifest protocol, target, contract, payload sizes and executable path against the service profile before starting either worker. It starts the local replay producer, broker and independent receiver using dedicated pipes. Use the runner and broker from the same checkout. Paths are relative to the current directory unless absolute. Keep all inputs unchanged until the run finishes. The runner opens the recording separately for validation, source timestamp capture and replay.

The capture command returns 0 when the run finishes. The report returns 0 for an eligible candidate with verified on-time incumbent outputs, 1 for a verified candidate rejection, or 2 for insufficient, incomplete or invalid evidence. Open `comparison.json` in the Workbench to inspect the result. Choose a new capture directory for each run. Preserve the whole directory to retain broker telemetry, independent output receipts and source timestamps.

To adapt the example, replace the filter function or build your own incumbent and candidate targets using the worker callback in `worker.cpp`. Change the contract ID consistently in the workers, profile and CMake manifest arguments. Set `quantity`, `unit`, the acceptance limits, period and deadline for your application. The example uses a 500 ms period and 475 ms decision deadline for a short host demonstration. Supply an unquoted two-column CSV header in the form `source_ns,quantity[unit]`. Use unsigned integer nanoseconds in strictly increasing order and finite values in the declared unit. The replay parser reports unknown fields and unit mismatches in the header and gives the row number for invalid or nonmonotonic times.

The first sample starts at the target's monotonic time after the broker and receiver are ready. Each subsequent scheduled acquisition adds its original offset from the first source timestamp. Source timestamps are saved in `source-timestamps.ns`. A late producer wake consumes the deadline budget. The report counts skipped nominal slots and missing outputs separately. If a gap outlasts the broker's input wait, capture ends with an input error and the report names the first missing sequence. The reported maximum decision and acquisition-to-receiver latencies are measured on the replay target over the available observations.

Use the same runner with a native adapter and the versioned `source_ns,payload_hex[CONTRACT_ID]` CSV mapping for structured records. The [field comparison guide](field-comparison.md) shows the mapping of speed and angular rate into `ego-motion-v1` and the measured KITTI-360 and NCLT trials.

## Scalar profiles

Copy [the temperature profile](../examples/temperature/profile.conf) and set:

| Setting | Meaning |
| --- | --- |
| `application=scalar-v1` | Selects the scalar wire and policy. |
| `contract_id`, `quantity`, `unit` | Identifiers for the message contract, measured quantity and unit. Rate uses unit per second. |
| `minimum_value`, `maximum_value` | Inclusive bounds on measurements and estimated values. |
| `maximum_rate_per_s`, `maximum_step` | Maximum absolute estimated rate and maximum absolute step between accepted values, including changes of authority. |
| `rollback_slew_per_s` | Slew used to reserve fallback headroom over the larger of the nominal and observed acquisition intervals. |
| `residual_allowance`, `residual_excess_samples` | Maximum absolute error against the measurement and consecutive violations needed to reject the worker. |

Use ASCII letters, digits, underscores, hyphens and periods in identifiers. Contract IDs have a 48-character limit. Quantity names, unit names, artifact labels and profile arguments have a 64-character limit. All limits are expressed in the configured unit or unit per second. Keep the same contract ID for compatible message semantics. Use a new ID when the representation or interpretation changes.

Pass a dedicated read pipe above descriptor 2 as `--application-fd`. The producer emits one line per acquisition in a single write. For example, `scalar enclosure-temp-v1 12 1234567890 22.75` followed by a newline carries the application ID, sequence, local `CLOCK_MONOTONIC` acquisition time in nanoseconds, and measured value. Start sequence at 1 for each broker run. Preserve the actual acquisition timestamp when forwarding data. The broker gives the producer one second to supply the first record and thereafter waits up to one configured period for each new record. It applies the same IPC freshness budget to every acquisition.

The incumbent uses `--worker /path/to/shadow-scalar-worker`. In rolling mode, start the broker with `--control-socket` and an independent authority pipe as `--output-fd`. Submit an absolute manifest path to `shadowctl --socket SOCKET deploy MANIFEST --wait` while the producer and consumer are running. An unattended example can use `--candidate-manifest` and `--stage-at` instead.

Use the generated `temperature.manifest` as a template. Format 2 declares `protocol=3`, the same native OS and architecture as the broker, `input_size=8`, `output_size=16`, `adapter_abi=0`, and `contract=ID:QUANTITY:UNIT`. Both peers must agree on protocol version, contract ID and payload sizes during startup. Deployments with durable state also check the identity on restart. The scalar workers use the same-ABI binary64 representation for a value and an estimated rate.

## Native adapter

1. Create a header with the two application payload layouts and versioned contract ID. Payloads must be 1 to 64 bytes each. Use deterministic byte layouts so the producer, workers and adapter interpret the data identically. [Interlock layout](../examples/interlock/interlock.h)
2. Implement `shadow_linked_application()` with the descriptor and callbacks declared in the public C header. Build with `cmake -S . -B build -DSHADOW_NATIVE_ADAPTER_SOURCE=/absolute/path/adapter.c` and run the resulting `shadow-application` broker. Configure `application=native-v1` and its `contract_id`. The callbacks validate a current input, validate a current proposal against input and previous output from that worker, permit a change of authority, and decide whether the two current outputs provide sufficient fallback protection. Declare `monitor_size` up to 64 bytes when the output validator needs history. The broker gives each worker its own zero-initialized byte buffer, keeps updates only after an accepted observation, and transfers the candidate buffer from replay to live checks and then to the incumbent on commit. A rollback retains the incumbent's buffer. Use byte operations or `memcpy` and keep the callback inside the declared boundary. The interlock adapter checks a discrete reference, requires the two current outputs to agree during probation, and permits closure at handoff only if the previous authority was already closed. Callbacks execute inside the broker. Keep them pure and bounded, and measure their execution within the target's decision budget. [ABI](../include/shadow/application.h), [interlock adapter](../examples/interlock/adapter.c)
3. In the producer, call `shadow_application_write()` with the local acquisition timestamp and original bytes. In each worker, call `shadow_application_worker()` with the contract ID, sizes and a callback that fills the output bytes. Link `shadow_application_wire` and its thread dependency. Host workers use POSIX pipes, and QNX workers use native messages for requests and replies. The worker receives `CONTRACT_ID [ARG ...]` directly through process arguments. Native workers declare their compatible contract when starting the wire helper. In the native manifest set `contract=ID`, `input_size`, `output_size` and `adapter_abi=1`. Change the versioned contract ID when byte meaning changes, including changes that preserve both sizes. A closed producer pipe follows the caller's POSIX SIGPIPE disposition. The helper returns `-1` with `errno` on write failures that return, and the example producer ignores SIGPIPE to report the failure. [Example producer](../examples/application_producer.cpp), [interlock worker](../examples/interlock/worker.cpp)

### Pass application arguments

Format 2 uses `argc=N` followed by exactly `arg_0` through `arg_{N-1}`. Use `argc=0` for a worker that needs only the contract ID. The incumbent's service settings use `worker_argc=N` and `worker_arg_0` through `worker_arg_{N-1}`; omitting them supplies zero arguments. Both formats allow up to eight arguments of 96 printable ASCII bytes each. The text after the first equals sign becomes the complete argument, preserving empty arguments, spaces and additional equals signs. The broker executes the binary directly without shell processing. Durable deployments persist the exact argument list and schema for restart. Earlier experimental application descriptors report an incompatible state format and require a fresh application state directory.

The v3 message envelope carries the original sequence, acquisition timestamp, payload size and bytes. The native authority record is schema 2 JSON Lines with run ID, sequence, source, deadline, artifact label and generation, contract ID, and `payload_hex`. Decode the hex to recover exactly the selected bytes. A scalar authority record instead contains `unit`, `value`, and `rate_per_s`. Only the broker holds the authority writer. Apply a deadline-aware consumer and size its read path for the configured cadence.

Host runs verify lifecycle behavior and byte identity. QNX cross-building verifies the target executables and ABI layout. Run the examples on the intended target to validate its IPC, local producer and authority consumer timing.


### Build from an application-owned CMake project

Keep the adapter and worker in the application's repository. For example, this CMake configuration links a C adapter into the broker and builds a C worker containing a `main` that calls `shadow_application_worker()`.

```cmake
cmake_minimum_required(VERSION 3.20)
project(my_service LANGUAGES C CXX)

set(SHADOW_NATIVE_ADAPTER_SOURCE "${CMAKE_CURRENT_SOURCE_DIR}/adapter.c"
    CACHE FILEPATH "Application adapter")
add_subdirectory("${SHADOWDEPLOY_SOURCE}" shadowdeploy)

add_executable(my-worker worker.c)
target_link_libraries(my-worker PRIVATE shadow_application_wire)
```

Set `SHADOWDEPLOY_SOURCE` to a local ShadowDeploy checkout. For a target build, source your licensed QNX SDP environment and pass the matching ShadowDeploy toolchain file to CMake. Use a fresh CMake build directory for each architecture.

```sh
cmake -S . -B build -DSHADOWDEPLOY_SOURCE=/path/to/ShadowDeploy -DBUILD_TESTING=OFF
cmake --build build --target shadow-application my-worker shadowctl
```

Start `build/shadowdeploy/shadow-application` with the matching native profile, your incumbent `build/my-worker`, and the producer, authority and control endpoints. Copy `interlock.manifest` to your deployment directory and set its contract, artifact, OS, architecture and candidate executable for your project. Keep the broker, any staged worker and the producer on the same ABI. Use distinct artifact labels for operator-visible releases.

## Named validation rules

Start with the [runnable pressure policy](#run-the-pressure-policy-on-a-host), then [map your own fields](#connect-your-own-fields).

### Run the pressure policy on a host

From the repository root on Linux or macOS, use CMake 3.20+, C11 and C++17 compilers, and Python 3.9+ with PyYAML. If PyYAML is missing, create a virtual environment with `python3 -m venv .venv`, activate it with `. .venv/bin/activate`, and run `python3 -m pip install PyYAML`. The bundled example succeeds when the report shows **rejected at sample 7** and **12/12 incumbent receipts** on time. Its final command returns exit code **1** for this expected rejection. Choose a fresh capture directory for each run.

```sh
python3 tools/compile_validation_profile.py examples/scalar_replay/validation.yaml /tmp/pressure.conf
cmake -S examples/scalar_replay -B build-pressure -DBUILD_TESTING=OFF
cmake --build build-pressure --target pressure-comparison --parallel 2
sh examples/run_comparison.sh build-pressure/shadowdeploy/shadow-demo \
  build-pressure/shadowdeploy/shadow-receive-authority /tmp/pressure.conf \
  build-pressure/pressure-incumbent build-pressure/pressure.manifest \
  examples/scalar_replay/recording.csv pressure-capture
python3 tools/comparison_report.py pressure-capture
```

In the verified Linux run, the rule `validation.pressure_tracking` fired on sample 7, the third live observation over the 0.5 kPa limit. The independent receiver recorded all 12 incumbent outputs on time. The report returns **1** for a verified rejection, **0** for an eligible candidate with verified delivery, and **2** for incomplete evidence. Change the trigger in the YAML, compile it again, and choose a fresh capture directory to compare policies.

### Change a policy and see the difference

Copy `examples/scalar_replay/validation.yaml` to `examples/scalar_replay/review.yaml`. Keep it beside `profile.conf`: the compiler resolves `base_profile` relative to the YAML file. Each named rule specifies:

- **Compare** — `actual` is a candidate output. Use an `input.` reference to check agreement with a measurement, or a `baseline.` reference to compare versions. The metric is `absolute_error`. Both fields and the threshold must use the same unit.
- **Violation** — `above: 0.5` means an absolute difference greater than 0.5. A difference of exactly 0.5 passes.
- **Trigger** — `{mode: immediate}` fires on one violation. `{mode: consecutive, count: 3}` requires three in a row. `{mode: rolling_window, window_samples: 10, min_violations: 3}` fires on the third violation in the most recent ten observations, even before ten samples have arrived.
- **Action** — `record_only` annotates the sample while qualification continues. `hold_promotion` keeps the incumbent publishing until the trigger clears. `reject_candidate` ends qualification for this candidate.

For a trial with a noisy sensor, change **both** action values in `review.yaml` to `record_only`. This lets you inspect when the estimates differ. Existing timing, application and handoff checks still apply. Recompile the edited YAML and repeat the same input with the binaries built above:

```sh
python3 tools/compile_validation_profile.py examples/scalar_replay/review.yaml /tmp/pressure-review.conf
sh examples/run_comparison.sh build-pressure/shadowdeploy/shadow-demo \
  build-pressure/shadowdeploy/shadow-receive-authority /tmp/pressure-review.conf \
  build-pressure/pressure-incumbent build-pressure/pressure.manifest \
  examples/scalar_replay/recording.csv pressure-review-capture
python3 tools/comparison_report.py pressure-review-capture
```

On the bundled replay, look for eligibility at sample 8, a first disagreement at 5, and a first pressure-tracking annotation at 7. All 12 outputs still come from the incumbent in observation mode. On a target, pass the generated `.conf` to the broker; PyYAML is only needed on the authoring host.

### Pressure replay on a physical Raspberry Pi 4B

At commit `d49aec9`, the Mac cross-built `pressure-comparison` with QNX SDP 8.0.6 and `cmake/qnx8-aarch64.cmake`. The broker, both pressure workers and the independent receiver ran on the Pi in observation mode. The original and hold-release trials used a 500 ms period and a 475 ms deadline. The record-only trial below ran from commit `e521191` with the same period and deadline.

| Profile and input | Candidate events on the Pi | On-time incumbent receipts | Original capture |
| --- | --- | --- | --- |
| Original `validation.yaml` and `recording.csv` | As on Linux, `validation.pressure_tracking` rejected the candidate at sample 7 on the third violation in its 10-sample window. | 12/12 | [Telemetry](evidence/pi4-pressure-2026-12-03/stock/telemetry.jsonl) · [Receiver receipts](evidence/pi4-pressure-2026-12-03/stock/authority.receipts) |
| Only the original `version_disagreement` hold rule, with the original timestamps and a step from 210 to 212 kPa at sample 9 | Eligible at 8. The absolute difference between worker estimates exceeded 0.25 kPa at 9 and 10, then fell to 0.21875 kPa at 11. The broker recorded `candidate_eligible` again at 11. | 12/12 | [Telemetry](evidence/pi4-pressure-2026-12-03/hold-release/telemetry.jsonl) · [Receiver receipts](evidence/pi4-pressure-2026-12-03/hold-release/authority.receipts) |
| QNX `qnx-native-ipc`; original `recording.csv` unchanged. In `validation.yaml`, both `version_disagreement` and `pressure_tracking` use `record_only` (run commit `e521191`) | Candidate eligible at sample 8. `version_disagreement` was first recorded at sample 5 and active on 8 samples; `pressure_tracking` was first recorded at sample 7 and active on 6 samples. | 12/12 baseline receipts; 0 late, 0 missing, 0 skipped nominal slots | [Telemetry](evidence/pi4-pressure-2026-12-04/record-only/telemetry.jsonl) · [Receiver receipts](evidence/pi4-pressure-2026-12-04/record-only/authority.receipts) |

To recount deliveries from the repository root, match each receiver record to its broker sample and check its timestamp against the deadline:

```sh
for capture in \
    docs/evidence/pi4-pressure-2026-12-03/stock \
    docs/evidence/pi4-pressure-2026-12-03/hold-release \
    docs/evidence/pi4-pressure-2026-12-04/record-only; do
    python3 tools/verify_output_receipts.py "$capture/telemetry.jsonl" "$capture/authority.receipts"
done
python3 tools/comparison_report.py docs/evidence/pi4-pressure-2026-12-04/record-only
```

The receipt verifier checks each record against the broker sample, including the selected output artifact generation and its deadline.

### Connect your own fields

The scalar profile's `quantity` supplies the field name and its `unit` supplies the unit. The pressure example uses `candidate.coolant_pressure` and `input.coolant_pressure`. For a native contract, declare the wire layout once in the YAML. The producer and workers must already exchange those values in the specified layout. For example, an application may accept a measured shaft speed and return a filtered speed under a different field name.

```yaml
base_profile: shaft-service.conf
fields:
  input:
    shaft_rpm: {type: u16le, offset: 0, unit: rpm}
  output:
    filtered_rpm: {type: f32le, offset: 4, unit: rpm}
validation:
  rules:
    - name: shaft_speed_error
      compare: {actual: candidate.filtered_rpm, reference: input.shaft_rpm, metric: absolute_error}
      violation: {above: 50, unit: rpm}
      trigger: {mode: rolling_window, window_samples: 10, min_violations: 3}
      action: reject_candidate
```

`candidate` and `baseline` use the output layout. `input` uses the input layout. Supported numeric encodings are `u8`, `u16le`, `f32le`, and `f64le`. Offsets start at zero. Map fields that are present on every sample. Optional channels, packed flags, scaling and other application-specific decoding belong in the native adapter. Use a common unit on both sides.

Each profile accepts up to 16 rules, and each rule can track up to 64 observations. A non-finite compared value counts as a violation when a sample reaches rule evaluation. Each active record-only window appears in the sample's `recorded_rules`; the comparison report summarizes the first sequence and number of active samples per rule. Eligibility describes the configured checks. Assessing accuracy requires an independent reference.

Rules evaluate fresh pairs during live shadow qualification. A rejection ends qualification for that candidate. In observation mode, the broker continues the replay and the incumbent supplies the remaining outputs. A hold keeps the incumbent publishing and prevents eligibility or promotion until the trigger clears. Rejection takes precedence over a simultaneous hold. History starts fresh for each candidate. Existing transport, adapter, replay, handoff and probation checks still apply. A rule name, compared values, threshold and window count are recorded when it fires. Deploy the compiled profile to the target alongside the usual binaries. The target needs no YAML library.

# QNX ShadowDeploy · Integration and operations

[Project overview and host demo](README.md#run-the-host-demo) · [QNX setup](docs/qnx-setup.md) · [Service configuration](#configure-and-operate-a-service)

Run the commands below from the repository root after building the host tools. Start with a recorded example, then define acceptance rules for your own application.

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

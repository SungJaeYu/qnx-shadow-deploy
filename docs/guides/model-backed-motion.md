# Model-backed motion candidate

`motion-model` runs a four-coefficient ridge regression inside an application worker. It receives the same `ego-motion-v1` packets as the incumbent and corrects forward wheel speed. The target only needs the built-in C++ runtime and the existing application wire. The comparison uses `deployment=observe`, records the broker and independent receiver streams, and keeps the benchmark output under incumbent control.

## Model and state

Feature order is bias `1`, current speed magnitude divided by `3 m/s`, the change in speed magnitude divided by the acquisition interval and then by `6 m/s²`, and absolute angular rate divided by `2 rad/s`. The dot product is a correction in `m/s`. Add it to the current speed magnitude, limit the result to the `[0, 100] m/s` application range, and restore the measured sign. Zero speed passes through. Angular rate, channel presence, and gyro age pass through unchanged.

The first sample after process start passes through. A correction requires consecutive sequences, both channels present on both samples, a positive interval from 50 to 250 ms inclusive, and nonzero current speed. Any other sample passes through and becomes the new history seed if it has both channels. A missing channel or process restart clears usable history. Historical replay seeds the same state before live qualification. The application adapter checks the resulting values and the handoff independently of the model.

## Train, build, and identify

The bundled weights were fitted using 2,000 wheel/IMU ticks from NCLT `2012-01-15` beginning at zero-based wheel row 15000. The training tool matched 949 usable two-tick examples to the nearest mode-2 or better GPS speed-over-ground sample within 50 ms. GPS stays off the worker input. The fit minimizes mean squared correction error with a `0.01` L2 penalty on the three non-bias weights. The held-out episode is the existing 60-tick NCLT `2012-01-08` segment, also starting at wheel row 15000. Neither that session nor its GPS fixes enter the fit. GPS speed over ground is a proxy for absolute forward speed, and supplies no reference for sign or angular rate. [NCLT dataset](https://robots.engin.umich.edu/nclt/) · [Sensor fields in tables 4, 7 and 8](https://robots.engin.umich.edu/nclt/nclt.pdf)

Use `wheels.csv`, `ms25.csv` and `gps.csv` from the [training sensor archive](https://s3.us-east-2.amazonaws.com/nclt.perl.engin.umich.edu/sensor_data/2012-01-15_sen.tar.gz) and [held-out sensor archive](https://s3.us-east-2.amazonaws.com/nclt.perl.engin.umich.edu/sensor_data/2012-01-08_sen.tar.gz). The archive SHA-256 values are `c3297999002044e4998531c0f78736afb80fe5409e08f94a5597fe816cd92ed6` and `13a0d43bd41402a38bbedf7d59e4ebf37bb304f535fdae3e69828dac0f12414c`, respectively.

```sh
motion="$PWD/examples/ego_motion"
python3 "$motion/encode_trace.py" nclt "$training/wheels.csv" --imu "$training/ms25.csv" \
  --start 15000 --count 2000 > train.csv
python3 "$motion/encode_trace.py" nclt "$held_out/wheels.csv" --imu "$held_out/ms25.csv" \
  --start 15000 --count 60 > held-out.csv
python3 "$motion/model_artifact.py" train train.csv "$training/gps.csv" model.json
cmp model.json "$motion/nclt-wheel-model.json"
```

The training and held-out trace SHA-256 values are `4eee217d7485ec7656476e0f7e7bb8495e34ec569b2f7f41f8038d5f2f809a5e` and `a7d6cbfeb9da235de26a8164fce5778a713da405718db3fcc2bd8c720cf9df0a`. The stock model SHA-256 is `fb192dab585005c2c8009e9c266de00cd12380ba829ea30bd752ea28282e6c98`.

Configure the motion example with `MOTION_MODEL_FILE` to add the worker to the build and install. Python 3.9 or newer validates and embeds the exact model file during configuration. The default motion starter remains usable without a model. To cross-build, use the matching QNX toolchain and runtime as described in the [motion kit instructions](../field-comparison.md#build-a-target-kit).

```sh
cmake -S examples/ego_motion -B build-model -DCMAKE_BUILD_TYPE=Release \
  -DMOTION_MODEL_FILE="$motion/nclt-wheel-model.json"
cmake --build build-model --parallel 2
ctest --test-dir build-model -R '^motion-model-' --output-on-failure
cmake --install build-model --prefix "$PWD/model-kit"
```

Version 1 supports the `ego-motion-wheel-speed-v1` preprocessing ID and four finite coefficients. The generated manifest carries the full SHA-256 as both the reported artifact label and the worker's expected identity. The worker checks that identity before the wire handshake and `--model-info` emits the exact bytes bound into the binary. The executable and manifest are separately hashed when verifying a capture. There is no weight file lookup on startup or after restart. To substitute another model, export the new file and build another worker/manifest pair. An incompatible model format fails the export check. A manifest paired with different embedded bytes fails preflight with a model identity diagnostic.

## Run the held-out trial

Run this from the installed kit directory on the target. Use a new capture path under a writable parent. `--benchmark` measures warm-up and steady calls of the same estimator on a fixed synthetic timing workload, separately from replay quality and target IPC. The kit's preflight starts the receiver and checks both worker handshakes without feeding samples. The first real comparison launch replays history to warm the candidate state.

```sh
bin/motion-model --model-info > active-model.json
bin/motion-model --benchmark > model-benchmark.json
SHADOW_TRIAL_CHECK_WORKERS=1 SHADOW_COMPARISON_TIMING=1 sh share/shadowdeploy/run_comparison.sh \
  bin/shadow-application bin/shadow-receive-authority \
  share/shadowdeploy/ego_motion/profile-arrival-125.conf bin/motion-incumbent \
  bin/motion-model.manifest held-out.csv observed-model
```

Copy the complete capture, model benchmark, active model bytes, manifest, and their matching binaries to the analysis host. Keep the capture's `authority.receipts` beside `telemetry.jsonl`. The 125 ms arrival wait accommodates the recording cadence and preserves the original acquisitions. The 100 ms nominal period, 65 ms decision deadline, and 48.75 ms IPC freshness threshold still apply.

```sh
python3 host/model_evidence.py observed-model held-out.csv bin/motion-model bin/motion-model.manifest active-model.json
python3 host/comparison_report.py observed-model --json
python3 host/evaluate_nclt.py observed-model "$held_out/gps.csv"
```

`model_evidence.py` checks source time and motion packet identity against the supplied input and links staging events to the candidate's model hash. Its candidate reply latency includes IPC. The comparison report measures acquisition-to-receiver latency for the authoritative incumbent. The benchmark's isolated estimate cost excludes model-process launch, replay, IPC and receiver delivery.

Export a second model with `train ... --bias-shift-mps 3`, configure a separate build with that model, and repeat the same trace and profile. The added `3 m/s` intercept is an intentional regression. The comparison report identifies the replay rejection under the `2 m/s` forward-speed residual limit. If a regression is rejected during preparation, no live candidate outputs are available for paired accuracy. The incumbent's independently received outputs and the original timing remain part of the run.

For live shadow output, use the read-only mirror and independent receiver described in [the observation workflow](../field-comparison.md). Point the observation broker at the candidate manifest from the model kit and preserve the benchmark receiver's output with the acquisition records. This arrangement keeps the running application's operational output on its own path.

## macOS host observations

The release build ran on macOS 26.6.2 arm64 using POSIX pipe worker transport. Both runs matched all 60 original timestamps and packet bytes, used the profile above, and observed 11 empty nominal slots in the original acquisition cadence.

| Model | Comparison | Valid candidate observations | On-time incumbent receipts | Max decision latency | Max acquisition-to-receiver |
| --- | --- | ---: | ---: | ---: | ---: |
| Stock ridge fit | Eligible at 12 | 54/60 | 60/60 | 5.289 ms | 5.368 ms |
| +3 m/s intercept | `replay_application_output_rejected` | 0/60 | 60/60 | 5.317 ms | 5.415 ms |

Stock preparation started after sequence 5, replayed six historical and catch-up samples, and transferred the candidate after sequence 6. The 54 valid replies averaged 4.118 ms from input acquisition, with a maximum of 5.258 ms. The isolated benchmark used 1,000 warm-up calls in 8.250 µs and 1,000,000 steady calls at a mean of 7.929 ns per call in one optimized loop. These are host observations of distinct paths. For the replacement, one replayed sample passed during warm-up. The corrected next sample exceeded the speed contract and the broker rejected preparation after sequence 6.

The GPS evaluator matched 43 of the 60 inputs to distinct fixes, with a maximum match offset of 48.253 ms. Of those, 38 had valid observations from both workers. On the 38 matched pairs, speed MAE was 0.2375 m/s for the incumbent and 0.1766 m/s for the model. Speed RMSE was 0.2514 m/s and 0.1990 m/s, respectively. Angular-rate disagreement between the incumbent filter and the model's pass-through rate had an RMSE of 0.01454 rad/s over 54 pairs. These are results for one held-out episode. GPS describes ground-speed magnitude, and the angular-rate result describes agreement.

| Host artifact | SHA-256 |
| --- | --- |
| Stock worker | `2714fc2f1081969a991be23268a7664dedba44b9a7fded1b9b5d06833afe8190` |
| Stock manifest | `ad4d72ea4f29f92af47920484054064dc1dfe03da63291d7aa1b356fa814fe9c` |
| Regression model | `162423582826a00d089426aded6566801ef407e3fb1055f402bdaa9a65d5377a` |
| Regression worker | `6847ccd6eece01a4dcbb7f37fc43741e2728508e1bd2c521d637d84428e994c0` |
| Regression manifest | `ef3f28b253d9f6465c62392429bd4dec60f7f67637d147bcc757426e5b643e88` |

## GCP QNX guest observations

The first native campaign used source `7c9ea03`, the QNX SDP 8.0.6 Release build, and a QNX 8.0.0 x86pc guest under QEMU 8.2.2 TCG with two vCPUs and 1 GiB. It used the 125 ms arrival profile, 100 ms nominal period, 65 ms decision deadline and 48.75 ms IPC cutoff. The 60 held-out motion packets and GPS subset matched the pinned archive. The guest returned the exact embedded model bytes. A mismatched model identity prevented the worker handshake and comparison preflight returned 2.

| Trial | Verdict | On-time incumbent receipts | Max decision / acquisition-to-receiver |
| --- | --- | ---: | ---: |
| Stock first attempt | Incomplete, stale input at 6 | 5/5 acquired, 60 planned | 5.022 / 6.932 ms |
| Stock repeat | Eligible at 12, 54 valid model observations | 60/60 | 28.816 / 29.249 ms |
| +3 m/s intercept | Replay preparation rejected after sequence 6 | 60/60 | 7.096 / 9.750 ms |

The first attempt's sequence 6 producer write completed 1.244 ms after scheduled acquisition. The broker entered its receive wait at 234.854 ms and finished reading at 235.185 ms after scheduled acquisition. The frame exceeded the freshness cutoff. The repeat replayed six observations and the 54 valid candidate replies averaged 1.545 ms including IPC, with a 2.345 ms maximum. Independent recomputation matched all 54 speed corrections and the unchanged rate, presence and age bytes. The paired GPS RMSE was 0.2514 m/s for the incumbent and 0.1990 m/s for the model over 38 observations. Angular-rate disagreement was 0.01454 rad/s RMSE over 54 pairs. The substituted model supplied one valid replay reply before rejection and zero valid live candidate observations.

The isolated stock benchmark took 442.816 µs for 1,000 warm-up calls and averaged 105.936 ns per call for 1,000,000 steady calls. The replacement took 450.387 µs for warm-up and averaged 107.758 ns per steady call. These guest measurements describe the isolated synthetic estimator loop. The IPC and receipt measurements above use the held-out recordings. The capture archive SHA-256 is `c96d69e39d9240b7c02e67cb9cd058ef9498da3dfefa0eed7ca03fb989031b16`.

### Published runner and separate-sink replay

The guest revalidation used source `07e2440`, the same SDK, guest image and 125 ms arrival profile, and the guarded runner from #57. Each capture matched all 60 original packet bytes and timestamps and verified the incumbent as the sole authority. The earlier stale-input capture remains part of the record. A host driver import error in the repeat campaign stopped an attempt before guest boot and was corrected before the measured runs.

| Trial | Verdict | On-time incumbent receipts | Max acquisition-to-receiver |
| --- | --- | ---: | ---: |
| Stock, diagnostics enabled | Eligible at 12 | 60/60 | 7.592 ms |
| +3 m/s intercept | Replay preparation rejected after sequence 6 | 60/60 | 8.615 ms |
| Stock, diagnostics disabled | Eligible at 12 | 60/60 | 6.638 ms |
| Guest separate-sink bench replay | Eligible at 12 | 60/60 | 6.834 ms |

The independent calculation reproduced all 54 model outputs in each eligible run. During the diagnostic stock replay, the 54 valid replies averaged 1.680 ms with IPC and reached a maximum of 2.621 ms. The stock benchmark took 433.178 µs for 1,000 warm-up calls and averaged 107.140 ns per steady call. The replacement took 390.413 µs to warm up and averaged 106.970 ns per steady call. The worker and comparison preflight both returned 2 for a mismatched model hash before capture. Guest records again yielded the 38 paired GPS observations and the same speed and angular-rate metrics above.

The guest bench used a recorded-packet producer, an observation broker on a private FIFO and an independent receiver on a separate output FIFO. A macOS bench also used an open-ended observation broker, staged the stock candidate over stdin and recorded a clean operator stop after 60 independent receipts. These are controlled feeds of recorded samples. The Pi results in the [field evidence](../evidence/field-comparison.md) use the classical motion workers. The exact guest model revalidation archive SHA-256 is `6f4095be9144ec52752ca99fb9fdeeaf878ac56e4856fe8034da65a05db14d92`.

| Revalidated guest artifact | SHA-256 |
| --- | --- |
| Stock worker | `f6685e4f4d46b0624ec43e1f9e5d9653efd0611f2ae0e8d451c963c612259265` |
| Stock manifest | `c0668e9258a1a6ee6796d5edda0d0d49b30271d6467c75a79a47870d2fe3f1eb` |
| Regression worker | `25b73c34c8c11919c14a19ed5f6fe594151bf4a07a03413e0fb6734cce57bb5f` |
| Regression manifest | `e3d9c96c9a6d1dfcd1d95412df0b96ca0d37744804e00a4f0987452d3a55cebd` |

### Prestarted QNX staging

The final runtime revision `8c78d0a` used the same QNX guest, SDP, held-out input and 125 ms arrival profile with the prestarted staging executor. Both runs verified all 60 original packets and 60 on-time independent incumbent receipts. Stock replay completed after sequence 8 and qualified at sequence 14 with 52 valid candidate observations. Over the 36 GPS pairs in this run, speed RMSE was 0.2540 m/s for the incumbent and 0.1943 m/s for stock. The replacement failed preparation after sequence 7, and the report attributed the semantic rejection on sequence 8 to its model digest. A mismatched digest failed worker startup and preflight with exit 2.

Maximum acquisition-to-receiver latency was 7.829 ms with stock and 8.281 ms with the replacement. The archive SHA-256 is `f4e44858dd0a6cf3b19cc613621a5a54f235764f83f292808edb7171a6aeb092`. This revalidation covers the QNX guest staging integration.

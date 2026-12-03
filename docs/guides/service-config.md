# Service configuration

Start `shadow-demo --config PATH` to load a per-service profile at startup.
Each line contains one `key=value` pair. Spaces and tabs around keys and values
are allowed. Blank lines and lines beginning with `#` are ignored. Keys and
booleans are case-sensitive. Unknown or duplicate keys and invalid values
stop startup with exit status 2.

For application-defined numeric fields, choose an immediate, consecutive, or rolling-window trigger in YAML. Compile it on the host and pass the generated profile to the broker. The [pressure walkthrough](../application-contracts.md#run-the-pressure-policy-on-a-host) includes a complete run and the expected verdict.

For the built-in range service, omitted keys use the defaults below. The command-line flags in the table
override file values regardless of where `--config` appears. The effective
deadline must be shorter than the effective period.

| Key | Default | Accepted values | CLI override |
| --- | --- | --- | --- |
| `period_ms` | 20 | Integer from 1 to 1000 ms | `--period-ms` |
| `deadline_ms` | 10 | Integer from 1 to 999 ms | `--deadline-ms` |
| `qualification_samples` | 20 | Integer from 1 to 1000000 live samples | `--qualify` |
| `probation_samples` | 40 | Integer from 1 to 1000000 live samples | `--probation` |
| `residual_allowance_m` | 1.0 | Finite number from 0 to 1000 metres | |
| `residual_excess_samples` | 5 | Integer from 1 to 1000000 consecutive checked samples | |
| `residual_demo_lag` | true | `true` or `false` | |
| `deployment` | `single` | `single`, `observe`, `continuous` or `durable` | Continuous and durable modes require `--control-socket`. |
| `state_directory` | | Absolute directory path | Required for durable mode. See [durable setup](deployment-hook.md#launch-a-durable-service-with-separate-output-and-telemetry). |

The range demo compares the absolute difference between each worker's
estimated position and the input position, in metres. Input traces and the
live range adapter supply integer millimetres, so 25 mm is configured as
`residual_allowance_m=0.025`. With `residual_demo_lag=false`, this allowance is
the whole residual threshold. With `true`, the threshold also includes the
existing lag allowance for a filter with a smoothing coefficient of 0.25 and
an assumed motion bound of 2 m/s. It uses the longer of the nominal period
and the acquisition interval. It uses the nominal period alone when no
prior acquisition is available, and decays after a long interval. The
separate rollback continuity margin still uses the demo's motion bound.

A residual equal to the threshold passes and clears the streak. The Nth
consecutive checked sample above it fails with
`measurement_residual_exceeded`. This counts observations, so N samples can
span different amounts of wall-clock time when acquisition intervals vary.
Each worker's streak is independent. Background replay uses the same
settings and historical acquisition times, reports
`replay_measurement_residual_exceeded` on failure, and keeps separate
residual history from live qualification. The initial JSONL `meta` record
reports the effective timing, sample counts, and all three residual settings.

## Validate a profile with a short replay

With the host binaries built, use a six-sample trace to check how a 10 mm
absolute tolerance behaves with a two-sample streak.

```sh
cat > range-strict.conf <<'CONF'
period_ms=80
deadline_ms=50
residual_allowance_m=0.010
residual_excess_samples=2
residual_demo_lag=false
CONF
printf '%s\n' 1000 1020 1040 1060 1060 1060 > ramp-mm.txt
./build/shadow-demo --worker ./build/shadow-worker --config range-strict.conf \
  --scenario promote --sensor-trace ramp-mm.txt --samples 6 > range-check.jsonl
```

Expect status 3, `baseline_measurement_residual_exceeded` at sequence 3, and
two selected outputs in the summary. Set `residual_demo_lag=true` and repeat
to see all six outputs. A deadline failure is a separate outcome. Use a
representative acquisition trace and the service's actual timing budget when
validating a field profile. This procedure checks the broker's policy using
recorded or synthetic positions.

## Observe a candidate

Set `deployment=observe` to keep the incumbent as the sole output owner. Stage a candidate using a manifest or the stdin control channel. The broker emits `candidate_eligible` on qualification, continues checking the candidate and can reject it on a later sample. It writes the incumbent output before collecting the candidate result. The collection and shared CPU time can still affect the next input. Cancellation discards the current comparison. A subsequent stage starts a new qualification window.

The summary carries `comparison_verdict`. The host report checks independent receiver receipts and flags incomplete runs. The [vehicle and robot guide](../field-comparison.md) includes a live read-only integration and the measured replay commands.

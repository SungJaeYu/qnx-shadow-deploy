# Demonstration script

[Play the archived QNX guest demonstration](native-qnx-demo.mp4) or see [how to reproduce it](evaluator.md#archived-native-demo).

## Core message

"A process can be alive and still be wrong. ShadowDeploy tests a candidate on the same input stream before allowing it to supply output."

Use an actual QNX build and target recording for a competition submission claiming QNX execution. The current host workbench is a development demonstration. Keep the backend label visible.

## Three-minute sequence

| Time | Action | Explanation |
| --- | --- | --- |
| 0:00–0:20 | Show baseline-only operation, then attach the separate candidate | The baseline PID stays unchanged while recent inputs prepare candidate state |
| 0:20–0:55 | Show replay completion/live qualification, then run **Reject a unit conversion error** | The candidate is alive but returns the wrong scale; the baseline retains authority |
| 0:55–1:25 | Run **Reject a delayed response** | A bounded wait rejects a late candidate; show the observed missing-output count |
| 1:25–2:05 | Run **Promote, then recover from a crash** | Show qualification, boundary promotion and fallback to the current baseline sample |
| 2:05–2:35 | Show the native IPC source, target console and a recorded trace | Explain where QNX message passing and timeout behavior are used |
| 2:35–2:55 | Show limitations and next milestone | Fallback exists only during probation; target timing is measured under a declared workload |

The script should stay below three minutes. Use an English voiceover or English captions. Do not edit out a missing-output count or substitute simulated timing for measured target timing.

In the host workbench, **Attach a candidate to a running baseline** invokes the generated manifest after 20 inputs. The event list shows replay completion and subsequent live promotion; the downloaded JSONL includes replay counts and the last replayed sequence. For cancellation/retry use the stdin workflow in the README; the browser does not yet send live operator commands.

## Reproducible scenario outcomes

- `promote`: qualify, promote at the next sample, commit after probation, retire baseline.
- `reject-units`: reject a position outside the contract range.
- `reject-delay`: reject a response that exceeds its bounded IPC budget.
- `reject-nan`: reject a non-finite value.
- `reject-stale`: reject an incorrect sequence.
- `reject-protocol`: reject an incompatible message version.
- `reject-switch` adds 2.75 m to the candidate on the last qualifying sample and 5.5 m at promotion, producing a discontinuous switch on the built-in trajectory while keeping the candidate's individual steps within range.
- `semantic-bias` adds a 3 m candidate position bias starting on the sample after promotion.
- `semantic-freeze` holds the candidate position starting on the sample after promotion. A moving input trace can expose the freeze through the sustained residual check.
- `rollback`: candidate exits during probation; use a valid current baseline output.
- `baseline-failure`: stop rather than granting authority to an unqualified candidate.
- `no-fallback`: both versions fail during probation; stop output.
- `post-commit-failure`: candidate fails after standby retirement; stop output.

## Phase timing diagnostics

Add `--phase-timing` to a direct `shadow-demo` invocation to emit
`phase_timing` JSON Lines on stderr after the sample loop and stdout summary.
The broker reserves space for up to the first 4096 samples before the run
and leaves the stdout schema and configured deadlines unchanged. Match
records to stdout samples by sequence within the same invocation.

Timestamps are absolute monotonic nanoseconds. Each row records acquisition,
the IPC deadline, selection and the sample telemetry emission attempt.
`flush_start_ns` and `flush_end_ns` bracket the stdout write and flush in
default mode. With `--output-fd`, they bracket the telemetry emission step,
which can resume a pending row, drop a row, or skip the write when telemetry
is disabled.

`authority_write_start_ns` and `authority_write_end_ns` surround the
dedicated nonblocking pipe write call, which happens before telemetry
emission. `authority_write_outcome` is `accepted` for a complete write,
`accepted_late` when the recorded write end exceeds the decision deadline, or
`rejected` for an unsuccessful write attempt. All three fields are null
when the broker does not call write on the dedicated pipe, such as when
the pre-write deadline check suppresses the attempt, no output is selected,
or the dedicated pipe is disabled. Acceptance means the kernel accepted
the record into the pipe. Consumer receipt requires a separate observation.

During shadowing with `--output-fd`, the broker checks whether the candidate
exchange has finished as soon as the baseline exchange returns. If the
candidate is pending, the broker validates and publishes the current baseline
output first. The pending sample keeps earlier qualification credit and cannot
add credit or promote. Promotion requires a fresh, already available candidate.
The broker drains the same exchange against its existing IPC deadline before
it begins the next sample or retires the worker. It checks the drained result
for transport and estimate faults and rejects the candidate if validation fails.
If cancellation or output failure ends shadowing first, the candidate check
reports `drained_without_validation` and that sample does not count as a
qualification omission. Sample telemetry reports `shadow_qualification_omitted`
and the summary reports `shadow_qualification_omissions`. The candidate drain can still affect the
next acquisition, and the rule does not provide CPU isolation. Probation,
committed service and invocations without `--output-fd` keep their existing
worker collection rules.

Each participating worker has timestamps for IPC, receipt completion and
retirement if it occurs within that sample. A dispatched exchange records
submission, dispatch and the beginning and return of the broker's future get.
`promise_publish_start_ns` and `promise_publish_end_ns` bracket the dispatcher's
`set_value` call. The result can become ready anywhere within that interval,
and the broker can return from `get` before the dispatcher records the end.
The end is null if the trace emitter does not observe the recorded mark.
Either mark can be null if its clock read fails.
The marks alone cannot identify the broker's wakeup or runnable interval.
For a QNX sample with a single participating worker, the broker calls the same
native exchange on its own thread and records `direct_start_ns`. Submission,
dispatch, promise and future timestamps are null for this path. An absent worker is
represented by null. A pre-expiry timestamp identifies a deadline already
reached at the check before entering transport.

The direct call removes the dispatch wakeup before IPC and the future handoff
after IPC in the single-worker path. The
[sequence-one guest trace](evidence/qnx-qualification-follow-up.md#guest-scheduler-state-during-one-missed-decision)
observed 9.536 ms across three guest broker READY-to-RUNNING intervals.
Returning from native IPC still depends on scheduling the caller. Host vCPU
residency requires separate, time-correlated host evidence.

On QNX the IPC interval starts just before arming `TimerTimeout` and ends
just after `MsgSend` returns. The start is recorded only when `MsgSend`
is called. On the host the interval covers the pipe write and any read.
Since futures are collected in baseline-then-candidate order, an already
completed candidate can have a return timestamp later than its completion.
Retirement covers the explicit per-sample teardown. End-of-run cleanup and
staging replay are outside these records.

The extra clock reads can perturb short runs. Compare instrumented and
uninstrumented runs at the same workload and contract before attributing
timing failures to a phase.

At revision `16d134a`, a QNX x86-64 guest ran 180 requested baseline-only
inputs with a 20 ms period and the default 10 ms decision budget. The idle
run selected 180/180 without phase tracing. With tracing, input 31 reached
dispatch 9.618 ms after acquisition and reached the expiry check at 9.652 ms.
The 7.5 ms IPC cutoff had passed before `MsgSend`; the decision completed
at 11.536 ms. The preceding 30 IPC intervals ranged from 121 to 693 µs.
With two guest busy loops, both runs stopped on input 1 with one decision
miss and 179 unprocessed inputs. Distinguishing guest scheduling from host
vCPU descheduling requires a synchronized host observation.
[Recorded comparison](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/1#issuecomment-7185398101)

## Submission preparation

The intended category is **Developer Tooling & Host Tools**. Review the [official rules](https://qnx.devpost.com/rules) before submitting. Provide the public repository, open-source license, reproducible QNX build/run instructions, evidence of meaningful QNX use, and a public demonstration video. No submission has been made by creating this repository.

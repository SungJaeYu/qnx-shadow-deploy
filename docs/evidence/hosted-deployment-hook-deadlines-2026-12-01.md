# Hosted macOS deployment-hook deadline investigation

The generation-reservation and crash/rollback/retry fixtures reproduced both
historical hook outcomes under twelve concurrent copies of the real fixtures.
All eleven matching hook results were backed by a terminal broker sample, the
baseline and candidate checks, and a summary with one decision deadline miss.
The broker suppressed output on every missed sample. The original historical
jobs retained the hook result without a per-sample phase trace. The timing
records below describe the new reproductions.

## Historical audit

The fleet audit enumerated 168 macOS jobs across 160 runs created from
2026-11-29 22:00 UTC through 2026-11-30 20:50 UTC, including rerun attempts.
It inspected 66 relevant non-success job logs for the deployment-hook CTest
result, named unittest failures, and the newer structured commit diagnostics.
A separate older job search found one match before that window. These four
failure records show the same hook outcome, exit 6, and null active owner:

| Job | Source head | Generation | Fixture |
| --- | --- | ---: | --- |
| [141385037332](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46275286644/job/141385037332) | `1ce9788` | 2 | Reservation |
| [141522501559](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46319003402/job/141522501559) | `6a997f3` | 2 | Reservation |
| [141537242418](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46323617379/job/141537242418) | `f839073` | 3 | Crash, rollback, retry |
| [141537925098](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46323835040/job/141537925098) | `7c843d1` | 2 | Reservation |

The GitHub Actions artifacts API reported zero artifacts on all four runs.
The hook reason establishes that selection exceeded the decision deadline.
The old records contain no acquisition timestamp, worker subphases, or
broker summary for the affected sample.

## Hosted runs and controls

All arms ran on GitHub-hosted macOS 15 ARM64, image `20261123.0558.1`, macOS
15.8.2, and Xcode 16.4, with a Debug ASan/UBSan build. The generation-2
reservation fixture used a 50 ms period, a 40 ms decision budget, and a
4 s client wait. The generation-3 retry fixture used a 200 ms period, a 150 ms
decision budget, and an 8 s client wait for the valid retry. The corresponding
worker IPC deadlines were 30 ms and 112.5 ms after acquisition. The hook
assertions, probation, fixture inputs, and decision/IPC budgets were retained.

- [Original CTest prefix](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46551944839).
  Six independent jobs covered original PR merge checkouts `ff600af` and
  `ced2a11` and current main `ebbc86e`, each with the corresponding
  fixture instrumentation and an all-broker phase arm. All completed
  deployment-hook suites passed (6/6). The two historical original-instrumentation
  jobs had an earlier `live-range-input` failure. The current all-phase
  job had an earlier `resident-service` failure. CTest continued through
  `deployment-hook` in all three jobs.
- [One, three and six concurrent copies](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46553000965).
  The historical and current runners executed each case at fixed widths
  `1, 3, 6, 1`. Across 44 fixture invocations there were 43 passes and
  one historical reservation rejection during preparation at width six.
  Its hook returned exit 2 with `replay_deadline_exceeded` and baseline
  ownership. All 44 terminal summaries and all 1,923 live phase/sample
  pairs were retained. The longest target-generation live decisions were
  20.247 ms for generation 2 and 37.765 ms for generation 3.
- [Six and twelve concurrent copies](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46553426558).
  Each runner executed both strict cases at width six and at width twelve.
  Every invocation owned separate temporary broker logs, control socket, and
  worker processes. The specified load was the other fixture copies on
  a three-logical-CPU runner. Each case and width ran once per revision.

| Runtime | Target generation | Width 6 passed / exact / other | Width 12 passed / exact / other |
| --- | --- | ---: | ---: |
| Historical `ced2a11` | 2 | 6 / 0 / 0 | 0 / 5 / 7 |
| Historical `ced2a11` | 3 | 4 / 0 / 2 | 0 / 0 / 12 |
| Current `ebbc86e` | 2 | 6 / 0 / 0 | 0 / 2 / 10 |
| Current `ebbc86e` | 3 | 6 / 0 / 0 | 3 / 4 / 5 |

An exact match means the expected commit hook returned exit 6 with
`outcome=failed`, the expected generation, `reason=decision_deadline_exceeded`,
and `active_owner=null`. Other failures include no ready broker, replay
deadline rejection, validation or worker deadline expiry, an earlier
generation's stop, and client timeout. Multiple outcomes at width twelve share
one runner and workload per revision and must be interpreted together.

## Matching terminal samples

All time values are milliseconds relative to acquisition. The last two columns
show the first and last observed timing marks around the decision budget.
IPC is the adapter's combined pipe write/read interval. A future return mark
is when the broker observes the worker result. Exchange completion does not
record when the promise was set or when the broker became runnable.

| Runtime | Gen. | Trial | Seq. | Baseline / candidate check | Selected (budget) | Crossing interval | Interval (ms) |
| --- | ---: | ---: | ---: | --- | ---: | --- | ---: |
| Historical | 2 | 2 | 22 | ok / deadline_exceeded | 113.702 (40) | Candidate IPC | 5.011–112.027 |
| Historical | 2 | 5 | 19 | deadline_exceeded / deadline_exceeded | 78.046 (40) | Baseline and candidate IPC | 22.134–73.874 / 22.143–73.905 |
| Historical | 2 | 6 | 21 | deadline_exceeded / deadline_exceeded | 78.409 (40) | Baseline and candidate IPC | 22.128–73.895 / 22.136–73.922 |
| Historical | 2 | 8 | 18 | deadline_exceeded / not_running | 77.008 (40) | Baseline IPC | 22.146–73.837 |
| Historical | 2 | 12 | 20 | deadline_exceeded / not_running | 77.487 (40) | Baseline IPC | 22.142–73.870 |
| Current | 2 | 2 | 13 | deadline_exceeded / not_running | 63.185 (40) | Baseline completion to future return | 33.250–62.840 |
| Current | 2 | 3 | 12 | deadline_exceeded / not_running | 62.956 (40) | Baseline completion to future return | 33.237–62.879 |
| Current | 3 | 4 | 27 | deadline_exceeded / not_running | 158.775 (150) | Baseline IPC | 2.183–156.092 |
| Current | 3 | 5 | 28 | ok / not_running | 179.065 (150) | Baseline completion to future return | 25.372–178.999 |
| Current | 3 | 6 | 27 | deadline_exceeded / not_running | 159.049 (150) | Baseline IPC | 2.165–156.072 |
| Current | 3 | 10 | 28 | ok / not_running | 179.723 (150) | Baseline completion to future return | 25.297–179.705 |

In the two current generation-2 matches, the worker thread began dispatch
at 33.232–33.243 ms after acquisition, past the 30 ms IPC deadline. It recorded
pre-expiry and returned a timeout without starting IPC. The 40 ms decision
budget expired after that completion mark, while the broker still awaited
the future result. In the two generation-3 matches with an `ok` baseline, the
worker completed before the IPC deadline but the broker observed the result
after the 150 ms decision deadline. All six current matches involved one
active worker. Historical matches also crossed the budget in two-worker
shadowing and probation.

All eleven matching terminal samples had `publication_miss=true`,
`event=output_stopped`, and `source=none`. Their terminal summaries each
recorded exactly one decision deadline miss and one fewer selected output
than acquired samples. On the shared monotonic clock each matching sample
overlapped the acquisition-to-selection intervals of three to ten other
fixture brokers. Some matching samples had nearly identical absolute
acquisition-to-selection windows across separate broker processes.
The evidence localizes decision-budget overruns to observable intervals
under the tested contention. The trace measures elapsed wall time between
marks and does not identify which thread or process was runnable inside an
IPC interval. These observations do not estimate the failure rate for
ordinary CI or recover the missing timing of the original jobs.

The [per-match TSV](hosted-deployment-hook-deadline-matches-2026-12-01.tsv)
contains integer nanosecond offsets, both worker checks, and terminal
summary counts. A worker timing field of `NA` indicates a missing mark.
`acquired_ns` is the absolute monotonic timestamp within the artifact’s
runner. A listed peer trial has at least one acquisition-to-selection
interval that overlaps the terminal sample on that runner. Peer IDs are
local to the revision and case at width twelve. One peer is counted once
regardless of how many of its sample intervals overlap.

## State at the failing sample

All eleven exact hook failures name the generation of the final broker
sample. Reconstructing the state on entry from the preceding sample and
intervening deployment events gives seven warming, two shadowing, one
probation and one rejected. All six matches on `ebbc86e` had only the
baseline worker in the live decision path.

In the generation-3 retry on `ebbc86e`, trial 5, preparation had already
failed replay before acquisition of sample 28. The live baseline then
completed successfully at +25.372 ms. The broker observed the result at
+178.999 ms against a 150 ms decision budget. The hook reported the
subsequent output stop. The earlier replay rejection does not explain the
late observation of the live baseline.

Across the eleven matches, the time from the last observed worker future
return to output selection was 0.018–0.345 ms. Seven samples crossed their
decision deadline inside worker IPC. The nine affected worker exchanges
ended 43.572–82.027 ms after their IPC cutoff. Rounding a pipe polling
timeout up to the next millisecond cannot by itself account for that delay.
The other four samples crossed the decision deadline between baseline
completion and the broker observing the future. The captures lack the time
at which that future became ready. In four of the six `ebbc86e` cases, no
valid worker result was available. A bounded wait alone would not have
provided an output for those four samples.

## Reproduction

Use the workflow sources and uploaded artifacts linked above. For the
width-twelve run, check out harness commit `dbe8d24` separately from either
tested source checkout, then run from the tested source checkout:

```sh
python3 /path/to/harness/tools/issue_63_replay.py wrap all-phases
cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug -DSHADOW_SANITIZERS=ON
cmake --build build --parallel 2
python3 /path/to/harness/tools/issue_63_concurrency.py /path/to/results
```

The harness adds the existing `--phase-timing` option and preserves the
temporary fixture files after process cleanup. The run artifact contains the
per-case `results.jsonl`, each fixture's terminal broker sample, its worker
phase traces and summary, and runner provenance. The full-prefix
configuration is recorded at harness commit `5c68b4d`. The earlier width
sweep used harness commit `0dc6d89`. The exact width-twelve checkouts were
`ced2a11ba1d1c5baf5c8b89fc811fd2c4aa24f88` and
`ebbc86ea680233fe91e4836cb90c6b0f312fac7d`. The historical checkout is the
original PR merge of `7c843d1`. The current checkout includes unrelated
runtime and fixture changes, with the same decision and IPC budget semantics.

To rederive the table, download the two width-twelve job artifacts with
`gh run download 46553426558 -D width12`. For each `*-x12` attempt,
match the exit-6 hook response in `unittest.log` against the target
generation. Join `summary.json`'s terminal sample sequence to a matching
`phase_timing` row in `all-phases.log` or `broker.stderr`. Subtract
`acquired_ns` from each timing mark. The decision deadline is four thirds
of the IPC budget, where the latter equals `ipc_deadline_ns - acquired_ns`.
Peer intervals overlap if each starts before the other ends.

## Direct single-worker exchange experiment

A Darwin-only prototype at `2d93c6d` reused the existing direct exchange
when the broker had one live worker. With two live workers it still
dispatched concurrently and collected both futures. The same decision
and IPC budgets, hook assertions, and output policy applied. The prototype
removes a thread dispatch and promise handoff from single-worker live
exchange, while keeping the idle dispatch thread available. It does not
change how Darwin pipe polling or host scheduling behaves.

The [paired macOS sanitizer experiment](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46554200819)
used two independent `macos-15` runners. The first ran base `ebbc86e` then
direct `2d93c6d`. The second reversed that order. Each runner built both
sources independently, ran widths 1, 6, and 12 with the same fixtures and
all-broker phase tracing, then ran focused CTest suites. The harness and
artifact instructions are at `670ea16` on `investigation/63-darwin-direct`.
The artifact directories retain each arm's source SHA, runner provenance,
strict fixture result, and sample and phase records.

| Arm and target generation | Width 1 passed / exact / other | Width 6 passed / exact / other | Width 12 passed / exact / other | All terminal broker stops |
| --- | ---: | ---: | ---: | ---: |
| Base, gen. 2 | 2 / 0 / 0 | 10 / 1 / 1 | 0 / 3 / 21 | 26 |
| Direct, gen. 2 | 2 / 0 / 0 | 12 / 0 / 0 | 19 / 0 / 5 | 4 |
| Base, gen. 3 | 2 / 0 / 0 | 10 / 0 / 2 | 12 / 0 / 12 | 14 |
| Direct, gen. 3 | 2 / 0 / 0 | 10 / 1 / 1 | 10 / 1 / 13 | 14 |

| Arm and target generation | Stops before target generation | Stops in target generation |
| --- | --- | --- |
| Base, gen. 2 | 17 decision; 2 baseline | 5 decision; 2 baseline |
| Direct, gen. 2 | 2 decision | 2 decision after commit |
| Base, gen. 3 | 13 decision | 1 candidate |
| Direct, gen. 3 | 8 decision; 2 baseline; 1 no valid fallback | 2 decision; 1 candidate |

Here decision, baseline and candidate denote the corresponding
`*_deadline_exceeded` reason. A broker can stop after the tested hook has
already returned success. Two initially passing direct gen. 2 trials
stopped after commit during candidate-only direct exchange. Their selection
timestamps were 109.943 and 111.393 ms against a 40 ms decision deadline. Both IPC
exchanges began within 0.319 ms of acquisition and returned after 109 ms.

Both exact gen. 3 failures on the direct arm were in the existing
two-worker asynchronous path. Baseline and candidate both reported
`deadline_exceeded` against the 112.5 ms IPC budget. The decision deadline
of 150 ms fell between worker completion and broker observation, as shown
by these offsets from acquisition.

| Reverse runner trial | Seq. | Baseline / candidate completion (ms) | Baseline / candidate future return (ms) | Selection (ms) |
| --- | ---: | ---: | ---: | ---: |
| Width 6, attempt 3 | 51 | 146.088 / 146.116 | 159.777 / 159.784 | 159.794 |
| Width 12, attempt 8 | 27 | 138.563 / 138.588 | 165.173 / 165.177 | 165.266 |

The prototype passed local focused `staging`, `process-integration`,
`output-delivery`, and `deployment-hook` with Debug ASan/UBSan. Across
the hosted focused `staging`, `process-integration`, and `output-delivery`
checks, the base passed 5/6 and the direct arm passed 3/6. Both arms timed
out once in `staging` on the reverse-order runner. On the base-first runner
the direct arm also timed out in `staging` and stopped at 124.322 ms against
a 75 ms decision budget in the `nan` process-integration case. That case
did not record worker phase marks. The timing test independently
confirmed direct marks for the one-worker path and asynchronous marks
for the two-worker path in the local run.

A separate full local macOS Debug ASan/UBSan run passed 27/28 suites,
including `deployment-hook`. The `field-comparison` relocated-reference
case failed with exit 5 and `application_input_stale expected_sequence=16`.
That check runs at input admission before worker exchange for the sample.
The local run does not attribute why the input exceeded its age budget.

The trial demonstrates fewer generation-2 hook failures with direct
exchange under the tested load. The later output stops after successful
commits, the generation-3 results, and the hosted integration failures
do not establish a safe overall improvement. The prototype stays out of
the production branch.

## Post-commit observation and further hosted controls

The two positive generation fixtures exercise unsplit broker output. Two
generation-2 runs of the direct-worker prototype returned a successful hook
result and then stopped at the next sample. A generation-3 hook can also
commit before a later stop. The strict hook outcome, selected outputs after
commit, nominal slots, and physical delivery describe different events.

[PR #88](https://github.com/SungJaeYu/qnx-shadow-deploy/pull/88) checks the
commit sample and the next ten acquired samples. Each must have the expected
sequence, generation and candidate ownership, a selected value equal to the
candidate result, and a decision within the original budget. The original
refusal, rejection and rollback checks still run. The same oracle rejected
four archived post-commit stops, including the two generation-2 fixtures
previously counted as successful. Selected outputs in these fixtures have
no independent external receiver.

On the current source in the original twelve-way reproduction, all recorded
phase marks across four simultaneous outstanding broker decisions contain a
153.38 ms interval without a timestamp. That interval spans more than the
150 ms retry decision budget. These sparse broker and worker records alone
cannot establish what the OS ran in that interval.

The [Darwin thread QoS crossover](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46559234950)
compared baseline and `71cdda6` on two runners in opposite orders. Applying
user-initiated QoS to the broker, worker and dispatch threads changed strict
hook success at width twelve from 6/24 to 7/24 for generation 2 and from
1/24 to 23/24 for generation 3. At width six, generation 2 fell from 12/12
to 7/12 and generation 3 from 12/12 to 11/12. Two generation-2 candidate
runs stopped on a missed deadline after commit. Both arms passed all six
focused staging, process and output-delivery checks each. The per-generation
results do not support enabling this policy as a general remedy.

The [nonblocking pipe comparison](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46559479783)
measured baseline `cfc6140` and `b28a723` at widths 1, 6 and 12, with
and without phase tracing on two hosted runners. The prototype attempted
worker I/O before polling. At width twelve the generation-2 hook succeeded
in 30/48 baseline and 18/48 prototype trials. Only 11/48 prototype trials,
versus 30/48 baseline, also recorded a candidate output on time throughout
the ten-sample follow-up. For generation 3 the hook counts were 36/48 and
35/48, and the follow-up counts were 36/48 and 32/48, respectively.
These follow-up counts use recorded sequence, source, generation, phase,
output presence and decision latency. The experimental summaries did not
retain the candidate value for comparison with the selected value.
Nominal-grid gaps were counted separately. Even at width one, every observed
generation-2 follow-up window had a grid gap.

An independent process on the same runner requested 10 ms sleeps and
timestamped each wake using the runner's monotonic clock. During one
untraced baseline generation-3 cohort at width twelve it woke after
279.44 ms. In traced cohorts, witness delays exceeding 40 ms overlapped
acquisition-to-selection windows in up to nine broker processes. This is
evidence of timing variability outside the broker as well as within it.
The witness samples its own execution and cannot identify which thread the
kernel scheduled during a particular broker's delay.

The [cooperative pipe experiment](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46559605684)
tested `cd63cb6` on the same two strict fixture types. The Darwin broker
submitted both worker requests and polled their nonblocking pipes on the
broker thread in the unsplit path. On two runners in reverse arm order,
generation-2 hook successes at widths 1, 6 and 12 changed from 2/2, 12/12
and 17/24 to 1/2, 6/12 and 5/24. Generation-3 successes changed from 2/2,
10/12 and 8/24 to 2/2, 11/12 and 7/24. Fourteen exact generation-2
decision failures occurred on the prototype, including one at width one.
It passed all six focused checks, but did not improve the two deployment
cases together. Neither this design nor the nonblocking pipe and QoS
prototypes was adopted.

## Locating the deadline crossing

A [wall and thread CPU time capture](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46561599588)
measured 842 policy steps, 828 baseline reply decodes, and 517 candidate
reply decodes. None of these measured intervals spanned a decision deadline.
In one stopped sample the policy step took 10.522 ms of wall time and
0.274 ms of thread CPU time. That step began after the 40 ms deadline had
already passed and therefore cannot explain the crossing. These measurements
leave time spent waiting for a worker reply or for CPU dispatch unresolved.

A [Darwin scheduler trace](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46562316599)
recorded the broker and its workers at width twelve. Ten brokers in the
generation-2 fixture missed a decision before reaching generation 2. In
eight of those ten, a relevant runnable thread waited for CPU across the
decision deadline for every clock offset observed during calibration. In
one generation-1 sample (trial 1, sequence 9), the baseline dispatcher
waited 59.241 ms from wakeup to running. The broker selected at 107.069 ms
after acquisition against its 40 ms budget. These are pre-target failures.
Neither cohort produced the exact target-generation hook failure in this
capture. Both cohorts finished before the trace shutdown was canceled.
The artifact retained matched scheduler events and both clock calibrations,
but no normal tracer exit or final event-loss accounting.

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

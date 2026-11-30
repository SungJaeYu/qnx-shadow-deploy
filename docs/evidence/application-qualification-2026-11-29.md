# Application qualification campaign

The campaign covers the end-to-end application update path on macOS, QNX x86-64 under QEMU, and a physical Raspberry Pi 4. This interim report contains the host, QEMU campaign and recovery repeats, and Pi range and startup results. All inputs are synthetic. The physical runs exercise the AArch64 processor, QNX scheduler, native IPC and independent output path with an actuator-free receiver. QEMU exercises native QNX software in a virtual machine. Report timing separately by platform and run.

## Runtime and reproduction

The primary source is `a5a9d7d1b63d8e884cacbecdaaffb4a4a24f4db6`. It includes typed application contracts, the host functional test profile, and native QNX6 filesystem identification through the held state-lock descriptor. See the [case recipes](../qualification.md) for workload, launch profile, and fault schedules.

Build from a fresh, clean checkout at the chosen revision. Package the full kit and verify it on the target before collecting. Keep a matching symbol build if needed. Record any manual ELF overlay by its own digest and source description. Preserve the full build command, compiler, CMake flags, kit SHA-256 manifest, SDK/OS/BSP, host or guest architecture and resources, mount type, and scheduler settings in the artifact and environment files. Cycle the idle `budget` and loaded `loaded` cases as distinct captures. The load is a continuously runnable shell loop, checked alive immediately before and after the case. The collector sets no CPU affinity.

```sh
sh KIT/tools/qualification/run.sh CASE KIT/bin NEW_CAPTURE_DIR \
    "$(cat KIT/source.sha)" TARGET_ENVIRONMENT_FILE
python3 tools/qualification/summarize.py NEW_CAPTURE_DIR > CASE.summary.json
python3 tools/qualification/report.py PLATFORM SUMMARY_DIRECTORY \
    --provenance docs/evidence/application-qualification-provenance.tsv > PLATFORM.tsv
```

For the first command, use a fresh writable, executable mount with FIFO and local AF_UNIX support. The collector records the precise broker and producer argument arrays, rendered manifests, executable checksums and child statuses. The analysis output and its exit status are both part of the result. Retain first attempts, even if a later attempt succeeds.

The aggregate TSVs identify one row per capture and phase. The [provenance map](application-qualification-provenance.tsv) uses the first matching capture pattern for each platform. The declared runtime SHA is what the installed kit reported. Any broker override is identified by a separate binary SHA-256. Earlier macOS and QEMU summaries used verifier `027db5727a9e279117213ca0c1824c4c005930a8`. The overrun columns were reanalyzed with `4b441c4bdb12f188e73246b03a83464690cb4bb4`, preserving the earlier scenario and timing verdicts. The Pi fallback table uses the reviewed single-deployment analyzer output. `scenario_status` and `timing_status` apply to the entire capture and repeat on each live or restart row. Empty fields denote unavailable data. `planned`, `producer_acquired`, `producer_written`, `broker_accepted`, `selected`, `write_accepted` and `received` are independent stages. `missing_receipts` is scheduled inputs without an independent receipt, including intentional stop. A receipt timestamp is taken on target after the complete authority record is read. Equality with its deadline is on time. A receipt before deadline does not cover a later scheduled input rejected by the broker. Decision, accepted write-return and independent receipt distributions measure elapsed time from acquisition. Each uses nearest rank ceil(p*N), with matched and expected counts recorded separately. Observed maxima apply to these runs and conditions. Decision and accepted write-return overrun columns count only matched observations in that phase. A zero in a partially observed phase covers only the matched subset. An empty counter means the source summary lacks the counter or eligible timestamps. Rejected write returns have their own observation and overrun columns and are outside the accepted-write latency distribution. A late rejected return still fails the timing verdict. The broker terminal summary supplies `initial_unoccupied_slots` and `skipped_nominal_slots`. These counters are unavailable if the terminal summary is absent. The producer cadence columns separately count adjacent acquisition intervals no longer than the configured period and acquisitions one full period or more beyond their planned release.

## Build identities

The host build used Apple Clang 21.0.0, CMake 4.3.3 and Debug mode. The QNX builds used SDP 8.0.6 in the `f5edc6e28985` tool image, with debug symbols. The Pi UART kit uses SDK `ntoaarch64-strip --strip-debug` on a copy and retains the full AArch64 kit separately.

| Platform or distribution | Build command | Verified artifact | SHA-256 |
| --- | --- | --- | --- |
| macOS arm64 | `cmake -S . -B BUILD -DCMAKE_BUILD_TYPE=Debug`, `cmake --build BUILD --parallel 3` | `kit-host/SHA256SUMS` | `6e6094aa71380edcaedb7650b4be4d7cbace387303f32462dd21c217359d2715` |
| QNX x86-64 | `bash tools/qnx_container.sh build` | `kit-x86_64.tar.gz` | `552e87f016d691509a10abf9e6697c4d4068cbace1f1877547c11ec0f072394c` |
| QNX AArch64 | `bash tools/qnx_container.sh board-build` | `kit-aarch64.tar.gz` | `623d5f46904add8ef7539fff9e40fc07c6ac44f3c40192d0a7f2559f38411851` |
| QNX AArch64 UART | AArch64 build plus debug-symbol stripping | `kit-aarch64-uart.tar.gz` | `7f78084f37a0762252d584665045efd29ac17844610de28782f152a2f4d9de93` |

The kits and original capture bundles are kept under local `artifacts/qualification-a5a9d7d/`. Only derived case results are tracked here. The clean repeat built both native architectures at `2f89b60f9203c0ac94b6a6f51b610b7c3543351b`, tree `55403bd6f04339349c2e02cd3d2f367f9ac9df66`. The separate AArch64 and x86-64 stripped archives have SHA-256 `f0f98bcb92269f19cd32a7b457b1cae050b356a8033f2080a1dfb6ca3732f858` and `8d47e4201f43492dbb24bd72c6fb3661637a7ea13b2f05239752b00892e3b614`, respectively. The x86-64 kit was executed in the clean native repeat below. Additional AArch64 results are pending.

## Platform results

### macOS host SITL

The arm64 host ran macOS 26.6.2 (25G83), on an eight-CPU MacBookPro17,1 with 8 GiB memory and APFS. Host binaries use POSIX pipe transport and a native producer and receiver on the same monotonic clock. The normal workload uses 50 / 30 / 22.5 ms for period, decision/receipt deadline and IPC budget. Budget stress uses 20 / 10 / 7.5 ms. Before the timed matrix, the Debug host build passed all 22 CTest suites and `node --check web/app.js`. QEMU and Pi collection could run concurrently on the host, so the idle label means no collector-managed CPU loop.

The [macOS aggregate](application-qualification-macos.tsv) includes per-run decision, accepted write-return and independent receipt percentiles, coverage and identities. Its 21 original captures have a sorted 602-file SHA-256 manifest with digest `9fecb7161d91bd9c8cc25412d0b1286d560c2b3e59da7c026e2ec8c7d64a04df`. Broker terminal slot counts were zero in every captured terminal summary and unavailable for the killed interval and both telemetry saturation runs.

| Case | Independent receipts / scheduled | Observed disposition |
| --- | ---: | --- |
| Range | 65/65 | Range v2 committed. |
| Temperature | 65/65 in each of three runs | Configured °C contract and v2 authority verified. |
| Interlock | 65/65 | The structured contact truth table and v2 authority verified. |
| Rolling | 100/100 + 20/20 | Both generations committed, v2 stayed live as v3's incumbent, and a separate process restored v3 under a new run identity. |
| Crash and restart | 80/100 + 20/20 | Injected kill after sequence 80 and restored v3. The killed process lacks a terminal summary and phase records, so timing coverage is incomplete. |
| Rollback | 65/65 | Interlock v3 produced an invalid enum at sample 49. Valid v2 authority resumed on that sample. |
| Incompatible | 40/40 | Manifest contract mismatch rejected and all receipts remained with the initial incumbent. |
| Malformed | 20/40 | The producer put wire sequence 22 in slot 21. The broker rejected the record and emitted no later authority. |
| Delay | 65/65 | The candidate exceeded its deadline and had no authority. |
| Reader loss | 20/65 | The receiver closed after sample 20 and the next attempted authority write reported a disconnected reader. |
| Telemetry saturation | 512/512 in both runs | Each run recorded 505 telemetry drops and 512 receipt and decision observations. Timing qualification remains incomplete because the collector did not recover the terminal broker summary. |
| Loaded nominal | 100/100 | One runnable loop was alive at the start and end. All planned outputs arrived. |
| Idle 20/10 | 2/100 in each of three runs | Stale input stopped the broker in each run. |
| Loaded 20/10 | 1/100, 3/100, 2/100 | Stale input stopped all three runs with one runnable loop. |

No observed receipt in this matrix arrived after its advertised deadline. The six 20/10 runs failed the independent full-workload check because the broker rejected input at the 7.5 ms IPC age cutoff.

#### macOS repeat from clean integrated tree 9c439ba

The [integrated macOS aggregate](application-qualification-macos-9c439ba.tsv) covers seven stock temperature captures from a separate clean Debug build at `9c439ba8c9835a42c4890b7fd4b6f8096cbff6d7`, which includes the PR43 readiness change. It used the same MacBookPro17,1, macOS 26.6.2 (25G83), APFS and POSIX pipes, with the default scheduler and no pinned affinity. Idle and loaded captures alternated. The loaded collector added one runnable shell loop. Concurrent host activity was permitted, and QEMU was stopped. The kit's `SHA256SUMS` digest is `af5dc8006383df98334cdd61be2cfb1e53d05fbef3ffe95376ce65583ef69ceb`. The 66,236-byte capture archive `macos-9c439ba-cadence.tgz` matched SHA-256 `946bcb783173d45820d820cfc72ceed9a61658a4d76863c6ac2a4fd1f6c17236`. [Exact integrated source](https://github.com/SungJaeYu/qnx-shadow-deploy/commit/9c439ba8c9835a42c4890b7fd4b6f8096cbff6d7), [merged PR43](https://github.com/SungJaeYu/qnx-shadow-deploy/pull/43).

| Period / deadline / IPC (ms) | Case | Independent receipts / scheduled | Observed disposition |
| --- | --- | ---: | --- |
| 50 / 30 / 22.5 | Temperature | 65/65 | Temperature v2 committed. |
| 20 / 10 / 7.5 | Idle temperature | 14/100, 5/100, 2/100 | Each trial stopped on `application_input_stale`. |
| 20 / 10 / 7.5 | Loaded temperature | 17/100, 10/100, 2/100 | Each trial stopped on `application_input_stale`. |

All 115 observed independent receipts arrived within their advertised deadlines. The nominal run's acquisition-to-receipt p50 / p95 / p99 / max was 0.587 / 11.382 / 14.571 / 14.571 ms. The TSV includes decision, accepted write-return and independent receipt percentiles and coverage for each capture. The six 20/10 trials failed the full workload check. These runs establish the stop reason and surviving output counts. They leave the cause of stale input unresolved. The separate #39 80/60 diagnostics use a different profile. [Scalar intake timing investigation](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/39).

### QNX x86-64 QEMU

QNX 8.0.0 x86-64 ran in a QEMU 11.1.3 TCG snapshot with two vCPUs, 1 GiB of guest RAM, a QNX6 data volume and standard launch. The [QEMU aggregate](application-qualification-qemu.tsv) contains 38 unique captures across 39 phases. Fourteen earlier exports duplicated captures in the base archive and are counted once. Across all captures, eight scenarios passed with complete timing, ten failed without an observed overrun in surviving timing records, and twenty failed with incomplete timing. All 1,174 receipts had a matched acquisition timestamp. The observed maxima were 22.698 ms to decision, 24.636 ms to accepted write return, and 24.493 ms to independent receipt. The receipt maximum came from the 30 ms saturation case. Among the 35 live phases with a terminal summary, eight recorded one initial unoccupied slot and one recorded one skipped nominal slot.

Use a unique output directory on the QNX6 volume. For example, `sh /data/kit-x86_64/tools/qualification/run.sh interlock /data/kit-x86_64/bin /data/interlock-01 "$(cat /data/kit-x86_64/source.sha)" /data/qualification-environment.txt` runs the structured interlock scenario. Substitute `range`, `reader-loss`, or another [case](../qualification.md) and export the complete capture directory. The historical readiness experiment used a collector sidecar in the same kit directory.

| Case | Observed disposition |
| --- | --- |
| Original interlock and incompatible manifest | 65/65 and 40/40 independent receipts. The valid interlock candidate reached authority. The incompatible manifest was rejected. |
| Original rollback | 65/65 independent receipts. v2 committed, then v3 control returned `broker_unreachable`. The intended rollback fault was unexercised. |
| Original and repeated 50/30 scalar | 21/65, 18/65, 19/65 and 18/65 independent receipts, with stale input termination. A B follow-up reached 20/65 before the same stop. |
| Original and repeated 20/10 | Zero receipts in the original and three repeated idle and loaded runs. Both B follow-ups also stopped on stale input before an authority receipt. |
| Range startup comparison | A produced 0/65. B started all five attempts and produced 65/65 in four. The remaining run stopped on stale input after 37/65. B released the producer on the first opening brace, then checked the complete metadata row. |
| B malformed input and reader loss | Both matched their expected prefixes of 20 independent receipts, with the intended input rejection and reader disconnect. |
| B candidate delay | Candidate rejected during replay with `replay_deadline_exceeded`. The live workload later stopped on stale range input after 21/65 receipts, so the overall scenario failed. |
| B telemetry saturation | 343 recorded telemetry drops and 407/512 independent receipts. Broker diagnostics reported `live_range_stale`. The terminal summary is unavailable. |
| Original rolling and crash | Both stopped before authority output on `state_qnx6_mount_options_unavailable`. |
| B rolling with legacy-state broker overlay | Live phase 100/100 and durable commits at 35 and 81. Restore stopped before any of 20 requested receipts with `state_invalid_descriptor`. |
| B crash with legacy-state broker overlay | Stopped stale after 20/100, before the requested kill. |

Collector A and all stock binaries came from the installed `a5a9d7d` kit. Collector B is the readiness-only experiment with SHA-256 `80f46d3a93ade5fb1695e182f51c0211633f63bcd5f95231db0d8f5e4e80ef97`. The two B overlay captures replace the broker ELF only, SHA-256 `e1e2da62da9615b1fd2ca6e6e3209d73b8e3eec1cd98813ee5da1789f98a6272`. That broker compiled with an older `deployment_state.cpp` matching the legacy state writer and lacking `shadow-state-4`. The observed rolling state was `shadow-state-2` with an empty mode. Both rows are marked mixed-source and carry no verdict on the merged tree. The following clean, immutable native repeat has separate provenance.

| QEMU capture archive | Bytes | SHA-256 |
| --- | ---: | --- |
| `qnx-a5a9-final.tar.gz` | 752899 | `f239f6b775baf43bdc5f0e3c22150f779cc6173ae399b8c03a42ba6349137277` |
| `qnx-range-ab.tar.gz` | 88914 | `6316c2c4c7db6a00294ccee26f7ac2ec2ef04cfe8f0d0528e8c9b505385ba1e3` |
| `qnx-b-followup.tar.gz` | 307929 | `a0f29a3f3be3513d943bb5df72e0eda0630cadaff39b66596a6170ec90ca776c` |

#### QEMU repeat from clean tree 2f89b60

The [clean QEMU aggregate](application-qualification-qemu-clean.tsv) records four captures from the full `2f89b60` kit, with no broker overlay. The platform used QNX 8.0.0 x86-64, QEMU TCG, two vCPUs and 1 GiB of guest memory. Standard workers processed synthetic temperature inputs. An independent receiver used the same target clock. The 146,029-byte export `qnx-2f89b60-combined.tar.gz` matched SHA-256 `3a436c01dcb60ed4597f3976e4e278f4f3c92a1d713173f7a8384e424cb106fd`.

| Period / deadline / IPC (ms) | Case | Observed disposition |
| --- | --- | --- |
| 50 / 30 / 22.5 | Rolling | Stopped on `application_input_stale` after 20 receipts. No first commit or restart. |
| 50 / 30 / 22.5 | Crash-restart | Accepted 21 inputs and produced 20 receipts. The baseline exceeded its worker deadline at 21. The planned broker kill was unreached. |
| 150 / 110 / 82.5 | Rolling | Durable commits at 28 and 56. The live broker produced 100/100 receipts, and a separate broker with a new run ID produced 20/20 after restart. Its first receipt carried `temperature-v3`, generation 2, as baseline authority. Decision, accepted write-return and receipt timing covered all 120 inputs across the two processes. |
| 150 / 110 / 82.5 | Crash-restart | Both commits completed, then the broker was killed at 80 and its old incumbent was observed absent. The live run produced 80 consecutive receipts. Decision timing was recovered from sample telemetry, with no live phase records or accepted write-return timing. Restart exited 2 on control socket bind with `Address already in use`, before any of 20 requested receipts. The endpoint owner is unresolved. |

The supplemental collector used a 120 s watchdog and the 150/110/82.5 ms workload. Ordinary restart provides functional recovery evidence under those conditions. It is separate from the failed stock 50/30 runs and the failed post-kill restart. The surviving `shadow-state-4` descriptor named v3 after the kill. Restart produced no authority output.

#### QEMU same-path crash recovery from clean tree 5971191

The [QEMU recovery aggregate](application-qualification-qemu-recovery.tsv) contains one crash-restart case from the archived repeat at `5971191fef3bd7e5f2912309954b0d03dadde93e`. It ran QNX 8.0.0 x86-64 under QEMU TCG with two vCPUs, 1 GiB of guest memory, QNX6 storage and synthetic temperature inputs. The supplemental functional profile used a 250 ms period, a 180 ms decision and receipt deadline, a 135 ms IPC budget and a 120 s watchdog. The 840,025-byte export `qnx-5971191-socket-restart.tar.gz` matched SHA-256 `87be0c952a017b13ec4a65820465757b45e714c246e37835d462d96e4915caec`. The embedded x86-64 kit matched SHA-256 `cfe677babeceef60d7be7ec70b6d62194fb6e394f3cb745050699c9ec66a808e`. Its broker matched SHA-256 `416473bf9987ead2ca4c278fa4207ec62601254635dfea44bc08f869c2df2d7b`. The collector added socket probes and a restart current-state query.

| Phase | Acquired / written | Accepted / received | Observed disposition |
| --- | ---: | ---: | --- |
| Live through injected kill | 81/80 | Unavailable / 80 | One broker durably committed v2 at sample 28 and v3 at 56. The collector observed sample 80, sent SIGKILL and recorded exit 137. Independent receipts covered sequences 1–80, and the cleanup check found the recorded incumbent worker absent. |
| Restart at the same private control pathname | 20/20 | 20/20 | A broker with a new run ID bound the original pathname. Its current-state query reported the pinned v3 object from the durable descriptor. All 20 independent receipts carried baseline authority from `temperature-v3`, generation 2, starting at the first output. Broker, producer, receiver and telemetry processes exited zero. |

After the kill, the observation-only probe found a socket with the expected owner, acquired the regular-file lease and matched the 16-byte device/inode record. Its connection attempt returned `ENOENT` and it recorded no unlink attempt. The live probe ran before bind, so the small standalone fixture supplies the separate live-listener observation of a held lease and successful connect. The integrated repeat checked the recorded old incumbent only. A global process and descriptor leak audit is unavailable.

| Phase | Acquisition to | Matched / expected | p50 (ms) | p95 (ms) | p99 (ms) | Max (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Live | Decision | 80 / unavailable | 19.200 | 31.891 | 35.869 | 35.869 |
| Live | Accepted write return | 0 / unavailable | — | — | — | — |
| Live | Independent receipt | 80 / 80 | 20.430 | 32.927 | 37.131 | 37.131 |
| Restart | Decision | 20 / 20 | 24.236 | 34.046 | 35.822 | 35.822 |
| Restart | Accepted write return | 20 / 20 | 26.177 | 36.093 | 37.776 | 37.776 |
| Restart | Independent receipt | 20 / 20 | 25.727 | 35.965 | 37.808 | 37.808 |

All 100 observed receipts were on time. The killed broker left no terminal summary or phase records. Live decision timing came from sample telemetry. Live accepted, selected, accepted write-return, telemetry drop and slot counters remain unavailable. The restart recorded all 20 timing phases and zero telemetry drops. The reviewed analyzer returned scenario pass, timing incomplete and exit 77. This emulated run verifies same-path process recovery under the supplemental profile. Stock-budget timing and physical power-loss recovery remain open. The earlier QNX mount, stale input and same-path bind failures remain recorded above. [Native recovery evidence on #31](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/31#issuecomment-7257825665), [merged recovery fix in PR44](https://github.com/SungJaeYu/qnx-shadow-deploy/pull/44).

### QNX AArch64 Raspberry Pi 4

The first seven reviewed captures ran QNX 8.0.0 AArch64 on a physical 2 GB Raspberry Pi 4B using a volatile QNX6 RAM volume, native IPC, standard worker launch and default inherited scheduling and affinity. A separate native process independently timestamped each complete output on the target monotonic clock. The loaded arms recorded one runnable loop at start and end. The workload was synthetic range only. It did not exercise a physical sensor. The boot-image digest, BSP package version, and clock resolution are unavailable in these captures.

The [Pi range aggregate](application-qualification-pi4-fallback.tsv) records the case outcomes and all three latency distributions. The captures omitted `source.sha`. Their broker arguments and four on-target executable checksums matched the separately verified compact `a5a9d7d` UART kit listed above. The archive-to-kit identity is therefore recorded separately from a capture-declared revision. The fallback collector SHA-256 is `7a411fc259580d99c49a2fa04d5df2b1808c4d3bf676e9e540ef3d47f8012684`. The 200,182-byte export `issue5-q30-fallback-luna-02.tar.gz` matched SHA-256 `3f730422560e811fb47f5af56ccb0ee692d07b249fff063968ce15c694560444`. Its duplicate capture tree is counted once.

| Case | Acquired / written | Accepted / received | Receipt p99 / max (ms) | Observed disposition |
| --- | ---: | ---: | ---: | --- |
| Range | 65/65 | 65/65 | 1.459 / 1.459 | Synthetic range and independent receiver complete. |
| Candidate | 65/65 | 65/65 | 1.715 / 1.715 | Candidate preparation rejected for insufficient history. Healthy candidate unexercised. |
| Delay | 65/65 | 65/65 | 1.668 / 1.668 | Candidate preparation rejected for insufficient history. Delay fault unexercised. |
| Malformed | 22/21 | 20/20 | 1.488 / 1.488 | Sequence 22 in slot 21 rejected. Broker status 5, and all 20 accepted inputs produced a receipt. |
| Idle 20/10 | 100/100 | 100/100 | 1.479 / 1.493 | One attempt completed. |
| Loaded 20/10 | 100/100 | 100/100 | 1.461 / 1.466 | One attempt completed with one runnable loop. |
| Loaded 50/30 | 100/100 | 100/100 | 1.453 / 1.472 | One nominal-budget load attempt completed. |

All 515 accepted inputs produced consecutive independent receipts with the correct position and matching authority source. Decision, accepted write-return and receipt coverage were complete for those inputs. The captures show no observed overruns and no telemetry drops. The single-deployment authority schema records source without per-receipt artifact generation IDs.

The original candidate and delay recipes staged after sample 12 with a manifest requiring 16 replay samples. Both preparations failed with `insufficient_replay_history` after sample 13, and sample 14 recorded the rejection. The incumbent owned all 65 receipts in each run. No candidate IPC delay ran. In the other five cases the default scenario used the built-in candidate for samples 6–9 and returned to baseline at sample 10 with `worker_disconnected`. The malformed case passed its expected fault boundary, while the generic whole-workload verifier failed because processing halted before all 40 planned inputs.

Temperature, structured interlock, durable rolling, recovery and live external I/O remain separate from this fallback range matrix.

#### Pi 4 stock startup attempts from clean tree 5971191

The [stock Pi startup aggregate](application-qualification-pi4-stock-5971191.tsv) records 20 attempts on the physical 2 GB Raspberry Pi 4B running QNX 8.0.0 AArch64 with an AF_UNIX deployment-control socket, native QNX worker IPC using `MsgSend`, synthetic inputs and an independent on-target receiver configured. The captures do not establish a sample exchange over worker IPC. The AArch64 kit was built at `5971191fef3bd7e5f2912309954b0d03dadde93e`. The kit archive matched SHA-256 `7604189e5095d253701b8189664a4207a732eb1da8a54b7e680e24a2f7a25591`, and the `shadow-demo` ELF matched `98b0bd33248d49b357e0ca93e0ca67c70d250a1292e54db16cd0eda41555096e`. Per-case executable checksums and kit manifests matched the verified kit. The UART export `issue5-q30native-5971191.tar.gz` was 51,431 bytes, with matching target and host POSIX checksum `2565470248` and SHA-256 `3173a8b59f5ebad9c8efe2a9ad2b8ed3b6f012f0ae582c2fbda9042f629d2b11`. The reviewed summaries used analyzer `80e6b85da24c0763b46c953cbccdc76fe88b86fb`.

| Attempts | Cases | Broker first-input diagnostic |
| ---: | --- | --- |
| 5 | Range, malformed, delay, reader loss, saturation | `live_range_missing` |
| 6 | Temperature, interlock, rolling, crash-restart, rollback, incompatible | `application_input_timeout` |
| 9 | Idle 20/10, loaded 20/10, loaded 50/30 (three each) | `application_input_timeout` |

All 20 attempts had empty producer journals and telemetry streams, with no recorded sample, independent receipt, commit or restart. Broker acceptance, selection and accepted-write totals are unavailable because no terminal summary was captured. Each broker emitted a separate stderr diagnostic reporting two telemetry drops. These startup drops do not establish that the planned saturation fault ran. Later inspection found that `dd` was absent from the collector shell’s `PATH`, while the Toybox applet could read one byte when called by its full path. The collector invokes `dd` before signaling the producer to start. Empty receipt streams also leave authority identity unverified. Broker status 5 was captured for 19 attempts. The saturation attempt has no captured broker status. The table reports stop reasons from stderr. The aggregate derives its input outcome and IPC budget fields from structured records, which are unavailable here.

Every attempt returned analyzer exit 1 with scenario fail and timing incomplete. No acquisition-to-decision, write-return or receipt distribution is available, and none of the intended deployment or fault transitions was exercised. This archive is retained separately from the earlier seven range captures and any subsequent collector repeats. [Pi qualification issue](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/5).

#### Pi 4 matched collector recovery, November 30–December 1

The follow-up preserved the preceding stock startup failures. The operator
verified the AArch64 kit from clean revision
`5971191fef3bd7e5f2912309954b0d03dadde93e` on the physical QNX 8.0.0
Pi. The existing QNX6 volume at `/issue5-ram` was backed by `/dev/ram0`.
The board lacked the random devices, qcrypto configuration and socket service.
The operator staged the collector and licensed runtime in a fresh RAM
directory. Each transfer piece and the assembled archive passed a target
checksum check. The following SHA-256 values identify the host archives.

| Staged archive | Bytes | SHA-256 |
| --- | ---: | --- |
| `kit-5971191.tar.gz` | 365677 | `7604189e5095d253701b8189664a4207a732eb1da8a54b7e680e24a2f7a25591` |
| `io-sock-overlay.tar.gz` | 2504257 | `5c0343a3fa29827b7a9959badb4a719fa198838aa13ea0228e1e2d6eabd9d7f9` |
| `random-runtime-only.tar.gz` | 2059473 | `bd16222c37bb721e507a1ca31570b3b91a16740d241d3c12ee15113ec6ab6e3d` |

The original UART uploader mistook an echoed READY token for a receiver
acknowledgment. The replacement waited for a complete marker line and
verified each block before appending it. All three archives were reconstructed.

The next preflight stalled before the socket service started. An operator
helper had issued a bare `ln` with a top-level `exit 1` on failure. The
image supplied the Toybox applet but lacked the bare command. Its startup
script launched one serial shell without a respawning login service.
Subsequent UART traffic consisted of the previous telemetry forwarder's
terminal records. No command acknowledgment or post-failure process
snapshot was available to confirm the shell's exit. The board remained
powered to preserve RAM. This attempt collected no new performance samples.

The [December 1 physical repeat](application-qualification-pi4-2026-12-01.md) completed the 20-case stock matrix after the collector prerequisites were restored.

## Earlier evidence and open limits

The original `7be1db5084f6f352e634487748c6898546f94217` host captures are retained separately. At 50/30, an initial crash case stopped on stale input after 53 receipts; a failed saturation attempt retained 119 receipts and recorded 113 telemetry drops. The reviewed reruns captured 80 receipts before the injected kill, then 20 after restart, and 512/512 independent receipts while telemetry dropped by 503 records. The three idle and three loaded 20/10 runs each stopped on stale input after two to four receipts. Those are earlier-runtime measurements.

Early QNX collection encountered shell argument expansion under nounset, which stopped the collector before broker startup. A later durable launch reached the broker and failed when the QNX6 filesystem query used a directory-only descriptor. The final native build queries the held regular-file lock and checks that it belongs to the same volume. Both earlier attempts remain separate from measurements at the final source. [Collector portability change](https://github.com/SungJaeYu/qnx-shadow-deploy/commit/fe3e12655b197809d7cbb569df71023f1db030d7), [filesystem query fix](https://github.com/SungJaeYu/qnx-shadow-deploy/commit/1bc3cbdb417411180b47fad3c16fef9ad23875b6).

The macOS campaign captures in this report used the `a5a9d7d1b63d8e884cacbecdaaffb4a4a24f4db6` release wait. In the separate #39 diagnostic comparison, that wait stopped on stale sample 3 in all three instrumented 20/10 runs. The record was already queued and was 7.824–14.918 ms old by broker wake. An experimental eager wait delivered 100/100 in three 20/10 runs and admitted acquisition and publication gaps below the original nominal admission interval. Both variants completed 100/100 at 80/60 locally. [Scalar intake timing investigation](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/39).

PR43 merged at `2815eced6ab4c6ff230bb1be0d2577206590bc0f`. It adds a guarded, macOS-only readiness hint for application input and keeps the not-before release boundary and existing QNX budgets. The hosted verification used broker source `5fd9efd958778deb2b71442080fefaa6c602a283` with observer-only validation at `46b95568c23e430883e8b77cf433d2d9825d33e1`. Three runs completed 151/151. The fourth stopped on an input timeout after eight valid receipts. No stale input rejection was captured. Both final local runs delivered 151/151. This verification is separate from the earlier `a5a9d7d` campaign. The hosted application contract test uses its explicit functional fixture budget. [Merged PR43](https://github.com/SungJaeYu/qnx-shadow-deploy/pull/43), [hosted verification](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/39#issuecomment-7257446068).

Physical cable handling, VL53L0X sensor input, and power-loss recovery are separate gates. A broker restart on a RAM-backed filesystem establishes pinned state restoration across process lifetimes. Existing SEND/REPLY kernel-boundary evidence remains in the [native cancellation report](qnx-native-cancel-2026-11-26.md).

## Hosted application input diagnosis

Issue #47 tracks two independent macOS sanitizer failures on PR #46 head `3828c77`. In the 140/125 ms temperature fixture, the broker stopped with `application_input_timeout` after at least four samples and the deployment hook returned 6. In the same-head PR job, the interlock producer reported a broken pipe after the incompatible-candidate check. The separate 500/480 ms readiness fixture rejected queued frame 2 with `application_input_stale` after one authority receipt. Its synthetic age at release was 250 ms against a 360 ms IPC cutoff. Admission at least 110 ms after release is consistent with that rejection. The original jobs do not identify which producer or broker interval consumed the margin. [Push job](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46278206277/job/141394170581) · [PR job](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46278238107/job/141394270382) · [Issue record](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/47)

On PR #60 head `04d5e18`, two subsequent macOS attempts reproduced the application timeout and a broken writer in the fragmented range fixture. These observations are separate from the 151.368 ms producer late wake measured in a recorded-motion replay. [First attempt](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46320080782/job/141525913320) · [Second attempt](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46320080782/job/141528623372) · [Recorded replay](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46319333496/job/141523545881)

The host fixtures now retain a shared monotonic timeline on failure. Compare the producer's scheduled wake, acquisition, write return and write status with the broker's scheduled release, read start, input cutoff, full-frame read, admission age check and receive return. A null full-frame timestamp means the fixture did not observe a completed frame at the transport boundary. An early frame with a successful producer write can still fail admission after release when its age reaches the IPC cutoff. The fixtures preserve the original statuses, assertions and timing limits. A local injected stale frame exercises the trace and confirms exit 5 with zero authority outputs.


### Matched hosted fixtures with timing diagnostics

A dedicated macOS 15.8.2 arm64 runner used Xcode 16.4 and Debug ASan/UBSan at experiment revision `b1e4b7838513824bea37f6f17836d051efed5277`. It kept the original periods, deadlines, and assertions. The [job and downloadable artifact](https://github.com/SungJaeYu/qnx-shadow-deploy/actions/runs/46425440185/job/141871064064) retain the individual logs, statuses, and environment. Each case stopped at its first matching failure or after eight attempts.

| Case | Attempts through first matching failure | Observed boundary |
| --- | --- | --- |
| Incompatible scalar input, 140 ms period and 125 ms decision deadline | 1 passed, 1 input timeout | Sequence 19 producer wake was 147.883 ms late relative to its own schedule and 7.063 ms after the broker's receive deadline. The broker returned 2.047 ms after that deadline without a completed frame. The late write returned 7.186 ms after the deadline. A later write hit a broken pipe. The broker exited 5 and the receiver retained 18 prior outputs. |
| Buffered early frame, 500 ms period and 480 ms decision deadline | 5 passed, 1 stale input | Both write fragments completed 249.957 ms before the sequence 2 release. The broker started receiving 144.290 ms after release. Frame completion and admission took a further 0.247 ms. Age at admission was 394.537 ms, above the unchanged 360 ms cutoff. The broker exited 5 and the receiver retained one prior output. |

The first repeat identifies late producer availability for the captured sample. The second places the elapsed time before the broker's read. The trace does not distinguish waiting, scheduling, and preceding broker work within that interval. These repeats explain the measured failures under the original fixture conditions. The earlier uninstrumented job intervals remain unknown. A separate local macOS Debug ASan/UBSan check passed both application fixtures. The contemporaneous #63 hook cases each passed eight hosted repeats and remain unattributed. This evidence applies to the hosted tests. Broker wait periods and freshness limits stay unchanged.

# Raspberry Pi 4B stock qualification, 2026-12-01

The Pi ran the stock AArch64 qualification kit from `5971191fef3bd7e5f2912309954b0d03dadde93e` on QNX 8.0.0. All 20 case evaluations passed the scenario checks. Across 22 live and restart phases, the independent receiver recorded 2,037 payload-correct outputs for 2,122 planned inputs. Every received output arrived within its advertised deadline. The 85 planned inputs without receipts occurred in three deliberate fault cases. The crash-restart and saturation cases have incomplete timing evidence.

## Physical case results

| Case | Independent receipts / planned | Observed outcome |
| --- | ---: | --- |
| Range, temperature, interlock | 65/65 each | Each v2 committed and all payloads passed the profile oracle. |
| Rolling | 100/100 live, 20/20 restart | Both durable commits completed. The restarted broker restored v3. |
| Crash-restart | 80/100 live, 20/20 restart | The injected kill stopped the live broker after 80 receipts. The restart restored v3. Live write-return phases and terminal counters are unavailable. The live receiver verdict is inconclusive. |
| Rollback | 65/65 | The invalid v3 application output triggered rollback after the v2 commit. |
| Incompatible | 40/40 | The broker rejected the incompatible manifest and maintained incumbent authority. |
| Malformed | 20/40 | A sequence error stopped acceptance at input 21. |
| Delay | 65/65 | The candidate exceeded its deadline and the incumbent retained authority. |
| Reader loss | 20/65 | The reader closed after sample 20. The next write reported a disconnected reader and the broker exited with status 4. |
| Saturation | 512/512 | The broker reported 447 telemetry drops. All phase and receipt timestamps were recovered, but terminal slot counters were unavailable. |
| Idle 20/10 ms | 100/100 in each of three runs | Highest acquisition-to-decision was 3.013241 ms and highest acquisition-to-receipt was 3.125945 ms. |
| Loaded 20/10 ms | 100/100 in each of three runs | With one verified runnable loop, the corresponding maxima were 3.241167 ms and 3.353500 ms. |
| Loaded 50/30 ms | 100/100 in each of three runs | With one verified runnable loop, the corresponding maxima were 3.236278 ms and 3.352685 ms. |

Of the 85 planned inputs without receipts:

- **Crash-restart, 20.** The producer acquired 81 of 100 and wrote 80. All 80 reached the independent receiver. The killed broker supplied 80 decisions from sample telemetry and no write-start or write-return timestamps. The fresh process supplied all four timing measurements for each of its 20 outputs.
- **Malformed input, 20.** Of 40 planned inputs, the producer acquired 22 and wrote 21. The broker rejected the malformed 21st submission. All 20 accepted inputs produced independent receipts.
- **Reader loss, 45.** Of 65 planned inputs, the producer acquired 22 and wrote 21. The broker selected 21 outputs. The receiver accepted the first 20 and the broker's 21st write failed after the reader closed.

The saturation run supplied 512 matched decisions, write starts, accepted write returns and independent receipts. The performance cohorts used the collector's standard plans: three idle budget runs, three single-loop budget runs and three single-loop nominal runs, totaling 900/900 planned receipts across the nine runs.

Both broker slot counters were zero in each of the 20 phases with a terminal summary. Initial unoccupied slots and skipped nominal slots are unavailable for the killed live broker and the saturated run. The earlier 20 startup attempts produced no samples. This repeat used a fresh boot with the required collector tools and socket service available.

## Representative scalar temperature output

The temperature-v2 deployment committed, and the independent receiver verified all 65 outputs.

| Temperature phase | Matched | p50 (ms) | p95 (ms) | p99 (ms) | Maximum (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Decision to accepted authority write start | 65/65 | 0.072796 | 0.082259 | 0.087259 | 0.087259 |
| Acquisition to independent receipt | 65/65 | 2.064518 | 2.148519 | 3.217408 | 3.217408 |

The authority record carries scalar temperature in °C and its rate in °C/s. The decision-to-write-start interval includes JSON formatting, intervening broker work and scheduling. Its observed maximum was 0.29% of the 30 ms budget. The capture contains no isolated formatter timing.

The synthetic temperature producer used a 50 ms period, 30 ms decision and receipt deadline and 22.5 ms IPC budget. No collector-managed CPU load was active. The broker recorded zero initially unoccupied slots and zero skipped nominal slots. The receiver recorded zero missing or late outputs. The nearest-rank p99 for 65 observations is the maximum. These times describe the observed on-board workload.

The [per-case TSV](application-qualification-pi4-2026-12-01.tsv) includes capture hashes, release jitter, acquisition-to-decision, write and independent receipt distributions. Durations are milliseconds. Empty counters or percentiles indicate unavailable observations.

## Reproduction and provenance

The kit used QNX SDP 8.0.6, CMake Debug, sanitizers disabled and standard worker scheduling. The source tree was `8f7d9140e78fa73a9e99fb21491500d3bcf6060e`. The transfer kit contained stripped executables and had SHA-256 `7604189e5095d253701b8189664a4207a732eb1da8a54b7e680e24a2f7a25591`. The board used a 64 MiB QNX6 RAM volume and driverless io-sock with the matching random and crypto runtime. A 115200 8N1 FTDI link carried the operator commands and exported case archives. The producer, broker and independent authority receiver ran on the Pi.

Run the stock collector with the retained plan and environment as described in [qualification](../qualification.md). On the host, run `python3 tools/qualification/summarize.py CASE_DIRECTORY` at analyzer commit `225ab8b3e873b7ceb2c37d3ac175ba91696085ca`. The analyzer matches broker selection and authority-write timestamps by sequence and independently validates the receiver's monotonic timestamps and payload. The collector's POSIX checksum for this kit was `2183517575` over 12,342 bytes. The full export `q30d1a-matrix.tar.gz` has SHA-256 `b21675858cd5d6e451481b73f24454de8fcc539d77a89cc6d67de6856f72f44d`. The standalone temperature export has SHA-256 `bebad6f71fec8137ad37deb13a85401b9c6fbad7768b571253e8c72e2032721c`. Its live records are byte-identical to case 02 in the matrix and count once. Local exports are under `artifacts/physical-pi4-20261201/q30d1a/`. Temperature used `SHADOW_QUAL_SOURCE_TREE=5971191fef3bd7e5f2912309954b0d03dadde93e sh KIT/tools/qualification/run.sh temperature KIT/bin FRESH_OUTPUT 5971191fef3bd7e5f2912309954b0d03dadde93e ENVIRONMENT_FILE`, with the staged utility directory on PATH. The earlier [physical stock matrix and fallback](application-qualification-2026-11-29.md) used separate runs.

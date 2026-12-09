# Physical Pi 4B qualification, November 29, 2026

Copied from the [published result on issue #5](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/5#issuecomment-7251293048). Scope and limits: [evaluator notes](../evaluator.md#physical-qnx-qualification-example).

Tested ShadowDeploy at [6474d5a](https://github.com/SungJaeYu/qnx-shadow-deploy/commit/6474d5ac37184be57f47397c9bf540f253142050), using the QNX SDP 8.0.6 / BSP 837 Debug image (kernel identifies itself as QNX 8.0.0, AArch64). The board reported four Cortex-A72 cores at 1,500 MHz and 2 GiB RAM. These runs used a deterministic trace without the physical range sensor. All conditions kept the configured 20 ms period, 10 ms decision deadline and 7.5 ms IPC cutoff.

| Physical workload | Trials × inputs | On-time authority receipts | Decision misses / skipped slots | Telemetry drops | Decision p99 / max (ms) | Receipt p99 / max (ms) |
| --- | --- | ---: | --- | ---: | --- | --- |
| Idle | 5 × 10,000 | 50,000 | 0 / 0 | 0 | 0.098 / 0.202 | 0.250 / 0.348 |
| Two RR priority-5 CPU loops | 5 × 10,000 | 50,000 | 0 / 0 | 0 | 0.121 / 0.902 | 0.281 / 1.494 |
| 384 MiB memory holder | 5 × 10,000 | 50,000 | 0 / 0 | 0 | 0.099 / 0.235 | 0.258 / 0.393 |
| Five-second post-commit telemetry-reader pause | 5 × 10,000 | 50,000 | 0 / 0 | 860 | 0.098 / 0.227 | 0.248 / 0.388 |
| CPU, memory and reader pause | 5 × 10,000 | 50,000 | 0 / 0 | 860 | 0.121 / 1.026 | 0.281 / 1.517 |

The 25 brokers acquired, selected and delivered 250,000 of 250,000 requested inputs with zero early-stop remainder. The maximum observed gap between selected outputs was 21.454 ms. The timing percentiles and maxima in the table use the 248,280 samples with recorded acquisition telemetry. The ten deliberate reader-stall trials each dropped 172 telemetry records after commit and therefore fail the full-telemetry oracle. The independent authority receiver maintained every sequence. Monotonic receipt timestamps, the bounding nominal slots and zero skipped-slot count independently bounded the maximum acquisition-to-receipt latency for all 1,720 missing rows to 1.486 ms. These are observed trial results with a separate bound for the missing rows.

- Verified 500 cancellations and retirements followed by 25 successful commits. At 550 synchronized boundaries, the descriptor and process checks confirmed restoration after cancellation, stable baseline ownership until intended retirement, and expected peer replacement at commit. Channel snapshots were retained. Final snapshots showed no surviving owned processes.
- A separate late-attach run verified probation failure and current-sample baseline rollback at sequence 100, connection restoration, reattachment and commit at sequence 164. A separate run verified six consecutive replay rejections (three timeout, three stale), then committed generation 7 at sequence 121. Each delivered 640 of 640 on-time outputs with no skipped slots or decision misses.
- UART checksums, lengths, gzip integrity and archive SHA-256s were verified. Originals and offline rechecks were retained locally. The 25-archive SHA-256 manifest digest is `90ee33046e9fe1ad62269acb57725bfdc848cd3af03d8d64d2be4956c3672b12`. The SD image SHA-256 is `b97fa4f7b9b68872b804811be4677fd3768c79e08155b9e0cd68e1ca846f8123`.

Separate instrumented paused-reader and combined trials independently matched all 10,000 acquisition-derived absolute deadlines in each condition, including the telemetry gaps, with zero late receipts. Each clean trial retained 4,096 full phase records. The two initial diagnostic attempts exhausted the existing post-summary exit wait while writing phase records. The clean retries extended that post-run wait from about 2 to 60 seconds. The acquisition period and decision/IPC limits were unchanged. Original failures and successful retries were retained.

The prior QEMU campaign and its failures remain in the record. This closure is scoped to repeated deployment, rollback, cleanup and authority delivery under the declared physical workloads. The main matrix did not measure pure IPC duration, OS clock resolution, thermal and dynamic frequency state, or complete broker and worker scheduling and affinity metadata. Separate Pi SEND/REPLY fixture coverage, sensor and Ethernet qualification remain distinct in #8, #11 and #12.

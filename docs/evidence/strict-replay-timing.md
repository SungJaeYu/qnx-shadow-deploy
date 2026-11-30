# Strict QNX recorded-input timing

The strict profile kept all 60 original source packets and acquisition intervals, a 100 ms nominal period and input wait, a 65 ms decision deadline, and a 48.75 ms IPC freshness cutoff. The independent receiver verified incumbent authority on both recordings. The input hashes, physical observations and initial QNX/QEMU results are in the [field evidence](field-comparison.md).

## Stale input during staging

Two traced on-demand staging runs rejected sequence 6 as stale. The producer had already completed its write 144.873 ms before the car broker entered receive and 102.164 ms before the robot broker entered receive. The broker started receive 145.572 ms and 145.108 ms after its scheduled release, respectively. The broker had selected the preceding outputs in 1.423 ms and 1.857 ms. Both records include a stage request after sequence 5. These observations localize the delay to the broker side around the staging boundary. The recorded events do not bound the duration of the staging call itself.

In the paired GCP/QEMU matrix, the [prestarted staging executor](qnx-staging-executor-gcp-2026-11-30.md) ran all 18 combined attempts without a sequence 6 stale rejection. The same intervention still produced one traced strict robot timeout at sequence 27. The matrix used original source records on separate diagnostics-enabled and diagnostics-disabled guest boots.

## Complete frame after the arrival deadline

The NCLT source interval before sequence 27 was 199.573 ms. In the first paired GCP timeout, the producer entered its write 0.243 ms before expiry, returned 0.151 ms after expiry, and the broker completed reading 0.310 ms after expiry. In the later prestarted run, the producer woke 0.223 ms after expiry and the broker completed the frame 0.859 ms after expiry. The broker correctly rejected the complete late frame in both runs. In four traced prestarted runs the frame completed 0.163–0.588 ms before expiry and was accepted. These are guest timing observations. The physical Pi's retained sequence 27 timeout has no paired timing record.

# Strict QNX recorded-input timing

The strict profile kept all 60 original source packets and acquisition intervals, a 100 ms nominal period and input wait, a 65 ms decision deadline, and a 48.75 ms IPC freshness cutoff. The independent receiver verified incumbent authority on both recordings. The input hashes, physical observations and initial QNX/QEMU results are in the [field evidence](field-comparison.md).

## Stale input during staging

Two traced on-demand staging runs rejected sequence 6 as stale. The producer had already completed its write 144.873 ms before the car broker entered receive and 102.164 ms before the robot broker entered receive. The broker started receive 145.572 ms and 145.108 ms after its scheduled release, respectively. The broker had selected the preceding outputs in 1.423 ms and 1.857 ms. Both records include a stage request after sequence 5. These observations localize the delay to the broker side around the staging boundary. The recorded events do not bound the duration of the staging call itself. A separate on-demand KITTI kernel trace puts the broker in the REPLY state for about 113.105 ms before creation of the staging child thread. Receive started 120.773 ms after release and 119.874 ms after the producer returned from its write. Its prestarted comparator entered receive 9.631 ms after release. The trace class did not identify the service behind the delayed IPC reply.

In the paired GCP/QEMU matrix, the [prestarted staging executor](qnx-staging-executor-gcp-2026-11-30.md) ran all 18 combined attempts without a sequence 6 stale rejection. The same intervention still produced one traced strict robot timeout at sequence 27. The matrix used original source records on separate diagnostics-enabled and diagnostics-disabled guest boots.

## Complete frame after the arrival deadline

The NCLT source interval before sequence 27 was 199.573 ms. In the first paired GCP timeout, the producer entered its write 0.243 ms before expiry, returned 0.151 ms after expiry, and the broker completed reading 0.310 ms after expiry. In the later prestarted run, the producer woke 0.223 ms after expiry and the broker completed the frame 0.859 ms after expiry. The broker correctly rejected the complete late frame in both runs. In four traced prestarted runs the frame completed 0.163–0.588 ms before expiry and was accepted. These are guest timing observations. The physical Pi's retained sequence 27 timeout has no paired timing record.

## First absolute-wait experiment

An experimental revision, `27817d0`, combined absolute replay waits with shared cancellation semantics. The GCP/QEMU comparison held prestarted staging fixed. With diagnostics disabled, both the control and experiment completed 2 of 3 strict robot runs. With diagnostics enabled, the control completed 3 of 3 and the experiment completed 2 of 3. All three normal car cases and all three axis rejections completed in each group. During the experimental traced timeout, the scheduled acquisition was 1.441 ms before expiry, wake was 0.109 ms before expiry, write entry 0.088 ms before expiry, write return 0.348 ms after expiry, and frame completion 0.547 ms after expiry. The timing record covers the whole write wrapper, including assembly and FIFO transfer.

The diagnostics-disabled archive SHA-256 is `ea86c2a355c4294b304297287736bc377865b8df73962750beeeef6cc2a69a6d`. The diagnostics-enabled archive SHA-256 is `d0881943eab7b6f5af43411550d11e005d363de157abe7b243517edfc0fe71ec`.

## Thread-local timer experiment

A separate GCP/QEMU experiment compared a common absolute-wait control, `d58fafd`, with the same source plus a 50 µs QNX producer-thread timer tolerance, `5f51a5e`. Both arms included an experimental FIFO cancellation implementation. The strict NCLT case completed 4 of 6 control runs and 6 of 6 timer runs, with three runs of each arm per diagnostics setting. Both control failures were input timeouts at sequence 27. Every car run qualified and every axis run rejected at sequence 20. The independent incumbent receiver had an on-time receipt for every acquired input in both arms.

Among the three traced NCLT pairs, median target-to-producer-return delay fell from 0.712 to 0.448 ms and median frame-completion headroom increased from 0.067 to 0.412 ms. In a separate alternating timer-only check, median overshoot fell from 0.732 to 0.157 ms over 64 pairs. The guest allowed thread-local 50 µs tolerance with a 1 ms system tick. These observations establish measured slack for this guest and leave physical timing unmeasured.

The diagnostics-disabled archive SHA-256 is `2d3c1de1fe1e41606322d7acc07749dc996207dcdf97a816cfb05d245c43e246`. The diagnostics-enabled archive SHA-256 is `7cc5559ca72bfad20acecbfad85584283f394d14a88cbd8b36694aae7d451dca`.

## Absolute-wait comparison with legacy cancellation

The lean diagnostic revision `5c4f687` changed the recorded wait while retaining the legacy signal dispositions, FIFO writer, and shell cleanup. It used a one-second cancellation checkpoint, compared with 250 ms in `8049141`. Diagnostic modes were interleaved over two QNX guest boots against upstream `54edb21` using the strict original inputs. All car and axis outcomes matched expectations, and incumbent receipts were on time for every acquired record. The NCLT control completed 4 of 6 runs and the lean revision completed 3 of 6. Each failure timed out at sequence 27 after 26 acquired records. Three traced failures woke 0.023–0.182 ms before expiry and completed the frame 0.388–0.485 ms after expiry.

A separate scheduler trace placed the lean producer in READY 1.042 ms after its source target and RUNNING 1.075 ms after it. It entered the write 0.132 ms before expiry and waited in REPLY across expiry, from approximately 0.086 ms before to 0.104 ms after expiry. The trace class did not identify the IPC server. The wrapper returned at +0.291 ms and the complete frame arrived at +0.483 ms. Separate native SIGTERM controls preserved the legacy exit statuses and published only the first frame.

Archive SHA-256 digests are `5428eba65cf8888da74d3a2676f0d98333ab3da2a4a43c3a21f76245036926fb` and `dc5b88b5a7b0d3639bcce5948af0f42ac360e776feaa8e8b39604c1ee68f3c83`.

## Production source wait

On QNX, recorded replay requests a 50 µs timeout tolerance on the producer thread for the final absolute acquisition wait. The producer restores the previous thread tolerance before continuing and rechecks the monotonic target before emitting a record. When the timer facility or ability is unavailable, replay falls back to the ordinary absolute wait. Readiness polling and intermediate cancellation checks use their existing timing. The FIFO write, signal dispositions, wire format, recording timestamps, and broker deadlines are unchanged by the timer change. See the [QNX timer API](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.lib_ref/topic/t/timertimeout.html).

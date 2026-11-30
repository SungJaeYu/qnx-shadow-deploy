# Relocated motion trial kit evidence

The target command was `sh bin/compare.sh CAPTURE`. The installed reference contains 20 synthetic motion records at 100 ms intervals and uses a 65 ms decision deadline and 48.75 ms IPC freshness cutoff. The SHA-256 of `reference.csv` is `06f27e6826928e39eace3b3bcc1ffec2edeb47e53376e0f7442b7a0b70ea242b`. The independent receiver verified authority, sequence, payload and receive timing from its separate pipe.

## QNX x86-64 guest

The relocated kit came from `4edb557` and was cross-built with QNX `qcc` and `q++` using GCC 12.2.0 and `qnx8-x86_64.cmake`. The QEMU guest reported QNX 8.0.0 build `2026/10/30-09:10:05EDT` on the `x86pc` BSP. The kit ran from a directory with spaces in its name. The command returned 0, the candidate was eligible at sequence 12, and all 20 incumbent receipts arrived on time. The observed decision and acquisition-to-receiver maxima were 25.967 ms and 26.401 ms.

The same command returned 2 when the capture directory already existed. Its before and after checksums matched. A separate invocation returned 2 and named the missing `shadow-receive-authority` executable before starting a run.

| Artifact | SHA-256 |
| --- | --- |
| Transfer archive containing the kit | `9718ad35c92703b4cdeff13c734ac1bafd18544631f70c44efae3d94e311d49c` |
| Guest capture archive | `ed79d45be6b7c161cfc420503c902236c4067bc643c6a0305de09efa4d2b73a0` |
| Reference `authority.receipts` | `144a76e7ef80185533567d0c9ec80f579b8a5641842aa6be0987771343fd89b8` |
| Reference `telemetry.jsonl` | `2a013f49c351db27d5f50bea4221a5a7ffaf8a9385c175a23482aa7abf61c01f` |

## QNX Raspberry Pi 4B

The AArch64 kit came from the clean `1282997` tree and was cross-built with the QNX 8 AArch64 toolchain. The Pi reported QNX 8.0.0 and AArch64LE on the Raspberry Pi 4B BSP. The relocated kit and its capture used the board's writable `/issue5-ram` volume.

The stock kit first returned 2 with `Install missing target utility: rmdir`. A private volatile Toybox applet link supplied `rmdir`, and the board confirmed native `mkfifo`, `sleep` and FIFO redirections. The ordinary target command succeeded after the optional-argument guard from [#57](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/57) was applied to the copied runner. This guard keeps an unset optional timing argument out of the target command. The `set -eu` QNX shell probe confirmed the original expansion error and the corrected zero-argument behavior.

The candidate became eligible at sequence 12, and 14 of 20 acquisitions included candidate observations. All 20 independently received incumbent outputs were on time. There were zero late or missing receipts and no skipped nominal slots. The maximum decision latency was 1.123 ms and the maximum acquisition-to-receiver latency was 1.154 ms. The host verifier returned 0 for the capture.

| Artifact | SHA-256 |
| --- | --- |
| Transferred AArch64 kit | `441ca6ceb45ec4bc35e27e83e395bfee02964f58d25cb9182b7d8aa5cd2ff450` |
| Guarded target runner | `26bcddc092cb917d1c5d3b9a8793bf9b60e863323598982d850db4decc1f9397` |
| Physical capture archive | `f8f8fe782058cbcc4a3bba19efcd4b71309962cfce815c392cbbc1293345d85e` |
| Host reference report | `46d40cb533705f59195c2b72502939a3a1249023ae3baaae2475e099ae66176d` |
| Reference `authority.receipts` | `3aedc5302564f74cc77da1c93631833cab018eaed7195c9e846ef7a1bec54acf` |

## Current #56 host kit

The Release kit rebuilt at `0ee0643` ran from a relocated directory with spaces on macOS 26.6.2 Arm64. It used the same reference bytes and preflight wrapper as the guest and returned 0. The candidate became eligible at sequence 12 with 14 valid candidate observations. All 20 independently received incumbent outputs were on time, with zero late or missing receipts and zero skipped nominal slots. The maxima were 5.237 ms for the decision and 5.313 ms from acquisition to receipt. The preflight rejected both a missing receiver and a pre-existing capture directory with exit 2, and the existing receiver record was unchanged.

Revision `0ee0643` adds a bounded drain after broker failure and checks the `sleep` utility needed during that drain. The successful reference run uses the same installed relative paths, executable checks, FIFO handshakes and strict replay profile. The extra input timing and arrival controls in the later #57 kit are optional. The Pi reference run uses the strict profile without timing probes.

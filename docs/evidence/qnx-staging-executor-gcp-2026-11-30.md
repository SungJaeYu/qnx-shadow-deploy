# QNX staging executor A/B in GCP

A separate pre-change probe localized the stage-at-20 acquisition delay on the GCP QNX x86-64 guest. In the nine staged runs that reached sequence 21, broker wake to acquisition took a median 21.795 ms. The staging thread constructor accounted for 14.562 ms median wall time versus 1.286 ms median broker CPU time. Its longest wall interval was 46.364 ms. Child entry occurred a median 0.039 ms before the constructor returned. One probe-enabled staged run stopped at its first decision. The probe cannot separate guest and host scheduling contributions.

The final A/B compared uninstrumented Debug binaries at base `3dba78248660c552e2a21cfcea2ed94070d71990` and executor `6ad922adaf04b1ab7df13445da491550fba989d1`. Both used the side-by-side SDP 8.0.6 installation on the same post-Desktop GCP Ubuntu 24.04.5 host. The QNX guests ran QEMU 8.2.2 TCG with two vCPUs and 1 GiB RAM. The four snapshot boots ran base pairs 1–5, executor pairs 1–5, executor pairs 6–10, and base pairs 6–10. There was no added load, phase timing, or independent receiver. Each run requested 180 samples at 20 ms with a 10 ms decision deadline. The staged arm requested the bundled candidate after sequence 20.

| Observation | Base baseline | Executor baseline | Base staged | Executor staged |
| --- | ---: | ---: | ---: | ---: |
| Complete runs | 10/10 | 10/10 | 8/10 | 10/10 |
| Strict timing runs | 10/10 | 10/10 | 5/10 | 10/10 |
| Acquired and selected | 1800 / 1800 | 1800 / 1800 | 1442 / 1440 | 1800 / 1800 |
| Deadline misses | 0 | 0 | 2 | 0 |
| Skipped nominal slots | 0 | 0 | 3 | 0 |
| Median sequence 21 acquisition gap | 20.006 ms | 19.993 ms | 28.442 ms | 29.182 ms |
| Median sequence 21 acquisition to decision | 0.373 ms | 0.377 ms | 0.851 ms | 0.819 ms |
| Median launch to first acquisition | 126.024 ms | 138.916 ms | 138.557 ms | 134.179 ms |

The worst staged acquisition gap fell from 41.440 to 31.656 ms. Both maxima ended at sequence 21. The staged median increased by 0.740 ms. Staged medians in the two base boots were 28.290 and 40.970 ms, versus 29.151 and 29.212 ms in the executor boots. All three base skips occurred at sequence 21, and neither revision skipped slots at sequences 22–25. The two base decision misses occurred at sequence 1, before any staging request. Their lateness cannot be attributed to constructing the staging thread.

All 20 executor runs reported `staging_execution=prestarted`. Median prestart duration was 2.953 ms in the baseline arm and 2.878 ms in the staged arm. Launch-to-acquisition includes all startup work and the measurement sidecar write, which varies across trials. Every complete staged run promoted in sequences 46–48 and committed in sequences 85–87. All 40 broker and worker cleanup checks passed. The executor guest passed native `staging-tests`, including the closed-stdin regression.

An earlier post-Desktop A/B tested the initial executor revision `28febcbf9406e22d4b583771b194a56758df060e`. It completed 40 runs and recorded three sequence 21 skips on base and zero on the executor. The staged maximum gap fell from 47.216 to 30.909 ms and the median increased by 0.483 ms. That run is separate from the final A/B.

Both campaigns are retained on the GCP host under `~/qnx-shadow-deploy-validation/artifacts/gcp-stage21-fix-final-20261130-aARRfL` and `~/qnx-shadow-deploy-validation/artifacts/gcp-stage21-fix-20261130-XUINa8`. The final four guest exports passed CRC and SHA-256 checks on transfer. Per-run traces and the failed attempts remain in the archives. These are native QNX broker measurements under TCG. Independent delivery and Pi hardware timing were outside the experiment.

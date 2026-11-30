# QNX 8.0.6 baseline installation on GCP Ubuntu Server

On November 30, 2026, GCP hosted an x86-64 Ubuntu Server 24.04.5 LTS VM
(image build 20261125). QNX Software Center CLT reported
`2.0.4:v202501021438`. QSC logged the Conservative policy and an
`installBaseline` operation for `com.qnx.qnx800.patchset806` version
`8.0.6.00398T202611040724L`. The installation profile went from zero
installed units to 261 Equinox units. The release inventory counted 260
expected package IDs and 260 installed, with zero version differences.

QSC's installation integrity check exited 4. It reported one file listed
in both the Linux and Windows mkxfs packages,
`target/qnx/usr/include/sys/binary_config.h`. The installed file's SHA-512
matched both owners' manifests. The verification exit and duplicate
ownership are retained with the installation and compiler records.

Revision `3dba78248660c552e2a21cfcea2ed94070d71990` cross-built on the
VM and booted with QEMU TCG on two vCPUs and 1 GiB. The guest verifier
passed four native checks, eleven functional scenarios at a 100 ms
period and 75 ms deadline, and a live stage at 200/150 ms. The separate
20/10 ms run selected all 180 outputs and recorded ten skipped slots.
The verifier's default-trace structural pass includes that timing failure.

[QNX's release notes](https://qnx.com/developers/docs/relnotes8.0/com.qnx.doc.release_notes/topic/8.0.6_prod_release_notes/8.0.6_rn.html)
list Ubuntu **Desktop** 24.04/22.04, RHEL 9 and Windows 11 for the
development host. The measured host reports the Ubuntu Server image and
package. [Issue 10](https://github.com/SungJaeYu/qnx-shadow-deploy/issues/10)
therefore retains its listed-host installation requirement. These results
supply a reproducible Server baseline for the QNX guest timing trials.

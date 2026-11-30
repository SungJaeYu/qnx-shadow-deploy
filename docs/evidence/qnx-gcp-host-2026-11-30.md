# QNX 8.0.6 baseline installations on GCP Ubuntu 24.04

## Original Server installation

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
development host. The first installation used the original Server image. Its guest results
remain the baseline for the timing trials.

## Desktop installation on the same VM

The second trial installed the full Noble `ubuntu-desktop` package
(1.539.2) on the existing x86-64 Server image. The GNOME Shell
46.0 headless Wayland check passed. GDM 46.2 had no display device on
this VM. The package manager requested a restart. The SDK installation
and build used this boot. The VM retained its GCP kernel and original SDK.

QSC 2.0.4 used the cached release catalog to install a new Conservative
baseline in a separate directory. The installed profile matched all 260
release package IDs and versions for `8.0.6.00398T202611040724L`. The
file verifier again exited 4 on the shared mkxfs header. The clean Debug
build at `3dba78248660c552e2a21cfcea2ed94070d71990` produced 21 x86-64
ELF executables including the five original project executables.

The original compiler transcript and package inventory are retained in
`artifacts/gcp-desktop-sdk-20261130-RvvONJ/` on the validation checkout.

| Record | SHA-256 |
| --- | --- |
| Compiler transcript | `ad462728323afc48850ab05a345b36525a361d57a699a7a525536b8707ca0164` |
| Package inventory | `afeebeb0fdd6db6ffff3b154cdb8ce8147ec2ca65bd68903ebb3bd6852a3686d` |
| Generated IFS | `b2d8489f2d013c29e6dc6132dad40529699567adcf4c65ab1c203c202c07d966` |
| QEMU disk | `dfdf0e9892031c03fc829d13b592a0c526923d3eb8ff3d24be696fbd581af77b` |

The generated image booted under QEMU TCG with two vCPUs and 1 GiB.
Guest binary checksums matched the host build. The repository verifier
passed four native checks, eleven functional scenarios and a live stage
with 100 selected outputs. The final process snapshot verified cleanup.
The separate Server timing trial above retains its skipped-slot count.

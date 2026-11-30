# Application qualification campaign

Run the production service, native sample producer, and independent native authority receiver on one target. The receiver timestamps each complete record with the target monotonic clock. Generated inputs cover 10,250 mm range, a deterministic temperature triangle starting at 22.01 °C, and all four two-contact inputs for the native interlock. The interlock receiver is a file capture with no actuator attached. Use a fresh capture directory per case.

## Build and transfer

Build the reviewed checkout with the host CMake workflow. For QNX x86_64 use `bash tools/qnx_container.sh build`, and for QNX AArch64 use `bash tools/qnx_container.sh board-build`. Record the actual build command, compiler/SDK version, build mode, and any flags in `build-description.txt`. Use a fresh build directory and save the full Git SHA before configuring. Package from the same clean tracked checkout with that saved SHA.

```sh
tools/qualification/package.sh BUILD_DIR NEW_KIT_DIR "$build_source_sha" build-description.txt
(cd NEW_KIT_DIR && shasum -a 256 -c SHA256SUMS)
```

Use a native kit for the target architecture and OS. QNX binaries need the loader `ldqnx-64.so.2` and the matching SDK runtime libraries. Check dependencies with target `ldd` where available. Verify the kit hash after transfer and keep prior captures. The collector renders executable-absolute manifests on target.

The collector uses a POSIX `sh` and these external commands in `PATH`: `cat`, `cksum`, `cp`, `dd`, `dirname`, `grep`, `mkdir`, `mkfifo`, `mktemp`, `mv`, `rm`, `rmdir`, `sed`, `sleep`, and `uname`. The shell must provide `command`, `kill`, `pwd`, `read`, `test`, `trap`, and `wait`. An installed Toybox binary does not put all its applet names in `PATH`. An older Pi collector stopped before capture creation when `dirname` was absent. A later launch was missing `dd` from `PATH` and did not signal the producer to start. The current collector checks all listed commands before creating a capture or launching processes.

### Minimal QNX images

Choose an existing writable, executable volume that supports FIFOs and local AF_UNIX sockets. Keep the path short enough for the socket pathname. Use the guest's `/data` or a designated QNX6 RAM volume such as `/issue5-ram` on Pi. On the tested 2 GB Pi 4B boot, `/issue5-ram` began as a read-only mountpoint and `/dev/ram0` was absent. The operator started `/sbin/devb-ram ram capacity=1 blk ramdisk=64m,cache=512k,vnode=256`, verified the new device, formatted that new RAM device with `mkqnx6fs -q /dev/ram0`, and mounted it with `mount -t qnx6 /dev/ram0 /issue5-ram`. Only format a verified newly created RAM device. This setup wrote to RAM, and data needs export before reboot. [QNX RAM disk reference](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/d/devb-ram.html), [Power-Safe filesystem reference](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.user_guide/topic/fsystems_QNX6_filesystem.html).

On a minimal image with the necessary applets in `/usr/bin/toybox`, set up a private command directory on the RAM volume. Paste this block into the dedicated shell that will launch the collector. It reuses exact Toybox links and leaves conflicting paths in place. The shell adds the directory to `PATH` only after verifying the aliases and all required commands. If setup reports a conflict, choose an unused private directory before continuing.

```sh
qual_path=/issue5-ram/qual-tools
if (
    toybox=/usr/bin/toybox
    test -x "$toybox" && test ! -L "$qual_path" || exit 2
    if ! test -d "$qual_path"; then
        "$toybox" mkdir -m 700 "$qual_path" || exit 2
    fi
    applets="cat cksum cp dd dirname grep mkdir mkfifo mktemp mv rm rmdir sed sleep uname"
    for applet in $applets; do
        alias_path="$qual_path/$applet"
        if test -L "$alias_path" || test -e "$alias_path"; then
            test -L "$alias_path" &&
                test "$("$toybox" readlink "$alias_path")" = "$toybox" &&
                test -x "$alias_path" || exit 2
        elif ! command -v "$applet" >/dev/null 2>&1; then
            "$toybox" ln -sT "$toybox" "$alias_path" || exit 2
        fi
    done
    PATH="$qual_path:$PATH"
    export PATH
    for applet in $applets; do
        command -v "$applet" >/dev/null 2>&1 || exit 2
    done
); then
    case ":$PATH:" in
        *":$qual_path:"*) ;;
        *) PATH="$qual_path:$PATH" ;;
    esac
    export PATH
else
    printf '%s\n' 'Private collector command setup failed. Check the Toybox applets and private directory.' >&2
fi
```

The standard collector uses an AF_UNIX control socket for every case. If the QNX image lacks the socket service, use the matching licensed SDK components and their runtime dependencies. On the tested minimal Pi image, the operator staged the random service and its crypto dependencies on RAM, used a reversible configuration path to the staged `qcrypto.conf`, and started `random` with the overlay libraries in its `LD_LIBRARY_PATH`. Both random device paths appeared and an actual 32-byte read from `/dev/urandom` succeeded. The operator then started the staged `io-sock -o bootverbose` with the same libraries available. No Ethernet driver or network connection was used. This sequence confirmed `/dev/socket` appeared. Verify AF_UNIX bind and connect separately by checking a staged collector case reaches broker startup and receives a `shadowctl` result. The required services and files are already present on some images. [QNX random service](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/r/random.html), [QNX io-sock reference](https://qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/i/io-sock.html).

Prepare an environment file for hardware/model, QNX release and BSP or host release, VM resources if applicable, clock resolution if available, build/toolchain provenance, filesystem, load, scheduling and affinity. These cases use standard worker launch. The x86-only restricted launch profile cannot run the application examples.

```sh
kit=/data/qualification-kit
capture=/data/q-range-01
sh "$kit/tools/qualification/run.sh" range "$kit/bin" "$capture" \
    "$(cat "$kit/source.sha")" /data/qual-environment.txt
# Export the capture and analyze it on a host with Python.
python3 tools/qualification/summarize.py CAPTURE_DIR
```

Collector exit zero means child status files were captured. The analyzer reports scenario and timing separately. Its exits are 0 for a verified scenario with complete timing coverage and no observed overrun, 1 for verification failure or observed overrun, and 77 for incomplete timing, delivery, or fault-activation evidence. A run with incomplete phase traces can show a functional outcome and reports incomplete timing. Preserve the earliest failure or blocked capture.

## Cases

Replace `range` in the collector command with a case below. Normal settings are a 50 ms period, 30 ms decision and receipt budget, and 22.5 ms IPC budget. Replay uses four saved samples. The first stage request follows observed sample 12. Default live qualification takes five samples followed by eight probation samples.

| Case | Planned inputs | Expected proof |
| --- | ---: | --- |
| `range` | 65 | Legacy millimetre input and committed v2 authority. |
| `temperature` | 65 | Configured scalar contract, °C payload and committed v2 authority. |
| `interlock` | 65 | Truth-table enum and committed v2 authority. |
| `rolling` | 100 + 20 | Durable v2 and v3 commits, v2 PID retained as v3's incumbent, new broker restores pinned v3 after removing the original worker path and replacing its manifest. |
| `crash-restart` | 100 + 20 | Kill the test-owned broker at observed sample 80 after two commits. Observe old worker absence within two seconds and check 20 receipts from restored v3 under a new run ID. |
| `rollback` | 65 | Stage v3 after observed sample 42. Its invalid enum begins at 49. Require v3 probation authority and valid v2 fallback from 49. Qualification is three samples and probation is ten. |
| `incompatible` | 40 | Reject the v2 manifest containing a different contract ID and retain the incumbent. |
| `malformed` | 40 | Transmit sequence 22 in slot 21. Require input error and receipts through 20. |
| `delay` | 65 | Inject a 250 ms range-candidate delay from sequence 16. Verify actual timeout and no candidate authority. The trace identifies the replay or live fault phase. |
| `reader-loss` | 65 | Close the independent receiver immediately after receipt 20. Verify broker disconnect and no later receipts. |
| `saturation` | 512 | Gate only the telemetry reader until producer completion. Require an actual drop counter and full independent receipt coverage. |
| `budget` | 100 | 20 ms period, 10 ms budget, 7.5 ms IPC, idle. Use distinct directories for at least three runs. |
| `loaded` | 100 | Same 20/10 workload under one continuously runnable shell loop observed before and after the broker run. No affinity is set. Use distinct directories for paired runs. |
| `loaded-nominal` | 100 | Controlled interference at 50/30. |

A restart on a volatile mount exercises persistence across process lifetimes. Physical power-loss recovery, cable unplug, real sensor integration, and SDK-specific kernel SEND boundary tests have their own fixtures. Emulated QNX runs establish guest behavior. Pi runs with synthetic inputs show the on-target CPU, scheduler, and IPC path.

Export the complete capture including workload, arguments, manifests, checksums, status files, producer journal, authority receipts and available telemetry. Keep raw files in ignored artifacts. The analyzer verifies an independent typed payload oracle and distinguishes produced, accepted, selected, written, received, missing and late records. JSON null denotes unavailable information. Latencies use nearest rank ceil(p*N) over matched samples for each metric. Observed maxima apply to the recorded conditions.

See the [campaign measurements and evidence format](evidence/application-qualification-2026-11-29.md).

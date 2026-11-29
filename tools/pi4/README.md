# Local Raspberry Pi 4B images

On macOS, use Docker with `linux/amd64` support, Python 3.11 or newer,
and the macOS disk utilities. Start with a clean tracked checkout and the
following external inputs:

- An installed and activated QNX SDP 8.0.6 with Linux x86-64 host tools and
  the AArch64 target. Set `SHADOW_QNX_SDP` and `SHADOW_QNX_LICENSE` if the
  SDK and license directories differ from `$HOME/qnx800` and
  `$HOME/.qnx/license`.
- QNX Raspberry Pi 4 BSP build 837 obtained under your QNX license. Extract
  it outside the checkout and set `SHADOW_PI4_BSP` to its root, which must
  contain `prebuilt/aarch64le`.
- Raspberry Pi boot firmware from commit
  [12eeaa12865869b07db760f4bbb7507ec6f1976c](https://github.com/raspberrypi/firmware/tree/12eeaa12865869b07db760f4bbb7507ec6f1976c/boot).
  Obtain the files listed in
  [firmware.sha256](layout/firmware.sha256), including `LICENCE.broadcom`,
  from that revision's `boot/` directory. For example, with `curl`:

  ```bash
  export SHADOW_PI4_FIRMWARE="$PWD/artifacts/pi4-firmware"
  mkdir -p "$SHADOW_PI4_FIRMWARE"
  firmware_base=https://raw.githubusercontent.com/raspberrypi/firmware/12eeaa12865869b07db760f4bbb7507ec6f1976c/boot
  while read -r digest filename; do
      curl -fLsS "$firmware_base/$filename" -o "$SHADOW_PI4_FIRMWARE/$filename" || exit 1
  done < tools/pi4/layout/firmware.sha256
  ```

Set `SHADOW_DOCKER` to use a non-default Docker executable and
`SHADOW_QNX_IMAGE` to use a different local tool image tag.

```bash
export SHADOW_PI4_BSP=/path/to/extracted/rpi4-bsp
bash tools/qnx_container.sh image
bash tools/pi4/build-images.sh all
```

The default `stock` builds the deployment and debug images under
`artifacts/pi-images/`. The deployment image starts a one-shot VL53L0X
broker run. The debug image provides a serial shell with manual diagnostics
and application symbols. Use `issue5` to build only the timing diagnostic
image under `artifacts/issue5-environment/pi4/`. Its two deterministic
range traces are generated during the build.

The recipe verifies pinned firmware checksums, compiles both reader modes,
extracts and checks the actual QNX filesystem, and mounts the resulting FAT
partition read-only to compare its contents with the build inputs. It embeds
the source commit in `/etc/shadowdeploy-release` and sensor build provenance
in `/etc/shadowdeploy-sensor-source`. Check the output directory's
`SHA256SUMS` before writing a physical card. The generated image contains
licensed QNX components and is for local use under your license. See the
[board qualification guide](../../docs/qnx-pi4-qualification.md) for the
separate project-only tar bundle.

For the Issue #5 UART export, wait for the run to exit and use a fresh host
capture for every attempt. If the archive was successfully created before
a capture failed, exporting the same run resends the exact bytes. An
interrupted new archive stays unpublished. If an older exporter left a
truncated gzip, the replacement is published as `RUN.recovered.tar.gz`
and subsequent retries use those same bytes. Preserve the serial capture
and decode it with `python3 tools/pi4/issue5/decode-uart.py CAPTURE ARCHIVE`.
The decoder checks the transmitted length and POSIX checksum, then verifies
the gzip stream integrity before writing the archive.

Run `python3 tools/pi4/check-uart-host.py` to exercise archive creation,
interruption, retry, and decode with synthetic input and host applet shims.
Target command availability is checked during IFS assembly. Actual
QNX RAM-disk and UART behavior need their own runtime verification.

#!/usr/bin/env python3
"""Generate inputs for the local QNX Pi 4 IFS and firmware partition."""
from pathlib import Path
import argparse
import os
import re
import shutil
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("mode", choices=("deploy", "debug"))
parser.add_argument("--sensor-dir", type=Path)
parser.add_argument("--preflight", action="store_true")
parser.add_argument("--git-revision", required=True)
args = parser.parse_args()
if not args.preflight and args.sensor_dir is None:
    parser.error("--sensor-dir is required for a deliverable image")

root = Path(__file__).resolve().parents[3]
layout = Path(__file__).resolve().parent
target = Path(os.environ["QNX_TARGET"]) / "aarch64le"
bsp = Path("/opt/pi4-bsp/prebuilt/aarch64le")
app = root / "build-qnx-pi4"
image_dir = Path(os.environ.get("SHADOW_PI4_BUILD_ROOT", root / "artifacts/pi-images/build")) / args.mode
image_dir.mkdir(parents=True, exist_ok=True)
strip = shutil.which("ntoaarch64-strip")
readelf = shutil.which("ntoaarch64-readelf")
debug = args.mode == "debug"
if strip is None or readelf is None:
    raise RuntimeError("QNX SDK strip and readelf must be on PATH")

def add(dest, path, perms="0555", copy_raw=False):
    if not path.is_file():
        raise FileNotFoundError(path)
    if dest in entries:
        raise ValueError(f"Duplicate IFS entry {dest}")
    entries[dest] = (path, perms, copy_raw)

entries = {}
for name in ("devc-serminiuart", "i2c-bcm2711"):
    add(name, bsp / "sbin" / name)
add("ldqnx-64.so.2", target / "usr/lib/ldqnx-64.so.2")
for name in ("kpipe", "ksh", "slogger2", "pidin", "slog2info", "on", "stty"):
    add("/bin/" + name, target / "bin" / name)
for name in ("pipe", "mqueue", "shutdown"):
    add("/sbin/" + name, target / "sbin" / name)
add("/usr/bin/toybox", target / "usr/bin/toybox")
if debug:
    add("/sbin/devc-serpl011", bsp / "sbin/devc-serpl011")
    for name in ("ldd", "pdebug"):
        add("/usr/bin/" + name, target / "usr/bin" / name)
    add("/usr/sbin/dumper", target / "usr/sbin/dumper")

for name in ("shadow-demo", "shadow-worker", "shadow-candidate", "shadowctl"):
    source = app / name
    if not debug:
        stripped = image_dir / name
        subprocess.run([strip, "--strip-debug", "-o", stripped, source], check=True)
        source = stripped
    add("/opt/shadowdeploy/" + name, source, copy_raw=debug)
add("/opt/shadowdeploy/candidate.manifest", app / "candidate.manifest", perms="0444")

if args.sensor_dir:
    add("/opt/shadowdeploy/vl53l0x-reader", args.sensor_dir / "vl53l0x-reader", copy_raw=True)
    add("/opt/shadowdeploy/shadow-range-run", image_dir / "shadow-range-run", copy_raw=debug)
    add("/opt/shadowdeploy/shadow-range-autostart", layout / "shadow-range-autostart")
    add("/opt/shadowdeploy/VL53L0X-LICENSE.txt", layout.parent / "sensor/src/vendor/LICENSE.txt", perms="0444")
    add("/opt/shadowdeploy/sensor-README.md", args.sensor_dir.parent / "README.md", perms="0444")
    provenance = args.sensor_dir.parent / "BUILD-SOURCE.txt"
    if provenance.is_file():
        add("/etc/shadowdeploy-sensor-source", provenance, perms="0444")

release = image_dir / "image-release.txt"
release.write_text(f"mode={args.mode}\n"
                   f"shadowdeploy_git={args.git_revision}\n"
                   "qnx_sdp=8.0.6\n"
                   "qnx_bsp_build=837\n"
                   "target=raspberry-pi-4b-aarch64\n"
                   "firmware_commit=12eeaa12865869b07db760f4bbb7507ec6f1976c\n")
add("/etc/shadowdeploy-release", release, perms="0444")

pending = [path for path, _, _ in entries.values()]
while pending:
    path = pending.pop()
    with path.open("rb") as stream:
        if stream.read(4) != b"\x7fELF":
            continue
    dynamic = subprocess.check_output([readelf, "-d", path], text=True)
    for need in re.findall(r"Shared library: \[(.*?)\]", dynamic):
        for libdir in ("lib", "usr/lib"):
            library = target / libdir / need
            if library.is_file():
                dest = f"/{libdir}/{need}"
                if dest not in entries:
                    add(dest, library)
                    pending.append(library)
                break
        else:
            raise FileNotFoundError(f"{path.name}: {need}")

if args.preflight:
    actions = '    display_msg "Preflight IFS without sensor payload"'
elif debug:
    actions = ('    display_msg "Manual range diagnostics in /opt/shadowdeploy"\n'
               '    dumper -d /tmp')
else:
    actions = ('    display_msg "Starting VL53L0X broker run"\n'
               '    /opt/shadowdeploy/shadow-range-autostart &')

actions += '\n    [+session] /bin/ksh &'
content = (layout / "rpi4.build.in").read_text()
for key, value in (("MODE", args.mode), ("MODE_STARTUP", actions),
                   ("SYMBOLS", "[+keeplinked]" if debug else ""),
                   ("KERNEL_SYMBOLS", "+keeplinked " if debug else ""),
                   ("START_VERBOSE", "-vv" if debug else ""),
                   ("KERNEL_VERBOSE", "-v" if debug else "")):
    content = content.replace(f"@{key}@", value)
for dest, (path, perms, copy_raw) in entries.items():
    attribute = " +raw" if copy_raw else ""
    content += f"[perms={perms}{attribute}] {dest}={path}\n"
for name in ("cat", "echo", "env", "head", "ls", "mkdir", "mkfifo", "rm", "sleep", "tail", "uname"):
    content += f"[type=link] /bin/{name}=/usr/bin/toybox\n"
content += "[type=link] /bin/waitfor=/bin/on\n"
(image_dir / "rpi4.build").write_text(content)

boot = "[num_sectors=262144 fat=32]\n"
for record in (layout / "firmware.sha256").read_text().splitlines():
    name = record.split()[1]
    boot += f"{name}=/opt/pi4-firmware/{name}\n"
boot += f"config.txt={layout / 'config.txt'}\n"
boot += f"ifs-rpi4.bin={image_dir / 'ifs-rpi4.bin'}\n"
(image_dir / "fat.build").write_text(boot)

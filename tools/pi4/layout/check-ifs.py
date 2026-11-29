#!/usr/bin/env python3
"""Check an extracted image's actual AArch64 objects and dependency closure."""
import argparse
import hashlib
from pathlib import Path
import re
import struct
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("mode", choices=("debug", "deploy"))
parser.add_argument("extracted", type=Path)
parser.add_argument("sensor", type=Path)
args = parser.parse_args()
tree = args.extracted
app = tree / "opt/shadowdeploy"
debug = args.mode == "debug"
executables = (
    "shadow-demo", "shadow-worker", "shadow-candidate",
    "shadowctl", "shadow-range-run", "vl53l0x-reader",
)

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

def readelf(flags, path):
    return subprocess.check_output(
        ["ntoaarch64-readelf", flags, path], stderr=subprocess.DEVNULL, text=True
    )

script = (tree / "proc/boot/startup-script").read_bytes()
assert b"devc-serminiuart" in script and b"/dev/ser1" in script
assert b"PATH=/proc/boot:/sbin:/bin:/usr/bin:/usr/sbin:/opt/shadowdeploy" in script
assert b"-p0xfe804000" in script and b"--b100000" in script and b"/dev/i2c1" in script
assert (b"/opt/shadowdeploy/shadow-range-autostart" in script) is not debug
assert (b"dumper" in script) is debug
for path in (
    "proc/boot/ldqnx-64.so.2", "proc/boot/procnto-smp-instr",
    "proc/boot/devc-serminiuart", "proc/boot/i2c-bcm2711",
    "bin/ksh", "lib/libc.so.6", "usr/lib/libc++.so.2",
    "opt/shadowdeploy/VL53L0X-LICENSE.txt", "etc/shadowdeploy-release",
):
    assert (tree / path).is_file(), path

assert (tree / "usr/bin/pdebug").is_file() is debug
assert (tree / "usr/bin/ldd").is_file() is debug
assert (tree / "sbin/devc-serpl011").is_file() is debug
assert "architecture=aarch64\nos=qnx\n" in (app / "candidate.manifest").read_text()

def assert_interpreter(path):
    programs = readelf("-l", path)
    assert "/usr/lib/ldqnx-64.so.2" in programs, path

for name in executables:
    path = app / name
    assert path.stat().st_mode & 0o111, name
    assert_interpreter(path)
    assert (".debug_info" in readelf("-SW", path)) is debug, name
    print(f"{digest(path)}  /opt/shadowdeploy/{name}")
assert digest(app / "vl53l0x-reader") == digest(args.sensor), "reader was altered"
assert digest(app / "sensor-README.md") == digest(args.sensor.parent.parent / "README.md")

checked = 0
needed = set()
for path in tree.rglob("*"):
    if path.is_symlink() or not path.is_file():
        continue
    with path.open("rb") as stream:
        header = stream.read(64)
    if header[:4] != b"\x7fELF":
        continue
    assert header[:7] == b"\x7fELF\x02\x01\x01", path
    assert struct.unpack_from("<H", header, 18)[0] == 183, path
    dynamic = readelf("-d", path)
    needed.update(re.findall(r"Shared library: \[(.*?)\]", dynamic))
    checked += 1
for library in needed:
    assert any((tree / folder / library).is_file() for folder in ("lib", "usr/lib", "proc/boot")), library
print(f"{checked} little-endian AArch64 ELF objects checked.")
print(f"All {len(needed)} DT_NEEDED entries present: {', '.join(sorted(needed))}")
print(f"Startup script selects expected {args.mode} behavior.")
print((tree / "etc/shadowdeploy-release").read_text(), end="")

#!/usr/bin/env python3
"""Read the generated image as a macOS virtual disk, with no write access."""
import argparse
import hashlib
from pathlib import Path
import plistlib
import struct
import subprocess
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("image", type=Path)
parser.add_argument("build", type=Path)
parser.add_argument("firmware", type=Path)
parser.add_argument("config", type=Path)
args = parser.parse_args()

def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()

with args.image.open("rb") as stream:
    mbr = stream.read(512)
    assert mbr[510:] == b"\x55\xaa"
    assert mbr[462:510] == bytes(48)
    assert mbr[446] == 0x80 and mbr[450] == 0x0C
    start, count = struct.unpack_from("<II", mbr, 454)
    assert (start + count) * 512 == args.image.stat().st_size
    stream.seek(start * 512)
    boot = stream.read(512)
    assert boot[82:90] == b"FAT32   " and boot[510:] == b"\x55\xaa"
    assert struct.unpack_from("<I", boot, 28)[0] == start
    backup = struct.unpack_from("<H", boot, 50)[0]
    stream.seek((start + backup) * 512)
    assert stream.read(512) == boot
    assert struct.unpack_from("<I", boot, 32)[0] == count
print(f"MBR + active FAT32-LBA, start={start}, sectors={count}, bytes={args.image.stat().st_size}")

with tempfile.TemporaryDirectory(prefix="shadow-pi4-readonly-") as tmp:
    mount = Path(tmp)
    data = subprocess.check_output([
        "hdiutil", "attach", "-readonly", "-nomount", "-nobrowse", "-plist",
        str(args.image),
    ])
    entries = plistlib.loads(data)["system-entities"]
    disk = next(value["dev-entry"] for value in entries
                if value.get("content-hint") == "FDisk_partition_scheme")
    try:
        partition = next(value["dev-entry"] for value in entries
                         if value.get("content-hint") == "Windows_FAT_32")
        subprocess.run(["/sbin/fsck_msdos", "-n", partition], check=True)
        subprocess.run(["diskutil", "mount", "readOnly", "-mountPoint", tmp, partition], check=True)
        manifest = args.config.with_name("firmware.sha256")
        names = [record.split()[1] for record in manifest.read_text().splitlines()]
        files = {name: args.firmware / name for name in names}
        files["config.txt"] = args.config
        files["ifs-rpi4.bin"] = args.build / "ifs-rpi4.bin"
        for name, source in sorted(files.items()):
            data_hash = digest(mount / name)
            assert data_hash == digest(source), f"Boot file mismatch: {name}"
            print(f"{data_hash}  {name}")
    finally:
        subprocess.run(["hdiutil", "detach", disk], check=True)

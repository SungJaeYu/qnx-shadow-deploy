#!/usr/bin/env python3
"""Read the generated image as a macOS virtual disk, with no write access."""
import argparse
import hashlib
from pathlib import Path
import plistlib
import re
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

def attached_entities(image):
    inventory = plistlib.loads(subprocess.check_output(["hdiutil", "info", "-plist"]))
    matches = [item["system-entities"] for item in inventory["images"]
               if item.get("image-path") and Path(item["image-path"]).resolve() == image]
    if len(matches) > 1:
        raise RuntimeError(f"Ambiguous virtual disk attachment for {image}")
    return matches[0] if matches else None


def whole_disk(entries):
    devices = {entry["dev-entry"] for entry in entries
               if re.fullmatch(r"/dev/disk[0-9]+", entry.get("dev-entry", ""))}
    if len(devices) != 1:
        raise RuntimeError("Expected exactly one whole virtual disk")
    return devices.pop()


image = args.image.resolve()
if attached_entities(image) is not None:
    raise RuntimeError(f"Image is already attached: {image}")

with tempfile.TemporaryDirectory(prefix="shadow-pi4-readonly-") as tmp:
    mount = Path(tmp)
    disk = None
    try:
        data = subprocess.check_output([
            "hdiutil", "attach", "-readonly", "-nomount", "-nobrowse", "-plist",
            str(image),
        ])
        entries = plistlib.loads(data)["system-entities"]
        disk = whole_disk(entries)
        if not any(entry.get("dev-entry") == disk and
                   entry.get("content-hint") == "FDisk_partition_scheme" for entry in entries):
            raise RuntimeError(f"MBR partition scheme missing on {disk}")
        partition = next(entry["dev-entry"] for entry in entries
                         if entry.get("content-hint") == "Windows_FAT_32" and
                         re.fullmatch(re.escape(disk) + r"s[0-9]+", entry.get("dev-entry", "")))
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
        if disk is None:
            # Recover ownership by exact path if attach failed or returned unusable metadata.
            attached = attached_entities(image)
            if attached is not None:
                disk = whole_disk(attached)
        if disk is not None:
            subprocess.run(["hdiutil", "detach", disk], check=True)

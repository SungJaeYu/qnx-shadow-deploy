#!/usr/bin/env python3
"""Wrap a FAT32 filesystem in a single-partition Raspberry Pi SD card image."""
import argparse
from pathlib import Path
import struct

SECTOR_BYTES = 512
PARTITION_START = 2048
PARTITION_TYPE = 0x0C

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("partition", type=Path)
parser.add_argument("image", type=Path)
args = parser.parse_args()

partition_bytes = args.partition.stat().st_size
if partition_bytes % SECTOR_BYTES or partition_bytes == 0:
    parser.error("partition file must be a nonempty multiple of 512 bytes")
partition_sectors = partition_bytes // SECTOR_BYTES

with args.partition.open("rb") as source:
    volume_boot = bytearray(source.read(SECTOR_BYTES))
    if volume_boot[510:512] != b"\x55\xaa":
        parser.error("invalid FAT boot sector")
    if volume_boot[82:90] != b"FAT32   ":
        parser.error("partition file is not FAT32")
    struct.pack_into("<I", volume_boot, 28, PARTITION_START)
    backup_sector = struct.unpack_from("<H", volume_boot, 50)[0]
    if backup_sector == 0 or backup_sector >= partition_sectors:
        parser.error("invalid FAT32 backup boot sector")

    mbr = bytearray(SECTOR_BYTES)
    mbr[446:462] = struct.pack(
        "<B3sB3sII", 0x80, b"\x20\x21\x00", PARTITION_TYPE,
        b"\xfe\xff\xff", PARTITION_START, partition_sectors,
    )
    mbr[510:512] = b"\x55\xaa"
    with args.image.open("wb") as image:
        image.write(mbr)
        image.seek(PARTITION_START * SECTOR_BYTES)
        image.write(volume_boot)
        while block := source.read(65536):
            if any(block):
                image.write(block)
            else:
                image.seek(len(block), 1)
        image.truncate((PARTITION_START + partition_sectors) * SECTOR_BYTES)
        image.seek((PARTITION_START + backup_sector) * SECTOR_BYTES)
        image.write(volume_boot)

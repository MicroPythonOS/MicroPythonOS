#!/usr/bin/env python3
"""Assemble a 16 MB ESP32-S3 QEMU image for the native-loader tests."""
import argparse
import binascii
import os
import struct
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
FLASH_SIZE = 16 * 1024 * 1024
VFS_OFFSET = 0x900000
VFS_SIZE = 0x700000
APP_OFFSET = 0x10000
APP_SIZE = 3584 * 1024


def put(image, offset, path, limit=None):
    data = open(path, "rb").read()
    if limit is not None and len(data) > limit:
        raise SystemExit("%s is %d bytes, limit is %d" % (path, len(data), limit))
    image[offset:offset + len(data)] = data


def otadata():
    # One valid ota_select entry for ota_0.  The IDF's ota_data_initial.bin is
    # all 0xff, which leaves QEMU without a bootable app.
    sector = bytearray(b"\xff" * 8192)
    sequence = struct.pack("<I", 1)
    sector[0:4] = sequence
    struct.pack_into("<I", sector, 24, 2)  # ESP_OTA_IMG_VALID
    struct.pack_into(
        "<I", sector, 28, binascii.crc32(sequence, 0xFFFFFFFF) & 0xFFFFFFFF)
    return sector


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--app", required=True)
    parser.add_argument("--vfs", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--build-dir",
        default=os.path.join(
            ROOT, "lvgl_micropython/lib/micropython/ports/esp32",
            "build-ESP32_GENERIC_S3-SPIRAM_OCT"),
    )
    parser.add_argument(
        "--partitions",
        default=os.path.join(ROOT, "tests/native_loader/qemu_partitions.csv"),
    )
    args = parser.parse_args()

    work = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(work, exist_ok=True)
    table = os.path.join(work, "qemu_partition_table.bin")
    generator = os.path.join(
        ROOT, "lvgl_micropython/lib/esp-idf/components/partition_table",
        "gen_esp32part.py")
    subprocess.check_call(
        [sys.executable, generator, "--flash-size", "16MB",
         args.partitions, table])

    image = bytearray(b"\xff" * FLASH_SIZE)
    put(image, 0x0, os.path.join(args.build_dir, "bootloader/bootloader.bin"))
    put(image, 0x8000, table, 0x1000)
    image[0x9000:0xB000] = otadata()
    put(image, APP_OFFSET, args.app, APP_SIZE)
    put(image, VFS_OFFSET, args.vfs, VFS_SIZE)
    with open(args.output, "wb") as handle:
        handle.write(image)
    print(args.output)


if __name__ == "__main__":
    main()
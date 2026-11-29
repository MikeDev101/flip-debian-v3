#!/usr/bin/env python3
"""Prepare and validate a larger Debian GPT layout without touching the phone.

Usage: plan-storage.py PRIMARY_BACKUP BACKUP_GPT OUTPUT_DIRECTORY
Inputs are the first 34 and last 33 sectors of this phone's 512-byte-sector disk.
The original files remain untouched. Only super/cache/userdata bounds change.
"""
import hashlib
import json
import pathlib
import struct
import subprocess
import sys
import zlib

SECTOR = 512
MIB = 1024 * 1024


def header(sector):
    if sector[:8] != b"EFI PART":
        raise ValueError("GPT signature missing")
    size, want = struct.unpack_from("<II", sector, 12)
    if not 92 <= size <= SECTOR:
        raise ValueError("invalid GPT header size")
    data = bytearray(sector[:size]); data[16:20] = b"\0" * 4
    if zlib.crc32(data) != want:
        raise ValueError("GPT header checksum mismatch")
    this, other, first, last = struct.unpack_from("<QQQQ", sector, 24)
    entries_lba, count, entry_size, crc = struct.unpack_from("<QIII", sector, 72)
    return dict(this=this, other=other, first=first, last=last,
                entries_lba=entries_lba, count=count, entry_size=entry_size, crc=crc)


def update_header(sector, table):
    data = bytearray(sector)
    struct.pack_into("<I", data, 88, zlib.crc32(table))
    data[16:20] = b"\0" * 4
    size = struct.unpack_from("<I", data, 12)[0]
    struct.pack_into("<I", data, 16, zlib.crc32(data[:size]))
    header(data)
    return data


def prepare(primary_path, backup_path, output):
    primary = primary_path.read_bytes(); backup = backup_path.read_bytes()
    if len(primary) != 34 * SECTOR or len(backup) != 33 * SECTOR:
        raise ValueError("unexpected GPT backup lengths")
    h = header(primary[SECTOR:2 * SECTOR]); bh = header(backup[-SECTOR:])
    if h["count"] != 128 or h["entry_size"] != 128 or h["entries_lba"] != 2:
        raise ValueError("unexpected partition table geometry")
    if bh["this"] != h["other"] or bh["other"] != h["this"]:
        raise ValueError("primary/backup disk geometry differs")
    table = bytearray(primary[2 * SECTOR:])
    if zlib.crc32(table) != h["crc"] or zlib.crc32(backup[:-SECTOR]) != bh["crc"]:
        raise ValueError("partition table checksum mismatch")
    parts = {}
    for i in range(h["count"]):
        e = table[i * 128:(i + 1) * 128]
        if not any(e[:16]):
            continue
        start, end = struct.unpack_from("<QQ", e, 32)
        name = e[56:].decode("utf-16le").rstrip("\0")
        parts[name] = dict(number=i + 1, start=start, end=end, bytes=(end - start + 1) * SECTOR)
    if [parts[n]["number"] for n in ("super", "cache", "userdata", "otp")] != [41, 42, 43, 44]:
        raise ValueError("this is not the expected flip phone layout")
    if parts["super"]["end"] + 1 != parts["cache"]["start"] or parts["cache"]["end"] + 1 != parts["userdata"]["start"]:
        raise ValueError("Debian partitions are not contiguous")
    before = bytes(table)
    start = parts["super"]["start"]
    bounds = {
        "super": (start, start + 512 * MIB // SECTOR - 1),
        "cache": (start + 512 * MIB // SECTOR, start + 544 * MIB // SECTOR - 1),
        "userdata": (start + 544 * MIB // SECTOR, parts["userdata"]["end"]),
    }
    if bounds["userdata"][1] >= parts["otp"]["start"]:
        raise ValueError("new layout would overlap OTP")
    after = {}
    for name, (start, end) in bounds.items():
        index = parts[name]["number"] - 1
        struct.pack_into("<QQ", table, index * 128 + 32, start, end)
        after[name] = dict(number=index + 1, start=start, end=end, bytes=(end - start + 1) * SECTOR)
    for i in range(h["count"]):
        old, new = before[i * 128:(i + 1) * 128], table[i * 128:(i + 1) * 128]
        if i not in (40, 41, 42) and old != new:
            raise ValueError("unrelated partition entry changed")
        if i in (40, 41, 42) and (old[:32] != new[:32] or old[48:] != new[48:]):
            raise ValueError("partition identity changed")
    new_primary = primary[:SECTOR] + update_header(primary[SECTOR:2 * SECTOR], table) + table
    new_backup = table + update_header(backup[-SECTOR:], table)
    output.mkdir(parents=True, exist_ok=True)
    (output / "primary.bin").write_bytes(new_primary)
    (output / "backup.bin").write_bytes(new_backup)
    disk = output / "candidate.img"
    with disk.open("wb") as f:
        f.truncate((h["other"] + 1) * SECTOR)
        f.seek(0); f.write(new_primary)
        f.seek(bh["entries_lba"] * SECTOR); f.write(new_backup)
    check = subprocess.run(["sgdisk", "-v", str(disk)], capture_output=True, text=True)
    if check.returncode or "No problems found" not in check.stdout:
        raise ValueError(f"proposed GPT failed validation: {check.stdout} {check.stderr}")
    plan = dict(disk_bytes=(h["other"] + 1) * SECTOR, backup_start_lba=bh["entries_lba"],
                primary_input_sha256=hashlib.sha256(primary).hexdigest(),
                backup_input_sha256=hashlib.sha256(backup).hexdigest(),
                backup_table_was_different=backup[:-SECTOR] != before,
                before={n: parts[n] for n in bounds}, after=after,
                gained_main_bytes=after["userdata"]["bytes"] - parts["userdata"]["bytes"])
    (output / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")
    print(json.dumps(plan, indent=2))


if __name__ == "__main__":
    prepare(*(pathlib.Path(x) for x in sys.argv[1:4]))

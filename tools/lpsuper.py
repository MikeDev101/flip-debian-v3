#!/usr/bin/env python3
"""Read-only parser for Android dynamic-partition (LP) metadata in a `super` image.

Every Flip 2 model keeps system/vendor/product as logical partitions inside the 2 GiB `super` partition, and
where they sit depends on the unit's OTA history (our phone: vendor in one extent at 81 MiB; the UPEJ factory
readback: vendor in three extents, two of them near 1.6 GiB). Nothing may assume fixed offsets: this module
reads the layout from the image itself and refuses anything it does not fully understand.

Format: AOSP system/core/fs_mgr/liblp/include/liblp/metadata_format.h (LP metadata 10.0-10.2).

    lpsuper.py info SUPER [--json]            partitions, extents, block device, free tail
    lpsuper.py extract SUPER NAME OUT          write logical partition NAME (all extents, in order) to OUT
    lpsuper.py bringup SUPER_HEAD --super-bytes N --image-bytes N
                                               print the bring-up root offset in MiB, or refuse (exit 3)
    lpsuper.py bringup-image IMAGE             refuse a bring-up root image that does not fit the slot with its
                                               margin or that the stock 4.14 kernel cannot mount rw (build-all.sh)

SUPER_HEAD may be only the first MiB of the partition (what stage 1 reads from the phone): the metadata lives
there, and every check that needs the device size takes it from --super-bytes (the GPT) and requires it to
agree with the size recorded in the metadata.

Exit codes: 0 ok, 2 usage, 3 layout refused (the message says why).
"""
import hashlib
import json
import os
import struct
import sys

SECTOR = 512
RESERVED = 4096                     # LP_PARTITION_RESERVED_BYTES
GEOMETRY_MAGIC = 0x616C4467         # "gDla"
GEOMETRY_SIZE = 4096                # LP_METADATA_GEOMETRY_SIZE
HEADER_MAGIC = 0x414C5030           # "0PLA"
MAJOR = 10
MAX_MINOR = 2
TARGET_LINEAR, TARGET_ZERO = 0, 1
ENTRY_SIZES = (52, 24, 48, 64)      # partition, extent, group, block device
MIB = 1 << 20
MAX_METADATA_BYTES = MIB           # bounded parser; the audited Flip 2 units use 64 KiB slots

# The bring-up root (stage 1) lives in the last BRINGUP_SLOT_MIB of `super`. build/initramfs/init computes the same
# offset from the partition size alone, because stage 2 overwrites the LP metadata with the golden root. The slot is
# the largest tail every known stock layout leaves free (stock data ends at 1611.6 MiB of 2048 on every layout read).
BRINGUP_SLOT_MIB = 436
# Free blocks and inodes a bring-up image keeps, in percent: room for the base packages to grow before the build stops.
BRINGUP_FREE_PERCENT = 25


class LayoutError(Exception):
    """The metadata is missing, corrupt, of an unknown version, or describes an unsafe layout."""


class CorruptCopy(LayoutError):
    """An absent or checksum-corrupt copy; another intact copy may replace it."""


def _cstr(raw, what):
    name = raw.split(b"\0", 1)[0]
    try:
        text = name.decode("ascii")
    except UnicodeDecodeError:
        raise LayoutError(f"{what}: name is not ASCII")
    if not text or not all(c.isalnum() or c in "_-." for c in text):
        raise LayoutError(f"{what}: invalid name {text!r}")
    return text


def _read(f, offset, size):
    f.seek(offset)
    data = f.read(size)
    if len(data) != size:
        raise LayoutError(f"image too short: need {size} bytes at offset {offset}")
    return data


def _geometry(f):
    errors, copies = [], []
    for offset in (RESERVED, RESERVED + GEOMETRY_SIZE):          # primary, then backup
        raw = _read(f, offset, 52)
        magic, struct_size, checksum, max_size, slots, block_size = struct.unpack("<II32sIII", raw)
        if not 40 <= struct_size <= GEOMETRY_SIZE:
            errors.append(f"geometry@{offset}: unusable struct size {struct_size}"); continue
        raw = _read(f, offset, struct_size)
        if hashlib.sha256(raw[:8] + b"\0" * 32 + raw[40:]).digest() != checksum:
            errors.append(f"geometry@{offset}: checksum mismatch"); continue
        if magic != GEOMETRY_MAGIC or struct_size != 52:
            raise LayoutError(f"geometry@{offset}: unsupported magic or struct size {struct_size}")
        if not max_size or max_size % SECTOR or not 1 <= slots <= 4 or not block_size or block_size % SECTOR:
            raise LayoutError(f"geometry@{offset}: implausible values")
        if max_size > MAX_METADATA_BYTES:
            raise LayoutError(f"geometry@{offset}: unsupported metadata slot size {max_size}")
        copies.append((max_size, slots, block_size))
    if not copies:
        raise LayoutError("no valid LP geometry (" + "; ".join(errors) + ")")
    if any(copy != copies[0] for copy in copies[1:]):
        raise LayoutError("LP geometry copies disagree")
    return copies[0]


def _tables(header, tables_size):
    descs = struct.unpack("<12I", header[80:128])
    out, spans = [], []
    for i in range(4):
        off, num, size = descs[3 * i:3 * i + 3]
        if size != ENTRY_SIZES[i]:
            raise LayoutError(f"table {i}: unknown entry size {size}")
        if off + num * size > tables_size:
            raise LayoutError(f"table {i}: outside the tables area")
        spans.append((off, off + num * size))
        out.append((off, num, size))
    spans.sort()
    for (a0, a1), (b0, _) in zip(spans, spans[1:]):
        if b0 < a1:
            raise LayoutError("metadata tables overlap")
    return out


def _metadata_at(f, offset, max_size):
    head = _read(f, offset, 256)
    magic, major, minor, header_size = struct.unpack("<IHHI", head[:12])
    # Establish integrity before interpreting a version or format. An intact
    # but unsupported copy might reference space none of the known copies use.
    if not 80 <= header_size <= max_size:
        if magic != HEADER_MAGIC:
            raise CorruptCopy("bad header magic")
        raise LayoutError(f"implausible header size {header_size}")
    header = _read(f, offset, header_size)
    if hashlib.sha256(header[:12] + b"\0" * 32 + header[44:]).digest() != header[12:44]:
        raise CorruptCopy("header checksum mismatch")
    if magic != HEADER_MAGIC:
        raise LayoutError("unsupported header magic")
    if major != MAJOR or minor > MAX_MINOR:
        raise LayoutError(f"unsupported LP metadata version {major}.{minor}")
    want = 256 if minor >= 2 else 128
    if header_size != want:
        raise LayoutError(f"header size {header_size} does not match version {major}.{minor}")
    tables_size = struct.unpack("<I", header[44:48])[0]
    if header_size + tables_size > max_size:
        raise LayoutError("tables larger than the metadata slot")
    tables = _read(f, offset + header_size, tables_size)
    if hashlib.sha256(tables).digest() != header[48:80]:
        raise CorruptCopy("tables checksum mismatch")
    if minor >= 2 and struct.unpack("<I", header[128:132])[0] & ~1:
        raise LayoutError("unknown header flags")
    (poff, pnum, psz), (eoff, enum_, esz), (goff, gnum, gsz), (boff, bnum, bsz) = _tables(header, tables_size)

    if bnum != 1:
        raise LayoutError(f"{bnum} block devices (only a single 'super' is understood)")
    first_sector, alignment, align_off, dev_size = struct.unpack("<QIIQ", tables[boff:boff + 24])
    dev_name = _cstr(tables[boff + 24:boff + 60], "block device")
    if dev_name != "super":
        raise LayoutError(f"block device is {dev_name!r}, not 'super'")
    if dev_size % SECTOR or first_sector * SECTOR > dev_size:
        raise LayoutError("implausible block device size")

    groups = [_cstr(tables[goff + i * gsz:goff + i * gsz + 36], "group") for i in range(gnum)]
    extents = [struct.unpack("<QIQI", tables[eoff + i * esz:eoff + (i + 1) * esz]) for i in range(enum_)]
    partitions, used = [], []
    for i in range(pnum):
        raw = tables[poff + i * psz:poff + (i + 1) * psz]
        name = _cstr(raw[:36], f"partition {i}")
        attrs, first, count, group = struct.unpack("<IIII", raw[36:52])
        if first + count > enum_ or group >= max(gnum, 1):
            raise LayoutError(f"partition {name}: extent or group index out of range")
        ext = []
        for sectors, kind, data, source in extents[first:first + count]:
            if kind == TARGET_LINEAR:
                if source != 0:
                    raise LayoutError(f"partition {name}: extent on block device {source}")
                if data < first_sector or (data + sectors) * SECTOR > dev_size or not sectors:
                    raise LayoutError(f"partition {name}: extent outside the logical area")
                used.append((data, data + sectors, name))
            elif kind != TARGET_ZERO:
                raise LayoutError(f"partition {name}: unknown extent type {kind}")
            ext.append({"sectors": sectors, "type": "linear" if kind == TARGET_LINEAR else "zero",
                        "sector": data if kind == TARGET_LINEAR else None})
        partitions.append({"name": name, "attributes": attrs, "group": groups[group] if gnum else "",
                           "bytes": sum(e["sectors"] for e in ext) * SECTOR, "extents": ext})
    if len({p["name"] for p in partitions}) != len(partitions):
        raise LayoutError("duplicate partition names")
    used.sort()
    for a, b in zip(used, used[1:]):
        if b[0] < a[1]:
            raise LayoutError(f"extents of {a[2]} and {b[2]} overlap")
    return {"version": f"{major}.{minor}", "first_logical_sector": first_sector, "super_bytes": dev_size,
            "alignment": alignment, "alignment_offset": align_off, "partitions": partitions,
            "used": [(a * SECTOR, b * SECTOR, n) for a, b, n in used]}


def read_layout(path):
    """Parse slot 0 (primary, else backup) and union the used areas of every readable slot copy, so a write that
    avoids `used_end` cannot hit data any metadata copy still points at."""
    with open(path, "rb") as f:
        max_size, slots, _ = _geometry(f)
        base = RESERVED + 2 * GEOMETRY_SIZE
        copies, errors = [], []
        for slot in range(slots):
            for kind, offset in (("primary", base + slot * max_size), ("backup", base + (slots + slot) * max_size)):
                try:
                    copies.append((slot, kind, _metadata_at(f, offset, max_size)))
                except CorruptCopy as e:
                    errors.append(f"slot {slot} {kind}: {e}")
                except LayoutError as e:
                    raise LayoutError(f"slot {slot} {kind}: {e}") from e
    slot0 = [m for s, _, m in copies if s == 0]
    if not slot0:
        raise LayoutError("no valid metadata for slot 0 (" + "; ".join(errors) + ")")
    layout = slot0[0]
    if any(m["super_bytes"] != layout["super_bytes"] for _, _, m in copies):
        raise LayoutError("metadata copies disagree on the size of super")
    metadata_end = base + 2 * slots * max_size
    if metadata_end > layout["first_logical_sector"] * SECTOR:
        raise LayoutError("metadata area runs into the logical area")
    layout["metadata_end"] = metadata_end
    layout["used_end"] = max([metadata_end] + [b for _, _, m in copies for _, b, _ in m["used"]])
    layout["copies"] = [f"slot {s} {k}" for s, k, _ in copies]
    layout["errors"] = errors
    return layout


def extract(path, name, out):
    layout = read_layout(path)
    part = next((p for p in layout["partitions"] if p["name"] == name), None)
    if part is None:
        raise LayoutError(f"no logical partition {name!r} (have: {', '.join(p['name'] for p in layout['partitions'])})")
    if os.path.getsize(path) < layout["super_bytes"]:
        raise LayoutError(f"{path} is shorter than super ({layout['super_bytes']} bytes): incomplete copy")
    tmp = out + ".part"
    with open(path, "rb") as src, open(tmp, "wb") as dst:
        for e in part["extents"]:
            left = e["sectors"] * SECTOR
            if e["type"] == "zero":
                dst.seek(left, 1); continue
            src.seek(e["sector"] * SECTOR)
            while left:
                chunk = src.read(min(left, 4 * MIB))
                if not chunk:
                    raise LayoutError(f"{name}: short read")
                dst.write(chunk); left -= len(chunk)
        dst.truncate(part["bytes"])
    os.replace(tmp, out)
    return part


def bringup_offset_mib(layout, super_bytes, image_bytes, slot_mib=BRINGUP_SLOT_MIB):
    """Offset of the bring-up root: the last `slot_mib` MiB of super. Refuses unless the GPT size and the metadata
    agree, the image fits the slot, and no metadata copy references anything inside it."""
    if super_bytes != layout["super_bytes"]:
        raise LayoutError(f"super is {super_bytes} bytes in the partition table but {layout['super_bytes']} in its"
                          " LP metadata")
    if super_bytes % MIB or super_bytes // MIB <= slot_mib:
        raise LayoutError("super size is not a whole number of MiB larger than the bring-up slot")
    if image_bytes > slot_mib * MIB:
        raise LayoutError(f"bring-up image is {image_bytes} bytes; the slot is {slot_mib} MiB")
    offset = super_bytes // MIB - slot_mib
    if layout["used_end"] > offset * MIB:
        last = max((u for u in layout["used"]), key=lambda u: u[1], default=None)
        who = f" ({last[2]} ends at {last[1] / MIB:.1f} MiB)" if last else ""
        raise LayoutError(f"stock data reaches {layout['used_end'] / MIB:.1f} MiB{who}, inside the bring-up slot at"
                          f" {offset} MiB; this unit's super has no room for stage 1")
    return offset


def bringup_image(path, slot_mib=BRINGUP_SLOT_MIB, free_percent=BRINGUP_FREE_PERCENT):
    """One-line report on an ext4 bring-up image, or LayoutError: it must fit the slot, carry no feature the stock
    4.14 kernel refuses to mount rw (orphan_file, metadata_csum_seed), and leave free_percent of its blocks and of
    its inodes free (the superblock's own counts, exact after mkfs.ext4 -d)."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        sb = _read(f, 1024, 1024)
    inodes, blocks, _, free_blocks, free_inodes, _, log_block = struct.unpack_from("<7I", sb, 0)
    compat, incompat = struct.unpack_from("<2I", sb, 0x5C)
    if struct.unpack_from("<H", sb, 0x38)[0] != 0xEF53:
        raise LayoutError(f"{path} is not an ext4 image")
    if incompat & 0x80:                             # 64bit: the high halves of the block counts
        hi = struct.unpack_from("<3I", sb, 0x150)
        blocks, free_blocks = blocks | hi[0] << 32, free_blocks | hi[2] << 32
    block = 1024 << log_block
    if max(size, blocks * block) > slot_mib * MIB:
        raise LayoutError(f"bring-up image is {max(size, blocks * block)} bytes; the slot is {slot_mib} MiB")
    if compat & 0x1000 or incompat & 0x2000:
        raise LayoutError(f"{path} has orphan_file or metadata_csum_seed: the stock 4.14 kernel cannot mount it rw")
    used = (blocks - free_blocks) * block
    report = (f"{used / MIB:.0f} MiB of {blocks * block / MIB:.0f} MiB used, {100 * free_blocks / blocks:.0f}% blocks"
              f" and {100 * free_inodes / inodes:.0f}% inodes free (margin {free_percent}%)")
    if free_blocks * 100 < free_percent * blocks or free_inodes * 100 < free_percent * inodes:
        raise LayoutError(f"bring-up root too big for its slot: {report}")
    return f"bring-up root fits: {report}"


def _describe(layout):
    lines = [f"LP metadata {layout['version']}, super {layout['super_bytes']} bytes, copies: {', '.join(layout['copies'])}"]
    for p in layout["partitions"]:
        ext = ", ".join(f"{e['sector'] * SECTOR}+{e['sectors'] * SECTOR}" if e["type"] == "linear"
                        else f"zero+{e['sectors'] * SECTOR}" for e in p["extents"])
        lines.append(f"  {p['name']:<12} {p['bytes']:>11} bytes  [{ext or 'empty'}]")
    lines.append(f"  used end {layout['used_end']} bytes ({layout['used_end'] / MIB:.2f} MiB), free tail"
                 f" {(layout['super_bytes'] - layout['used_end']) / MIB:.2f} MiB")
    for e in layout["errors"]:
        lines.append(f"  note: {e}")
    return "\n".join(lines)


def main(argv):
    if len(argv) >= 2 and argv[0] == "info":
        layout = read_layout(argv[1])
        print(json.dumps(layout, indent=1) if "--json" in argv[2:] else _describe(layout))
    elif len(argv) == 4 and argv[0] == "extract":
        part = extract(argv[1], argv[2], argv[3])
        print(f"{argv[2]}: {part['bytes']} bytes from {len(part['extents'])} extent(s)", file=sys.stderr)
    elif len(argv) == 2 and argv[0] == "bringup-image":
        print(bringup_image(argv[1]))
    elif len(argv) == 6 and argv[0] == "bringup" and argv[2] == "--super-bytes" and argv[4] == "--image-bytes":
        print(bringup_offset_mib(read_layout(argv[1]), int(argv[3]), int(argv[5])))
    else:
        print("usage:\n" + __doc__.strip().split("\n\n")[3], file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (LayoutError, OSError, ValueError) as e:
        print(f"lpsuper: refused: {e}", file=sys.stderr)
        sys.exit(3)

#!/usr/bin/env python3
"""Read-only / offline MediaTek LK logo.img inspector, unpacker, and repacker.

Supports the 512-byte MediaTek mkimage header (0x58881688), the LK zlib logo
table (u32 count, u32 total_size, u32 offsets[count]), and lossless offline
roundtrip verification. Does NOT flash or modify any device partition.
"""

import argparse
import hashlib
import json
import os
import struct
import sys
import zlib

MTK_MAGIC = 0x58881688
MTK_HDR_SIZE = 512

# Known Vortex V3 240x320 BGRA8888 logo dimensions by uncompressed byte size.
KNOWN_DIMS = {
    307200: (240, 320),  # Full internal LCD (BGRA8888)
    3952: (26, 38),      # Large charging digits 0-9
    1840: (20, 23),      # Small '%' glyph
    1472: (16, 23),      # Small charging digits 0-9
    304: (19, 4),        # Charging bar segment
}


def parse_mtk_header(data: bytes) -> dict:
    if len(data) < MTK_HDR_SIZE:
        raise ValueError("File smaller than 512-byte MediaTek header")
    magic, dsize, raw_name = struct.unpack("<II32s", data[:40])
    if magic != MTK_MAGIC:
        raise ValueError(f"Invalid MTK magic 0x{magic:08x} (expected 0x{MTK_MAGIC:08x})")
    name = raw_name.split(b"\x00", 1)[0].decode("ascii", errors="replace")
    ext_magic, hdr_size, hdr_ver = struct.unpack("<III", data[48:60])
    return {
        "magic": f"0x{magic:08x}",
        "dsize": dsize,
        "name": name,
        "ext_magic": f"0x{ext_magic:08x}",
        "hdr_size": hdr_size,
        "hdr_ver": hdr_ver,
    }


def parse_trailing_certs(data: bytes, start: int) -> list:
    certs = []
    pos = start
    # Align up to 16 bytes
    if pos % 16:
        pos += 16 - (pos % 16)
    while pos + MTK_HDR_SIZE <= len(data):
        magic, dsize, raw_name = struct.unpack("<II32s", data[pos:pos + 40])
        if magic != MTK_MAGIC:
            break
        name = raw_name.split(b"\x00", 1)[0].decode("ascii", errors="replace")
        certs.append({"offset": pos, "name": name, "dsize": dsize})
        pos += MTK_HDR_SIZE + dsize
        if pos % 16:
            pos += 16 - (pos % 16)
    return certs


def parse_logo_table(payload: bytes) -> tuple:
    count, total = struct.unpack("<II", payload[:8])
    offsets = list(struct.unpack(f"<{count}I", payload[8:8 + 4 * count]))
    entries = []
    for i, off in enumerate(offsets):
        end = offsets[i + 1] if i + 1 < count else total
        blob = payload[off:end]
        raw = zlib.decompress(blob)
        dims = KNOWN_DIMS.get(len(raw))
        entries.append({
            "index": i,
            "offset": off,
            "zlen": len(blob),
            "raw_len": len(raw),
            "dims": dims,
            "blob": blob,
            "raw": raw,
        })
    return count, total, entries


def write_png_bgra(path: str, raw: bytes, width: int, height: int) -> None:
    """Write minimal RGBA PNG from BGRA8888 raw buffer (stdlib only)."""
    rows = []
    stride = width * 4
    for y in range(height):
        row = bytearray(1 + stride)
        row[0] = 0  # filter type None
        src = raw[y * stride:(y + 1) * stride]
        # BGRA -> RGBA
        row[1::4] = src[2::4]
        row[2::4] = src[1::4]
        row[3::4] = src[0::4]
        row[4::4] = src[3::4]
        rows.append(bytes(row))
    idat = zlib.compress(b"".join(rows), level=6)

    def chunk(tag: bytes, body: bytes) -> bytes:
        crc = zlib.crc32(tag + body) & 0xFFFFFFFF
        return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def cmd_inspect(args) -> int:
    with open(args.input, "rb") as f:
        data = f.read()
    hdr = parse_mtk_header(data)
    payload = data[MTK_HDR_SIZE:MTK_HDR_SIZE + hdr["dsize"]]
    count, total, entries = parse_logo_table(payload)
    certs = parse_trailing_certs(data, MTK_HDR_SIZE + hdr["dsize"])
    print(f"File: {args.input} ({len(data)} bytes)")
    print(f"MTK Header: {hdr}")
    print(f"Trailing MTK certs: {certs}")
    print(f"Logo Table: count={count}, total={total} bytes")
    for e in entries:
        dim_s = f"{e['dims'][0]}x{e['dims'][1]}" if e["dims"] else "unknown"
        sha = hashlib.sha256(e["raw"]).hexdigest()[:12]
        print(f"  [{e['index']:2d}] off=0x{e['offset']:06x} zlen={e['zlen']:6d} raw={e['raw_len']:7d} {dim_s:>9s} raw_sha={sha}")
    return 0


def cmd_unpack(args) -> int:
    with open(args.input, "rb") as f:
        data = f.read()
    hdr = parse_mtk_header(data)
    payload = data[MTK_HDR_SIZE:MTK_HDR_SIZE + hdr["dsize"]]
    count, total, entries = parse_logo_table(payload)
    os.makedirs(args.outdir, exist_ok=True)
    with open(os.path.join(args.outdir, "mtk_header.bin"), "wb") as f:
        f.write(data[:MTK_HDR_SIZE])
    manifest = {"header": hdr, "count": count, "entries": []}
    for e in entries:
        raw_name = f"logo_{e['index']:02d}.bgra"
        with open(os.path.join(args.outdir, raw_name), "wb") as f:
            f.write(e["raw"])
        png_name = None
        if e["dims"] and args.png:
            png_name = f"logo_{e['index']:02d}.png"
            write_png_bgra(os.path.join(args.outdir, png_name), e["raw"], e["dims"][0], e["dims"][1])
        manifest["entries"].append({
            "index": e["index"],
            "raw_file": raw_name,
            "png_file": png_name,
            "dims": e["dims"],
            "raw_len": e["raw_len"],
            "orig_zlen": e["zlen"],
            "raw_sha256": hashlib.sha256(e["raw"]).hexdigest(),
        })
    with open(os.path.join(args.outdir, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=2)
    print(f"Unpacked {count} images to {args.outdir} (PNG previews: {args.png})")
    return 0


def cmd_pack(args) -> int:
    with open(os.path.join(args.indir, "manifest.json")) as f:
        manifest = json.load(f)
    with open(os.path.join(args.indir, "mtk_header.bin"), "rb") as f:
        hdr_bytes = bytearray(f.read())
    blobs = []
    for entry in manifest["entries"]:
        with open(os.path.join(args.indir, entry["raw_file"]), "rb") as f:
            raw = f.read()
        blobs.append(zlib.compress(raw, level=9))
    count = len(blobs)
    off = 8 + 4 * count
    offsets = []
    for b in blobs:
        offsets.append(off)
        off += len(b)
    total = off
    payload = struct.pack("<II", count, total) + struct.pack(f"<{count}I", *offsets) + b"".join(blobs)
    struct.pack_into("<I", hdr_bytes, 4, len(payload))
    with open(args.output, "wb") as f:
        f.write(hdr_bytes)
        f.write(payload)
    print(f"Packed {count} images -> {args.output} ({MTK_HDR_SIZE + len(payload)} bytes)")
    return 0


def cmd_verify_roundtrip(args) -> int:
    with open(args.orig, "rb") as f:
        orig_data = f.read()
    with open(args.repacked, "rb") as f:
        new_data = f.read()
    orig_hdr = parse_mtk_header(orig_data)
    new_hdr = parse_mtk_header(new_data)
    c1, _, e1 = parse_logo_table(orig_data[MTK_HDR_SIZE:MTK_HDR_SIZE + orig_hdr["dsize"]])
    c2, _, e2 = parse_logo_table(new_data[MTK_HDR_SIZE:MTK_HDR_SIZE + new_hdr["dsize"]])
    if c1 != c2:
        print(f"FAIL: count mismatch {c1} != {c2}")
        return 1
    for a, b in zip(e1, e2):
        if a["raw"] != b["raw"]:
            print(f"FAIL: raw pixel mismatch at index {a['index']}")
            return 1
    print(f"PASS: lossless roundtrip verified across all {c1} images (pixel-identical BGRA8888, orig_payload={orig_hdr['dsize']} B, repacked_payload={new_hdr['dsize']} B)")
    return 0


def read_bgra_file(path: str, expected_len: int = 307200) -> bytes:
    """Read a 240x320 raw BGRA8888 file (or PNG via Pillow if installed)."""
    if path.lower().endswith(".png"):
        from PIL import Image
        im = Image.open(path).convert("RGBA")
        if im.size != (240, 320):
            raise ValueError(f"Expected 240x320 PNG, got {im.size}")
        rgba = im.tobytes()
        bgra = bytearray(len(rgba))
        bgra[0::4] = rgba[2::4]
        bgra[1::4] = rgba[1::4]
        bgra[2::4] = rgba[0::4]
        bgra[3::4] = rgba[3::4]
        return bytes(bgra)
    with open(path, "rb") as f:
        raw = f.read()
    if len(raw) != expected_len:
        raise ValueError(f"Expected {expected_len} bytes raw BGRA8888, got {len(raw)}")
    return raw


def cmd_replace_splash(args) -> int:
    """Replace ONLY entries 0 and 38 (main LK + kernel splash), preserving all other 40 assets."""
    with open(args.orig, "rb") as f:
        orig_data = f.read()
    orig_hdr = parse_mtk_header(orig_data)
    count, _, entries = parse_logo_table(orig_data[MTK_HDR_SIZE:MTK_HDR_SIZE + orig_hdr["dsize"]])
    if count <= 38:
        raise ValueError(f"Unexpected logo count {count} (need > 38)")
    new_bgra = read_bgra_file(args.splash, 307200)
    new_blob = zlib.compress(new_bgra, level=9)
    blobs = []
    for e in entries:
        if e["index"] in (0, 38):
            blobs.append(new_blob)
        else:
            blobs.append(e["blob"])  # Preserve exact original compressed bytes
    off = 8 + 4 * count
    offsets = []
    for b in blobs:
        offsets.append(off)
        off += len(b)
    payload = struct.pack("<II", count, off) + struct.pack(f"<{count}I", *offsets) + b"".join(blobs)
    hdr_bytes = bytearray(orig_data[:MTK_HDR_SIZE])
    struct.pack_into("<I", hdr_bytes, 4, len(payload))
    with open(args.output, "wb") as f:
        f.write(hdr_bytes)
        f.write(payload)
    print(f"Replaced entries [0, 38] -> {args.output} ({MTK_HDR_SIZE + len(payload)} bytes; 40 non-target assets preserved verbatim)")
    return 0


def cmd_verify_non_target(args) -> int:
    """Verify all 40 non-target assets (all except 0 and 38) are pixel-identical."""
    with open(args.orig, "rb") as f:
        orig_data = f.read()
    with open(args.modified, "rb") as f:
        mod_data = f.read()
    orig_hdr = parse_mtk_header(orig_data)
    mod_hdr = parse_mtk_header(mod_data)
    c1, _, e1 = parse_logo_table(orig_data[MTK_HDR_SIZE:MTK_HDR_SIZE + orig_hdr["dsize"]])
    c2, _, e2 = parse_logo_table(mod_data[MTK_HDR_SIZE:MTK_HDR_SIZE + mod_hdr["dsize"]])
    if c1 != c2:
        print(f"FAIL: count mismatch {c1} != {c2}")
        return 1
    changed = []
    for a, b in zip(e1, e2):
        if a["raw"] != b["raw"]:
            changed.append(a["index"])
            if a["index"] not in (0, 38):
                print(f"FAIL: non-target asset {a['index']} was modified!")
                return 1
    print(f"PASS: all {c1 - 2} non-target assets (charging, battery %, warnings) are pixel-identical; changed indices={changed}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="MediaTek LK logo.img offline tool")
    sub = p.add_subparsers(dest="cmd", required=True)
    sp = sub.add_parser("inspect")
    sp.add_argument("input")
    sp.set_defaults(func=cmd_inspect)

    sp = sub.add_parser("unpack")
    sp.add_argument("input")
    sp.add_argument("outdir")
    sp.add_argument("--png", action="store_true", help="Also emit PNG previews")
    sp.set_defaults(func=cmd_unpack)

    sp = sub.add_parser("pack")
    sp.add_argument("indir")
    sp.add_argument("output")
    sp.set_defaults(func=cmd_pack)

    sp = sub.add_parser("verify-roundtrip")
    sp.add_argument("orig")
    sp.add_argument("repacked")
    sp.set_defaults(func=cmd_verify_roundtrip)

    sp = sub.add_parser("replace-splash")
    sp.add_argument("orig")
    sp.add_argument("splash")
    sp.add_argument("output")
    sp.set_defaults(func=cmd_replace_splash)

    sp = sub.add_parser("verify-non-target")
    sp.add_argument("orig")
    sp.add_argument("modified")
    sp.set_defaults(func=cmd_verify_non_target)

    args = p.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

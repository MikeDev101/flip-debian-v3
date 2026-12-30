#!/usr/bin/env python3
"""Repack an existing Android boot.img with a new gzipped external ramdisk.

Reuses the exact kernel payload, load addresses, cmdline, and page size of the
source boot image without recompiling the kernel.
"""
import argparse
import gzip
import hashlib
import os
import struct
import subprocess
import tempfile


def align(n, p):
    return ((n + p - 1) // p) * p


def make_marker_cpio_gz(marker_name="etc/vortex-ext-initrd-marker",
                        marker_text="EXT_INITRD_OK\n"):
    with tempfile.TemporaryDirectory() as td:
        full = os.path.join(td, marker_name)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(marker_text)
        cpio = subprocess.check_output(
            ["sh", "-c", f"cd '{td}' && printf '%s\n' etc '{marker_name}' | cpio -o -H newc --quiet"]
        )
    return gzip.compress(cpio, compresslevel=9)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("src_img", help="Source verified boot.img (e.g. Kernel #106)")
    ap.add_argument("dst_img", help="Output repacked boot.img")
    args = ap.parse_args()

    raw = open(args.src_img, "rb").read()
    magic, ksz, kaddr, rsz, raddr, ssz, saddr, taddr, pgsz = struct.unpack("<8sIIIIIIII", raw[:40])
    assert magic == b"ANDROID!", f"Bad magic: {magic!r}"

    k_off = pgsz
    kernel = raw[k_off:k_off + ksz]
    new_rd = make_marker_cpio_gz()
    new_rsz = len(new_rd)

    # Update header with new ramdisk size and SHA-1 id
    hdr = bytearray(raw[:pgsz])
    struct.pack_into("<I", hdr, 16, new_rsz)
    h = hashlib.sha1()
    h.update(kernel); h.update(struct.pack("<I", ksz))
    h.update(new_rd); h.update(struct.pack("<I", new_rsz))
    h.update(b""); h.update(struct.pack("<I", ssz))
    hdr[576:576 + 20] = h.digest()

    out = bytearray(hdr)
    out += kernel + b"\x00" * (align(ksz, pgsz) - ksz)
    out += new_rd + b"\x00" * (align(new_rsz, pgsz) - new_rsz)
    with open(args.dst_img, "wb") as f:
        f.write(out)

    print(f"Repacked {args.dst_img}: ksz={ksz} (exact K106) new_rsz={new_rsz} total={len(out)} bytes")


if __name__ == "__main__":
    main()

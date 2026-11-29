#!/usr/bin/env python3
"""Give a custom boot/recovery image a valid AVB footer, the way the working
Magisk-patched boot had one; or name the partition an image's footer is for.

usage: avb-footer.py IMAGE STOCK_PARTITION_DUMP OUT
       avb-footer.py --name IMAGE        prints the partition its footer's hash descriptor names
                                         (nothing, exit 1, when it has no AVB footer)

The phone's LK reads the AVB footer in the last 64 bytes of the partition. A stale
stock footer that points into the middle of a larger custom image makes LK parse
garbage as vbmeta (fatal even when unlocked -> boot loop). We instead copy the
stock, still correctly signed vbmeta blob right after our image and write a footer
pointing at it: signature valid, hash mismatch -> allowed on an unlocked (orange)
bootloader, exactly like Magisk. OUT is the full partition size (write all of it).

The vbmeta names the partition it verifies. LK resets, even unlocked, when the image in a partition carries
another partition's vbmeta: a boot image written to recovery loops in the bootloader (seen on a 4058G). So an
image is made for one partition, from that partition's stock dump, and writers check it with --name.
"""
import struct
import sys


def footer(data):
    """(original size, vbmeta offset, vbmeta size) from an AVB footer, or None."""
    foot = data[-64:]
    if len(data) < 64 or foot[:4] != b"AVBf":
        return None
    _maj, _min, orig, vbo, vbs = struct.unpack(">IIQQQ", foot[4:36])
    return orig, vbo, vbs


def partition_name(data):
    """The partition the first hash descriptor of the footer's vbmeta names, or None."""
    f = footer(data)
    if not f:
        return None
    vb = data[f[1]:f[1] + f[2]]
    if vb[:4] != b"AVB0" or len(vb) < 256:
        return None
    auth, aux = struct.unpack(">QQ", vb[12:28])
    doff, dsize = struct.unpack(">QQ", vb[96:112])
    start = 256 + auth + doff
    pos, end = start, min(start + dsize, 256 + auth + aux, len(vb))
    while pos + 16 <= end:
        tag, following = struct.unpack(">QQ", vb[pos:pos + 16])
        if tag == 2:                                   # hash descriptor
            name_len = struct.unpack(">I", vb[pos + 56:pos + 60])[0]
            return vb[pos + 132:pos + 132 + name_len].decode("ascii", "replace")
        pos += 16 + following
    return None


def main(argv):
    if len(argv) == 2 and argv[0] == "--name":
        with open(argv[1], "rb") as f:
            name = partition_name(f.read())
        if name is None:
            return 1
        print(name)
        return 0
    if len(argv) != 3:
        sys.exit(__doc__.split("\n\n")[1])
    img_path, stock_path, out_path = argv
    stock = open(stock_path, "rb").read()
    part_size = len(stock)
    f = footer(stock)
    assert f, "stock dump has no AVB footer"
    vbmeta = stock[f[1]:f[1] + f[2]]
    assert vbmeta[:4] == b"AVB0", "stock vbmeta blob not found"

    img = open(img_path, "rb").read()
    orig = len(img)
    vb_off = (orig + 4095) // 4096 * 4096
    assert vb_off + len(vbmeta) + 64 <= part_size, "image too large for the partition"

    out = bytearray(part_size)
    out[:orig] = img
    out[vb_off:vb_off + len(vbmeta)] = vbmeta
    out[-64:] = b"AVBf" + struct.pack(">IIQQQ", 1, 0, orig, vb_off, len(vbmeta)) + b"\0" * 28
    open(out_path, "wb").write(out)
    print(f"{out_path}: image {orig} bytes, vbmeta {len(vbmeta)} @ {vb_off}, partition {part_size}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

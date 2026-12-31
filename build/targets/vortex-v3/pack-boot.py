#!/usr/bin/env python3
"""Pack the Vortex V3's boot image, all 24 MiB of boot_a: pack-boot.py IMAGE_GZ RAMDISK LOADER_DTB OUTPUT [STOCK_BOOT]

Everything the boot loader (LK) wants around the kernel is made here: the header, the device tree table and the signature
block. LOADER_DTB is boot-loader.dts, compiled. With STOCK_BOOT, the boot_a partition of a phone as stock Android had it,
the device tree and the signature block are copied from that instead."""
import gzip
import struct
import sys
from hashlib import sha1, sha256
from pathlib import Path

PARTITION, PAGE = 0x1800000, 2048
KERNEL, RAMDISK, TAGS = 0x40200000, 0x45000000, 0x44000000
KERNEL_END, RAMDISK_END = 0x41e00000, 0x48000000      # the boot loader's own memory begins there
COMMAND = b"bootopt=64S3,32S1,64S1 buildvariant=user"  # the last 64S1: start the kernel in 64-bit mode
OS_VERSION = 11 << 25 | (2022 - 2000) << 4 | 12        # Android 11, patches of 2022-12: what this phone's stock header says


def pad(data, size=PAGE):
    return data.ljust((len(data) + size - 1) // size * size, b"\0")


def stock_parts(path):
    """(device tree, signature block) of a stock boot_a."""
    stock = Path(path).read_bytes()
    if len(stock) != PARTITION or stock[:8] != b"ANDROID!" or stock[-64:-60] != b"AVBf":
        sys.exit("%s is not a whole boot_a partition" % path)
    kernel, _, ramdisk = struct.unpack_from("<3I", stock, 8)
    table = PAGE + len(pad(bytes(kernel))) + len(pad(bytes(ramdisk)))
    magic, _, _, _, count, entry = struct.unpack_from(">6I", stock, table)
    size, offset = struct.unpack_from(">2I", stock, table + entry)
    meta, meta_size = struct.unpack_from(">2Q", stock, PARTITION - 44)
    if magic != 0xd7b7ab1e or count != 1 or stock[meta:meta + 4] != b"AVB0":
        sys.exit("%s has another layout than a Vortex V3's boot_a" % path)
    return stock[table + offset:table + offset + size], stock[meta:meta + meta_size]


def signature_block(boot):
    """An Android Verified Boot block (vbmeta) with the image's hash and no signature.

    The stock key signs only stock images. An unlocked phone goes on without a valid signature, but the block has to be
    there and well-formed: without one the boot loader stops."""
    salt = sha256(b"vortex-v3").digest()
    digest = sha256(salt + boot).digest()
    name = b"boot"
    body = struct.pack(">Q32s4I60x", len(boot), b"sha256", len(name), len(salt), len(digest), 0) + name + salt + digest
    body = pad(body, 8)
    descriptor = struct.pack(">2Q", 2, len(body)) + body
    auxiliary = pad(descriptor, 64)
    header = struct.pack(">4s2I2QI", b"AVB0", 1, 0, 0, len(auxiliary), 0)      # no authentication block, algorithm "none"
    header += struct.pack(">10Q", 0, 0, 0, 0, len(descriptor), 0, len(descriptor), 0, 0, len(descriptor))
    header += struct.pack(">QI4x48s", 0, 0, b"vortex-v3 pack-boot")
    return header.ljust(256, b"\0") + auxiliary


if len(sys.argv) not in (5, 6):
    sys.exit(__doc__)
compressed, ramdisk, fdt = (Path(name).read_bytes() for name in sys.argv[1:4])
output = Path(sys.argv[4])
vbmeta = None
if len(sys.argv) == 6:
    fdt, vbmeta = stock_parts(sys.argv[5])
raw = gzip.decompress(compressed)
if raw[56:60] != b"ARM\x64":
    sys.exit("the kernel lacks the arm64 Image header")
text_offset, image_size = struct.unpack_from("<2Q", raw, 8)
if (KERNEL - text_offset) % 0x200000 or not image_size or KERNEL + max(image_size, len(raw)) > KERNEL_END:
    sys.exit("the kernel does not fit where the boot loader unpacks it")
if RAMDISK + len(ramdisk) > RAMDISK_END:
    sys.exit("the ramdisk does not fit below 0x%x" % RAMDISK_END)
if fdt[:4] != b"\xd0\x0d\xfe\xed" or struct.unpack_from(">I", fdt, 4)[0] != len(fdt):
    sys.exit("the boot loader's device tree is not one")

table = struct.pack(">8I", 0xd7b7ab1e, 64 + len(fdt), 32, 32, 1, 32, PAGE, 0) + struct.pack(">2I24x", len(fdt), 64) + fdt
kernel = compressed + pad(fdt, 4)        # the boot loader finds the end of the compressed kernel by the tree behind it
image_id = sha1()
for part in (kernel, ramdisk, b"", b"", table):
    image_id.update(part + struct.pack("<I", len(part)))
header = struct.pack("<8s10I", b"ANDROID!", len(kernel), KERNEL, len(ramdisk), RAMDISK, 0, 0, TAGS, PAGE, 2, OS_VERSION)
header += struct.pack("<16s512s32s1024s", b"", COMMAND, image_id.digest(), b"")
header += struct.pack("<IQIIQ", 0, 0, 1660, len(table), TAGS)
boot = b"".join(map(pad, (header, kernel, ramdisk, table)))

# boot is a chained partition: the boot loader finds the signature block through the footer in the partition's last 64 bytes
vbmeta = vbmeta or signature_block(boot)
offset = len(pad(boot, 4096))
if offset + len(vbmeta) > PARTITION - 4096:
    sys.exit("the boot image does not fit boot_a (24 MiB)")
footer = struct.pack(">4s2I3Q28x", b"AVBf", 1, 0, len(boot), offset, len(vbmeta))
output.write_bytes((pad(boot, 4096) + vbmeta).ljust(PARTITION - 64, b"\0") + footer)
print("%s: kernel %d, ramdisk %d, device tree %d bytes; %d of %d bytes used" % (
    output, len(kernel), len(ramdisk), len(fdt), offset + len(vbmeta), PARTITION))

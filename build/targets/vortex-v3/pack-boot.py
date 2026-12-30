#!/usr/bin/env python3
"""Package the AArch64 smoke-test Image using the verified V3 boot header."""
import gzip
from hashlib import sha1
from pathlib import Path
import struct
import sys


def aligned(size, page):
    return (size + page - 1) // page * page


if len(sys.argv) not in (4, 5):
    raise SystemExit("Usage: pack-v3-arm64-boot STOCK_BOOT IMAGE_GZ OUTPUT_BOOT [RAMDISK_CPIO_GZ]")

stock_path, kernel_path, output = map(Path, sys.argv[1:4])
ext_ramdisk_path = Path(sys.argv[4]) if len(sys.argv) == 5 else None
stock = stock_path.read_bytes()
compressed = kernel_path.read_bytes()
raw = gzip.decompress(compressed)
if raw[56:60] != b"ARM\x64":
    raise SystemExit("Kernel lacks the AArch64 Image header")
text_offset, image_size = struct.unpack_from("<2Q", raw, 8)
kernel_addr = 0x40200000
if ((kernel_addr - text_offset) % 0x200000 or not image_size
        or kernel_addr + max(image_size, len(raw)) > 0x41e00000):
    raise SystemExit("AArch64 Image does not fit the selected LK load window")

old_kernel, _, old_ramdisk, ramdisk_addr, second, _, tags, page, version = (
    struct.unpack_from("<9I", stock, 8)
)
recovery_size, _, header_size, dtb_size, dtb_addr = struct.unpack_from("<IQIIQ", stock, 1632)
if (stock[:8] != b"ANDROID!" or version != 2 or page != 2048 or second
        or recovery_size or header_size != 1660 or ramdisk_addr != 0x45000000
        or tags != 0x44000000 or dtb_addr != tags):
    raise SystemExit("Stock boot header does not match the observed Vortex V3 layout")

dtb_offset = page + aligned(old_kernel, page) + aligned(old_ramdisk, page)
table = stock[dtb_offset:dtb_offset + dtb_size]
magic, table_size, _, entry_size, count, entry_offset, _, _ = struct.unpack_from(">8I", table)
if magic != 0xd7b7ab1e or table_size != dtb_size or count != 1 or entry_size != 32:
    raise SystemExit("Expected the V3 stock single-entry DT table")
fdt_size, fdt_offset = struct.unpack_from(">2I", table, entry_offset)
fdt = table[fdt_offset:fdt_offset + fdt_size]
if len(fdt) != fdt_size or fdt[:4] != b"\xd0\x0d\xfe\xed":
    raise SystemExit("Invalid FDT in the V3 boot header")

if ext_ramdisk_path is not None:
    ramdisk = ext_ramdisk_path.read_bytes()
    if ramdisk_addr + len(ramdisk) > 0x48000000:
        raise SystemExit("External ramdisk exceeds safe 0x45000000..0x48000000 window")
else:
    # The Linux Image contains its own initramfs. LK still receives a valid external cpio.
    trailer = b"070701" + b"".join(f"{n:08x}".encode() for n in (
        0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 11, 0,
    )) + b"TRAILER!!!\0"
    ramdisk = gzip.compress(trailer.ljust(aligned(len(trailer), 4), b"\0"), mtime=0)
# Older MT6739 LK revisions find a trailing FDT while delimiting Image.gz.
kernel = compressed + fdt.ljust(aligned(len(fdt), 4), b"\0")
header = bytearray(stock[:page])
cmdline = bytes(header[64:576]).split(b"\0", 1)[0]
old_bootopt = b"bootopt=64S3,32S1,32S1"
if cmdline.count(old_bootopt) != 1:
    raise SystemExit("Expected the captured 32-bit V3 boot option")
cmdline = cmdline.replace(old_bootopt, b"bootopt=64S3,32S1,64S1")
header[64:576] = cmdline.ljust(512, b"\0")
struct.pack_into("<3I", header, 8, len(kernel), kernel_addr, len(ramdisk))
image_id = sha1()
for component in (kernel, ramdisk, b"", b"", table):
    image_id.update(component)
    image_id.update(struct.pack("<I", len(component)))
header[576:608] = image_id.digest().ljust(32, b"\0")
boot = header + b"".join(c.ljust(aligned(len(c), page), b"\0") for c in (kernel, ramdisk, table))
# The boot loader reads the AVB footer at the end of boot_a and the vbmeta it points to (boot is a chained partition).
# Unlocked, a hash mismatch is allowed, but a vbmeta it cannot read stops the boot (ASSERT g_boot_info.hdr_loaded, a
# loop until a full image repairs it). So the image fills the partition and carries the stock vbmeta, unchanged, after
# the boot data, with a footer that points to it: the boot loader then sees the same as with stock Android.
PARTITION = 0x1800000
footer = stock[-64:]
if len(stock) != PARTITION or footer[:4] != b"AVBf":
    raise SystemExit("The stock boot image is not the full partition with its AVB footer")
vbmeta_offset, vbmeta_size = struct.unpack_from(">2Q", footer, 20)
vbmeta = stock[vbmeta_offset:vbmeta_offset + vbmeta_size]
if vbmeta[:4] != b"AVB0" or len(vbmeta) != vbmeta_size:
    raise SystemExit("The stock AVB footer does not point to a vbmeta image")
offset = aligned(len(boot), 4096)
if offset + vbmeta_size > PARTITION - 4096:
    raise SystemExit("Candidate exceeds the verified 24 MiB boot partition")
footer = bytearray(footer)
struct.pack_into(">3Q", footer, 12, len(boot), offset, vbmeta_size)
boot = bytes(boot).ljust(offset, b"\0") + vbmeta
boot = boot.ljust(PARTITION - 64, b"\0") + bytes(footer)
output.write_bytes(boot)
print(f"{output}: {len(boot):,} bytes, AArch64 Image at 0x{kernel_addr:08x}")

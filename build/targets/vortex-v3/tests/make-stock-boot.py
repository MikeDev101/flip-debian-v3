#!/usr/bin/env python3
"""A stand-in for the stock boot_a partition of a Vortex V3, for building without a phone (CI): make-stock-boot.py OUTPUT

It has the layout pack-boot.py requires (Android boot header 2, one-entry device tree table, AVB footer and vbmeta), and
nothing of the stock firmware in it. An image packed with it proves the layout; it is not for a phone: the boot loader
would find no usable device tree table and no signature block."""
import struct
import sys

PAGE, PARTITION = 2048, 0x1800000


def pad(data, size=PAGE):
    return data.ljust((len(data) + size - 1) // size * size, b"\0")


# the smallest valid FDT: an empty root node
structure = struct.pack(">4I", 1, 0, 2, 9)
fdt = struct.pack(">10I", 0xd00dfeed, 56 + len(structure), 56, 56 + len(structure), 40, 17, 16, 0, 0, len(structure))
fdt += bytes(16) + structure
table = struct.pack(">8I", 0xd7b7ab1e, 64 + len(fdt), 32, 32, 1, 32, PAGE, 0)
table += struct.pack(">8I", len(fdt), 64, 0, 0, 0, 0, 0, 0) + fdt

kernel, ramdisk = b"not a kernel", b"not a ramdisk"
header = bytearray(PAGE)
header[:8] = b"ANDROID!"
struct.pack_into("<9I", header, 8, len(kernel), 0x40008000, len(ramdisk), 0x45000000, 0, 0, 0x44000000, PAGE, 2)
command = b"bootopt=64S3,32S1,32S1 buildvariant=user"
header[64:64 + len(command)] = command
struct.pack_into("<IQIIQ", header, 1632, 0, 0, 1660, len(table), 0x44000000)
boot = bytes(header) + pad(kernel) + pad(ramdisk) + pad(table)
offset = (len(boot) + 4095) // 4096 * 4096
vbmeta = b"AVB0" + b"stand-in, not signed".ljust(508, b"\0")
footer = struct.pack(">4s2I3Q", b"AVBf", 1, 0, len(boot), offset, len(vbmeta)).ljust(64, b"\0")
with open(sys.argv[1], "wb") as output:
    output.write((boot.ljust(offset, b"\0") + vbmeta).ljust(PARTITION - 64, b"\0") + footer)

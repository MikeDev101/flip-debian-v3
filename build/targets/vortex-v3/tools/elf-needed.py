#!/usr/bin/env python3
"""The shared libraries a little-endian ELF program or library asks for (DT_NEEDED), one per line: elf-needed.py FILE"""
import struct
import sys

data = open(sys.argv[1], "rb").read()
if data[:4] != b"\x7fELF" or data[5] != 1:
    sys.exit("%s is not a little-endian ELF file" % sys.argv[1])
wide = data[4] == 2
word, dynamic = ("Q", "<qQ") if wide else ("I", "<iI")
offset, = struct.unpack_from("<" + word, data, 32 if wide else 28)
size, count = struct.unpack_from("<2H", data, 54 if wide else 42)
segments = []
for n in range(count):
    at = offset + n * size
    if wide:
        kind, _, start, address, _, length = struct.unpack_from("<2I4Q", data, at)
    else:
        kind, start, address, _, length = struct.unpack_from("<5I", data, at)
    segments.append((kind, start, address, length))
entries = []
for kind, start, _, length in segments:
    if kind == 2:                                   # PT_DYNAMIC
        entries = [struct.unpack_from(dynamic, data, at) for at in range(start, start + length, struct.calcsize(dynamic))]
strings = next((value for tag, value in entries if tag == 5), None)
for tag, value in entries:
    if tag == 0:
        break
    if tag == 1:
        base = next(start + strings - address for kind, start, address, length in segments
                    if kind == 1 and address <= strings < address + length)
        print(data[base + value:data.index(b"\0", base + value)].decode())

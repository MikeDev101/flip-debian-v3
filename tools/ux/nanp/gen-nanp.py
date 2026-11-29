#!/usr/bin/python3 -B
"""Build nanp.bin (caller location for +1 numbers) from libphonenumber resources/geocoding/en/1.txt (Apache 2.0).

Format (little endian): "NANP1\\0\\0\\0", u32 n_entries, u32 n_strings, then n_entries × {u32 key, u16 str},
then n_strings × u32 offset, then NUL-terminated UTF-8 strings. key = (digits_len << 28) | int(digits),
entries sorted by key. usage: gen-nanp.py en/1.txt nanp.bin
"""
import struct
import sys

src, out = sys.argv[1], sys.argv[2]
entries, strings, index = [], [], {}
for line in open(src, encoding="utf-8"):
    line = line.strip()
    if not line or line.startswith("#") or "|" not in line:
        continue
    prefix, place = line.split("|", 1)
    if not prefix.isdigit() or not 4 <= len(prefix) <= 7 or not place:
        continue
    if place not in index:
        index[place] = len(strings)
        strings.append(place)
    entries.append(((len(prefix) << 28) | int(prefix), index[place]))
entries.sort()
blob = bytearray()
offs = []
for s in strings:
    offs.append(len(blob))
    blob += s.encode("utf-8") + b"\0"
with open(out, "wb") as f:
    f.write(b"NANP1\0\0\0" + struct.pack("<II", len(entries), len(strings)))
    for k, i in entries:
        f.write(struct.pack("<IH", k, i))
    for o in offs:
        f.write(struct.pack("<I", o))
    f.write(blob)
print("%d entries, %d places, %d bytes" % (len(entries), len(strings), 16 + 6 * len(entries) + 4 * len(offs) + len(blob)))

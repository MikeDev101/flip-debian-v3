#!/usr/bin/env python3
"""Development: unpack a modem log written by stock emdlogger1 (scripts/vortex-mdlog-stock.sh) into its DHL stream.

  scripts/vortex-mdlog-decode.py LOG.muxz[.tmp] OUT.raw [--strings OUT.txt]

The .muxz file (format worked out from the phone's own logs, 2026-12-23): "MUZ\\x1a" and tagged header fields
(platform, build, modem version, start time), a second "MUZ\\x1a", then chunks of [u24 raw length][u24 packed
length][Snappy block]. Unpacked, the stream is records "ACCA 00FF" + u16 + DHL frames (magic ACDBCFE5); the modem's
string traces (kal_prompt_trace with a format already filled in) are readable in it, the index traces need the MDDB.
A chunk still being written (a .tmp log) is left out. --strings writes the printable runs of 8 bytes or more.
What comes out holds the modem's traces, which can name the network and the SIM: it stays out of Git.
"""
import re
import sys


def varint(d, i):
    v = s = 0
    while True:
        b = d[i]
        i += 1
        v |= (b & 0x7F) << s
        s += 7
        if b < 0x80:
            return v, i


def snappy(d, i):
    """One Snappy block (its length varint first) from d[i:]: (data, end)."""
    n, i = varint(d, i)
    out = bytearray()
    while len(out) < n:
        t = d[i]
        i += 1
        kind = t & 3
        if kind == 0:
            length = t >> 2
            if length >= 60:
                nb = length - 59
                length = int.from_bytes(d[i:i + nb], "little")
                i += nb
            length += 1
            out += d[i:i + length]
            i += length
            continue
        if kind == 1:
            length = ((t >> 2) & 7) + 4
            off = ((t >> 5) << 8) | d[i]
            i += 1
        elif kind == 2:
            length = (t >> 2) + 1
            off = d[i] | d[i + 1] << 8
            i += 2
        else:
            length = (t >> 2) + 1
            off = int.from_bytes(d[i:i + 4], "little")
            i += 4
        if not 0 < off <= len(out):
            raise ValueError("bad copy offset %d at %#x" % (off, i))
        p = len(out) - off
        for k in range(length):
            out.append(out[p + k])
    if len(out) != n:
        raise ValueError("block longer than its length at %#x" % i)
    return bytes(out), i


def muz_stream(d):
    if d[:4] != b"MUZ\x1a":
        raise ValueError("not a MUZ log")
    i = d.index(b"MUZ\x1a", 4) + 4
    out = bytearray()
    chunks = 0
    while i + 6 <= len(d):
        raw = int.from_bytes(d[i:i + 3], "little")
        packed = int.from_bytes(d[i + 3:i + 6], "little")
        i += 6
        if i + packed > len(d):
            break
        try:
            data, end = snappy(d, i)
        except (ValueError, IndexError) as e:   # a log copied while emdlogger1 wrote it can end damaged
            print("chunk %d at %#x is damaged (%s); stopped there" % (chunks, i, e), file=sys.stderr)
            break
        if len(data) != raw or end != i + packed:
            print("chunk %d at %#x does not match its lengths; stopped there" % (chunks, i), file=sys.stderr)
            break
        out += data
        i = end
        chunks += 1
    return bytes(out), chunks


def main():
    if len(sys.argv) not in (3, 5) or (len(sys.argv) == 5 and sys.argv[3] != "--strings"):
        sys.exit(__doc__.strip().splitlines()[2].strip())
    stream, chunks = muz_stream(open(sys.argv[1], "rb").read())
    open(sys.argv[2], "wb").write(stream)
    print("%d chunks, %d bytes, %d DHL frames" % (chunks, len(stream), stream.count(b"\xac\xdb\xcf\xe5")))
    if len(sys.argv) == 5:
        with open(sys.argv[4], "w") as f:
            for m in re.finditer(rb"[\x20-\x7e]{8,}", stream):
                f.write(m.group().decode() + "\n")


if __name__ == "__main__":
    main()

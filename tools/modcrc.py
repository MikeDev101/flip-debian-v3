#!/usr/bin/env python3
"""Kernel symbol CRC checks for module compatibility with the stock kernel.

  modcrc.py dump MOD.ko...                print "crc symbol" from __versions
  modcrc.py compare Module.symvers MOD.ko...
        compare the CRCs the stock vendor modules were built against (and the
        running stock kernel accepted) with a locally built Module.symvers.
"""
import struct
import sys


def versions(path):
    data = open(path, "rb").read()
    assert data[:4] == b"\x7fELF" and data[4] == 1, "32-bit ELF expected"
    shoff, = struct.unpack_from("<I", data, 0x20)
    shentsize, shnum, shstrndx = struct.unpack_from("<HHH", data, 0x2E)
    secs = [struct.unpack_from("<IIIIIIIIII", data, shoff + i * shentsize) for i in range(shnum)]
    stroff = secs[shstrndx][4]

    def name(off):
        end = data.index(b"\0", stroff + off)
        return data[stroff + off:end].decode()

    out = {}
    for s in secs:
        if name(s[0]) == "__versions":
            off, size = s[4], s[5]
            for i in range(off, off + size, 64):  # struct modversion_info {ulong crc; char name[60]}
                crc, = struct.unpack_from("<I", data, i)
                sym = data[i + 4:i + 64].split(b"\0")[0].decode()
                out[sym] = crc
    return out


def main():
    cmd = sys.argv[1]
    if cmd == "dump":
        for p in sys.argv[2:]:
            for sym, crc in sorted(versions(p).items()):
                print(f"0x{crc:08x} {sym}")
    elif cmd == "compare":
        symvers = {}
        for line in open(sys.argv[2]):
            f = line.split()
            if len(f) >= 2:
                symvers[f[1]] = int(f[0], 16)
        ref = {}
        for p in sys.argv[3:]:
            ref.update(versions(p))
        match = [s for s in ref if s in symvers and symvers[s] == ref[s]]
        diff = [s for s in ref if s in symvers and symvers[s] != ref[s]]
        missing = [s for s in ref if s not in symvers]
        print(f"reference symbols: {len(ref)}  match: {len(match)}  differ: {len(diff)}  not exported here: {len(missing)}")
        for s in sorted(diff):
            print(f"  DIFF {s}: stock 0x{ref[s]:08x} local 0x{symvers[s]:08x}")
        for s in sorted(missing)[:40]:
            print(f"  MISSING {s}")


if __name__ == "__main__":
    main()

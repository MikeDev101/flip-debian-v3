#!/usr/bin/env python3
"""Make a MIPS16 analysis ELF from unpacked md1rom + stock CATI DbgInfo.

Usage: md1-symbols.py ROM DBGINFO OUTPUT.elf [NAME_SUBSTRING ...]
Outputs are analysis files only. No repacking or device writes.
GNU MIPS objdump then resolves function names and decodes MIPS16 correctly.
Other ISA / RAM-overlay functions may need a separate mapping.
"""
from pathlib import Path
import re
import struct
import sys

BASE = 0x90000000


def symbols(data):
    """CATI function records: NUL-terminated name, LE start, LE end."""
    if not data.startswith(b"CATICTNR"):
        raise ValueError("not a stock CATI debug-info container")
    found = set()
    for match in re.finditer(rb"[A-Za-z_][A-Za-z_0-9.$@]*\x00", data):
        at = match.end()
        if at + 8 > len(data):
            continue
        start, end = struct.unpack_from("<II", data, at)
        if BASE <= start < end <= 0x98000000 and end - start <= 0x100000 and not start % 2:
            found.add((start, end, match[0][:-1].decode("ascii")))
    return sorted(found)


def make_elf(rom, records):
    names = b"\0.text\0.symtab\0.strtab\0.shstrtab\0.MIPS.abiflags\0"
    strings = bytearray(b"\0")
    syms = bytearray(16)
    for start, end, name in records:
        if not BASE <= start < end <= BASE + len(rom):
            continue
        offset = len(strings)
        strings.extend(name.encode() + b"\0")
        # STO_MIPS16 tells binutils to use the 16-bit decoder for this function.
        syms.extend(struct.pack("<IIIBBH", offset, start, end-start, 0x12, 0xf0, 1))
    offset = 52
    textoff = offset
    offset = (offset + len(rom) + 3) & ~3
    symoff = offset
    offset += len(syms)
    stroff = offset
    offset += len(strings)
    shstroff = offset
    offset = (offset + len(names) + 7) & ~7
    abioff = offset
    # MIPS32r2 + MIPS16 + MIPS16e2. Without ASE0x4000 objdump silently
    # decodes extended ANDI/ORI/XORI and conditional moves as other opcodes.
    abi = struct.pack("<H6B4I", 0, 32, 2, 1, 0, 0, 0, 0, 0x4400, 0, 0)
    offset += len(abi)
    shoff = offset
    head = struct.pack("<16sHHIIIIIHHHHHH", b"\x7fELF\x01\x01\x01"+bytes(9),
                       2, 8, 1, BASE, 0, shoff, 0x74001000, 52, 0, 0, 40, 6, 4)
    sections = bytes(40)
    sections += struct.pack("<10I", 1, 1, 6, BASE, textoff, len(rom), 0, 0, 4, 0)
    sections += struct.pack("<10I", 7, 2, 0, 0, symoff, len(syms), 3, 1, 4, 16)
    sections += struct.pack("<10I", 15, 3, 0, 0, stroff, len(strings), 0, 0, 1, 0)
    sections += struct.pack("<10I", 23, 3, 0, 0, shstroff, len(names), 0, 0, 1, 0)
    sections += struct.pack("<10I", names.index(b".MIPS.abiflags"), 0x7000002a,
                            2, 0, abioff, len(abi), 0, 0, 8, 0)
    output = bytearray(shoff + len(sections))
    for pos, data in ((0, head), (textoff, rom), (symoff, syms),
                      (stroff, strings), (shstroff, names), (abioff, abi), (shoff, sections)):
        output[pos:pos+len(data)] = data
    return output


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    source, debug, destination = map(Path, sys.argv[1:4])
    if destination.resolve() in (source.resolve(), debug.resolve()):
        sys.exit("output must differ from both source files")
    rom = source.read_bytes()
    records = symbols(debug.read_bytes())
    if not records:
        sys.exit("no valid function records found")
    destination.write_bytes(make_elf(rom, records))
    print(f"{len(records)} debug symbols; analysis ELF: {destination}")
    for start, end, name in records:
        if any(term.lower() in name.lower() for term in sys.argv[4:]):
            print(f"{start:08x} {end:08x} {name}")


if __name__ == "__main__":
    main()

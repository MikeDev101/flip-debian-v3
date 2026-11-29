#!/usr/bin/env python3
"""Find candidate MIPS16 JAL/JALX callers in unpacked modem ROM.

Usage: md1-xrefs.py ROM DBGINFO EXACT_FUNCTION_NAME [...]
Validate candidates in the symbolized ELF: data in literal pools can resemble
instructions. This tool performs no device writes.
"""
from pathlib import Path
import array
import bisect
import importlib.util
import sys


def main():
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    spec = importlib.util.spec_from_file_location(
        "md1_symbols", Path(__file__).with_name("md1-symbols.py"))
    symbols = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(symbols)
    rom, debug = map(Path, sys.argv[1:3])
    records = symbols.symbols(debug.read_bytes())
    starts = [start for start, end, name in records]
    targets = {start: name for start, end, name in records if name in sys.argv[3:]}
    words = array.array("H", rom.read_bytes())
    if sys.byteorder != "little":
        words.byteswap()
    for index in range(len(words)-1):
        high = words[index]
        if high & 0xf800 != 0x1800:
            continue
        target = 0x90000000 | ((((high & 31) << 21) |
                  ((high & 0x3e0) << 11) | words[index+1]) << 2)
        if target not in targets:
            continue
        pc = 0x90000000 + index*2
        record = bisect.bisect_right(starts, pc)-1
        if record < 0:
            continue
        start, end, name = records[record]
        if start <= pc < end:
            print(f"{pc:08x} {name}+{pc-start:#x} -> {targets[target]}")


if __name__ == "__main__":
    main()

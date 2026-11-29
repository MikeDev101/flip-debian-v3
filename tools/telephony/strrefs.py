#!/usr/bin/env python3
"""Find code that references given strings in a 32-bit ARM/Thumb PIE ELF
(Android vendor binaries) and print the surrounding disassembly.

usage: strrefs.py BINARY 'substring' [...]   (needs capstone; ~/flip2/.venv)

Thumb PIE builds string addresses as: ldr rX,[pc,#imm] ; ... ; add rX, pc
=> addr = literal + (address of the add + 4). We track the last literal loaded
into each register and resolve it at the `add rX, pc`. Calls to PLT stubs are
annotated with the imported symbol name.
"""
import re
import struct
import subprocess
import sys

import capstone as cs

path = sys.argv[1]
wanted = sys.argv[2:]
data = open(path, "rb").read()

# sections
sh = subprocess.run(["readelf", "-SW", path], capture_output=True, text=True).stdout
secs = {}
for m in re.finditer(r"\]\s+(\S+)\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)", sh):
    secs[m.group(1)] = (int(m.group(2), 16), int(m.group(3), 16), int(m.group(4), 16))
text_va, text_off, text_sz = secs[".text"]

def va2off(va):
    for va0, off, sz in secs.values():
        if va0 <= va < va0 + sz and off:
            return va - va0 + off
    return None

def cstr(va):
    o = va2off(va)
    if o is None:
        return None
    e = data.find(b"\0", o)
    s = data[o:e]
    return s.decode("latin1") if s and all(32 <= c < 127 or c in (9, 10) for c in s) else None

# PLT names
rel = subprocess.run(["readelf", "-rW", path], capture_output=True, text=True).stdout
names = [l.split()[4].split("@")[0] for l in rel.splitlines() if "JUMP_SLOT" in l]
plt = secs.get(".plt", (0, 0, 0))[0]
pltmap = {plt + 0x20 + 16 * i: n for i, n in enumerate(names)}

md = cs.Cs(cs.CS_ARCH_ARM, cs.CS_MODE_THUMB)
md.detail = True
md.skipdata = True          # literal pools are inline in .text
code = data[text_off:text_off + text_sz]
insns = list(md.disasm(code, text_va))
lit = {}           # reg -> literal value
hits = []
for i, ins in enumerate(insns):
    if ins.mnemonic.startswith("ldr") and "[pc" in ins.op_str:
        m = re.match(r"(r\d+|ip|lr|sb|sl|fp), \[pc, #(-?0x[0-9a-f]+|-?\d+)\]", ins.op_str)
        if m:
            base = (ins.address + 4) & ~3
            o = va2off(base + int(m.group(2), 0))
            if o is not None:
                lit[m.group(1)] = struct.unpack_from("<I", data, o)[0]
    m = re.match(r"(r\d+|ip|lr|sb|sl|fp), pc$", ins.op_str)
    if ins.mnemonic.startswith("add") and m and m.group(1) in lit:
        va = (lit[m.group(1)] + ins.address + 4) & 0xffffffff
        s = cstr(va)
        if s and any(w in s for w in wanted):
            hits.append((i, s))

for i, s in hits:
    print(f"==== {insns[i].address:#x}  \"{s}\"")
    for ins in insns[max(0, i - 14): i + 10]:
        extra = ""
        m = re.match(r"#?(0x[0-9a-f]+)$", ins.op_str)
        if ins.mnemonic in ("bl", "blx") and m and int(m.group(1), 16) in pltmap:
            extra = f"   ; {pltmap[int(m.group(1), 16)]}"
        print(f"  {ins.address:#07x}  {ins.mnemonic:8s} {ins.op_str}{extra}")

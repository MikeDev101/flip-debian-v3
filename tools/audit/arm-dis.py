#!/usr/bin/python3 -B
"""ARM disassembly of a range of a stock 32-bit vendor library, readable enough to trace behaviour:
pc-relative string literals (log messages), PLT targets and exported local symbols are resolved and demangled.

    tools/audit/arm-dis.py LIB START STOP        addresses in hex, e.g. from: arm-linux-gnueabihf-nm -D -S LIB

Needs arm-linux-gnueabihf-{objdump,nm,readelf} and c++filt. ARM mode only (not Thumb). Used for the call-audio
trace in docs/telephony/stock-audio-debian.md (audio.primary.mt6739.so). Reads the library; changes nothing."""
import re, struct, subprocess, sys
lib, start, stop = sys.argv[1], int(sys.argv[2], 16), int(sys.argv[3], 16)
run = lambda *a: subprocess.run(a, capture_output=True, text=True).stdout
data = open(lib, "rb").read()
syms = {}
for line in run("arm-linux-gnueabihf-nm", "-D", "--defined-only", lib).splitlines():
    p = line.split()
    if len(p) == 3: syms[int(p[0], 16) & ~1] = p[2]
rel = {}
for line in run("arm-linux-gnueabihf-readelf", "-rW", lib).splitlines():
    m = re.match(r"^([0-9a-f]{8})\s+\S+\s+R_ARM_JUMP_SLOT\s+\S+\s+(\S+)", line)
    if m: rel[int(m[1], 16)] = m[2]
def plt(addr):
    w = struct.unpack_from("<3I", data, off(addr))
    try:
        def imm(x): r = (x >> 8) & 15; v = x & 255; return ((v >> (2 * r)) | (v << (32 - 2 * r))) & 0xFFFFFFFF
        got = addr + 8 + imm(w[0]) + imm(w[1]) + (w[2] & 0xFFF)
        return rel.get(got)
    except Exception: return None
def name(addr):
    n = syms.get(addr) or plt(addr)
    return run("c++filt", n).strip()[:90] if n else f"sub_{addr:x}"
segs = []
for line in run("arm-linux-gnueabihf-readelf", "-lW", lib).splitlines():
    q = line.split()
    if q and q[0] == "LOAD": segs.append((int(q[2], 16), int(q[1], 16), int(q[4], 16)))
def off(v):
    for va, fo, sz in segs:
        if va <= v < va + sz: return v - va + fo
    return -1
def cstr(a):
    a = off(a)
    if not 0 < a < len(data): return None
    e = data.find(b"\0", a); s = data[a:e]
    return s.decode("latin1") if 2 < len(s) < 160 and all(32 <= c < 127 for c in s) else None
lit = {}
for l in run("arm-linux-gnueabihf-objdump", "-d", "--no-show-raw-insn", f"--start-address={start:#x}", f"--stop-address={stop:#x}", lib).splitlines():
    m = re.match(r"^\s+([0-9a-f]+):\t(\S+)\s*(.*)", l)
    if not m: continue
    pc, op, args = int(m[1], 16), m[2], m[3].split("<")[0].strip()
    note = ""
    k = re.match(r"(r\d+|ip|lr), \[pc, #(\d+)\]", args)
    if op == "ldr" and k: lit[k[1]] = struct.unpack_from("<I", data, off(pc + 8 + int(k[2])))[0]
    k = re.match(r"(r\d+|ip|lr), pc, (r\d+|ip|lr)$", args)
    if op == "add" and k and k[2] in lit:
        s = cstr((pc + 8 + lit[k[2]]) & 0xFFFFFFFF); note = f'   ; "{s}"' if s else ""
    k = re.match(r"(r\d+|ip|lr), \[pc, (r\d+|ip|lr)\]", args)
    if op in ("bl", "b", "blx", "beq", "bne") and re.match(r"[0-9a-f]+$", args):
        t = int(args, 16)
        if not start <= t < stop: note = "   ; " + name(t)
    print(f"{pc:x}: {op:6} {args}{note}")

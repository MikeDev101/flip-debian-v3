#!/usr/bin/env python3
"""Recover the Vortex V3 rear-camera sensor programming from the stock kernel.

The stock 4.14 kernel builds the C2599 and BF2257 imgsensor drivers in, but
their sources were never published. This reads the stock boot image, unpacks
the ARM32 kernel, rebuilds its kallsyms table, disassembles the sensor
functions with arm-none-eabi-objdump and follows the constant stores that feed
iWriteRegI2C(buf, len, i2c_id), so every register write is printed as
`reg value` in the order the stock driver issues it.

Usage: vortex-camera-extract.py BOOT_IMG OUTDIR
Writes OUTDIR/kallsyms.txt and OUTDIR/<function>.regs. Inputs and outputs are
derived from stock firmware: keep OUTDIR under artifacts/ (not tracked).
"""
import os
import re
import struct
import subprocess
import sys
import zlib

PAGE_OFFSET_LOAD = 0xC0008000  # CONFIG_PAGE_OFFSET + TEXT_OFFSET of the stock ARM32 kernel


def kernel_image(boot):
    d = open(boot, 'rb').read()
    if d[:8] != b'ANDROID!':
        sys.exit('not an Android boot image')
    ksize, = struct.unpack_from('<I', d, 8)
    page, = struct.unpack_from('<I', d, 36)
    k = d[page:page + ksize]
    gz = k.find(b'\x1f\x8b\x08')
    if gz < 0:
        sys.exit('no gzip kernel payload in the zImage')
    return zlib.decompressobj(31).decompress(k[gz:])


def words(d, off, n):
    return struct.unpack_from('<%dI' % n, d, off)


def kallsyms(d):
    """Locate the base-relative kallsyms tables (4.14 layout) and decode them."""
    digits = b'0\x001\x002\x003\x004\x005\x006\x007\x008\x009\x00'
    for m in re.finditer(re.escape(digits), d):
        # Token 0x30 is "0": walk back 0x30 strings to the table start.
        q = m.start()
        for _ in range(0x30):
            q = d.rfind(b'\x00', 0, q - 1) + 1
        tt = q
        offs, p = [], tt
        for _ in range(256):
            offs.append(p - tt)
            p = d.find(b'\x00', p) + 1
        ti = next((a for a in range((p + 1) & ~1, p + 32, 2)
                   if list(struct.unpack_from('<256H', d, a)) == offs), None)
        if ti is None or p - tt < 600:
            continue
        tokens = [d[tt + o:d.find(b'\x00', tt + o)] for o in offs]
        end = tt & ~3
        while words(d, end - 4, 1)[0] == 0:
            end -= 4
        ms = end - 4
        while words(d, ms, 1)[0] != 0:
            ms -= 4
        markers = words(d, ms, (end - ms) // 4)
        names = None
        for s in range(ms - markers[-1] - 20000, ms - markers[-1]):
            a = s
            for _ in range(256):
                a += 1 + d[a]
            if a - s != markers[1]:
                continue
            a = s
            for _ in range(512):
                a += 1 + d[a]
            if a - s == markers[2]:
                names = s
                break
        if names is None:
            continue
        k = names - 4
        while words(d, k, 1)[0] == 0:
            k -= 4
        num = words(d, k, 1)[0]
        k -= 4
        while words(d, k, 1)[0] == 0:
            k -= 4
        relbase = words(d, k, 1)[0]
        oe = k
        while words(d, oe - 4, 1)[0] == 0:
            oe -= 4
        rel = struct.unpack_from('<%di' % num, d, oe - num * 4)
        out, a = [], names
        for i in range(num):
            n = d[a]
            name = b''.join(tokens[c] for c in d[a + 1:a + 1 + n]).decode('latin1')
            a += 1 + n
            o = rel[i]
            addr = (relbase + o if o >= 0 else relbase - 1 - o) & 0xffffffff
            out.append((addr, name[0], name[1:]))
        return sorted(out)
    sys.exit('kallsyms tables not found')


def disasm(image_path, start, stop):
    return subprocess.run(
        ['arm-none-eabi-objdump', '-D', '-b', 'binary', '-marm',
         '--adjust-vma=0x%x' % PAGE_OFFSET_LOAD,
         '--start-address=0x%x' % start, '--stop-address=0x%x' % stop, image_path],
        check=True, capture_output=True, text=True).stdout.splitlines()


def register_writes(lines, write_fn, names):
    """Constant-propagate through straight-line code; report each I2C write."""
    regs, stack, out = {}, {}, []

    def value(x):
        x = x.strip()
        return int(x[1:], 0) if x.startswith('#') else regs.get(x)

    for ln in lines:
        m = re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(\S+)\s*(.*)', ln)
        if not m:
            continue
        pc, op, args = m.group(1), m.group(2), m.group(3).split('@')[0].strip()
        a = [s.strip() for s in re.split(r',(?![^\[]*\])', args)] if args else []
        if op in ('mov', 'movw') and len(a) == 2:
            regs[a[0]] = value(a[1])
        elif op == 'movt' and len(a) == 2:
            lo = regs.get(a[0])
            regs[a[0]] = ((lo if isinstance(lo, int) else 0) & 0xffff) | (value(a[1]) << 16)
        elif op == 'add' and len(a) == 3 and a[1] == 'sp' and a[2].startswith('#'):
            regs[a[0]] = ('sp', value(a[2]))
        elif op in ('strb', 'strh', 'str') and len(a) == 2:
            mm = re.match(r'\[(sp|r\d+|sl|fp|ip)(?:, #(\d+))?\]$', a[1])
            base = None
            if mm and mm.group(1) == 'sp':
                base = 0
            elif mm and isinstance(regs.get(mm.group(1)), tuple):
                base = regs[mm.group(1)][1]
            if base is not None:
                off = base + int(mm.group(2) or 0)
                v = regs.get(a[0])
                for i in range({'strb': 1, 'strh': 2, 'str': 4}[op]):
                    stack[off + i] = (v >> (8 * i)) & 0xff if isinstance(v, int) else None
        elif op == 'bl':
            t = int(a[0], 16)
            if t == write_fn:
                buf, n, dev = regs.get('r0'), regs.get('r1'), regs.get('r2')
                if isinstance(buf, tuple) and isinstance(n, int):
                    b = [stack.get(buf[1] + i) for i in range(n)]
                    if None in b:
                        a = n - 1 if n in (2, 3) else 0
                        reg = ''.join('%02x' % x for x in b[:a]) if None not in b[:a] else '????'
                        out.append('0x%s computed  # %s' % (reg, pc))
                    elif n == 3:
                        out.append('0x%02x%02x 0x%02x  # i2c 0x%02x' % (b[0], b[1], b[2], (dev or 0) >> 1))
                    elif n == 2:
                        out.append('0x%02x 0x%02x  # i2c 0x%02x' % (b[0], b[1], (dev or 0) >> 1))
                    else:
                        out.append('%s write %s' % (pc, ' '.join('%02x' % x for x in b)))
                else:
                    out.append('%s write unknown-args' % pc)
            else:
                out.append('# %s call %s' % (pc, names.get(t, hex(t))))
            for r in ('r0', 'r1', 'r2', 'r3', 'ip', 'lr'):
                regs.pop(r, None)
        elif op.startswith('b') and op not in ('bic', 'bics'):
            out.append('# %s branch %s %s' % (pc, op, args))
        elif a and re.match(r'(ldr|sub|orr|and|lsl|lsr|uxt|ubfx|asr|mul|eor|rsb)', op):
            regs.pop(a[0], None)
    return out


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    boot, outdir = sys.argv[1:]
    os.makedirs(outdir, exist_ok=True)
    img = kernel_image(boot)
    image_path = os.path.join(outdir, 'Image')
    open(image_path, 'wb').write(img)
    syms = kallsyms(img)
    with open(os.path.join(outdir, 'kallsyms.txt'), 'w') as f:
        for addr, kind, name in syms:
            f.write('%08x %s %s\n' % (addr, kind, name))
    by_name = {}
    for addr, _, name in syms:
        by_name.setdefault(name, addr)
    names = {addr: name for addr, _, name in syms}
    write_fn = by_name['iWriteRegI2C']
    for sensor in ('C2599_MIPI_RAW', 'BF2257_MIPI_RAW'):
        start = by_name[sensor + '_SensorInit']
        idx = next(i for i, s in enumerate(syms) if s[0] == start)
        # The driver's static functions follow SensorInit up to the next global symbol.
        for i in range(idx + 1, len(syms) - 1):
            addr, kind, name = syms[i]
            if kind in 'TW':
                break
            regs = register_writes(disasm(image_path, addr, syms[i + 1][0]), write_fn, names)
            path = os.path.join(outdir, '%s.%s.regs' % (sensor.lower(), name))
            open(path, 'w').write('\n'.join(regs) + '\n')
            print('%-8s %-18s %3d writes  %s' % (sensor.split('_')[0], name,
                                                 sum(1 for r in regs if r.startswith('0x')), path))


if __name__ == '__main__':
    main()

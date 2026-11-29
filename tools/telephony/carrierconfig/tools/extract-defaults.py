import re, sys, json, struct, glob
def emulate(path, out):
    L = open(path).read().split('\n')
    arrays = {}  # label -> list
    i = 0
    while i < len(L):
        m = re.match(r'\s+(:array_\w+)$', L[i])
        if m and i + 1 < len(L) and '.array-data' in L[i + 1]:
            w = int(L[i + 1].split()[-1]); vals = []; j = i + 2
            while '.end array-data' not in L[j]:
                t = L[j].strip()
                if t:
                    v = int(t.rstrip('tsL'), 0)
                    if w == 8 and v >= 1 << 63: v -= 1 << 64
                    if w == 4 and v >= 1 << 31: v -= 1 << 32
                    vals.append(v)
                j += 1
            arrays[m.group(1)] = vals; i = j
        i += 1
    reg = {}
    for ln in L:
        s = ln.strip()
        if s.startswith('.method'):
            reg = {}; continue
        m = re.match(r'const-string(?:/jumbo)? ([vp]\d+), "(.*)"$', s)
        if m: reg[m.group(1)] = bytes(m.group(2), 'utf-8').decode('unicode_escape') if '\\' in m.group(2) else m.group(2); continue
        m = re.match(r'const(?:/4|/16|/high16)? ([vp]\d+), (-?0x[0-9a-f]+|-?\d+)$', s)
        if m:
            v = int(m.group(2), 0)
            if '/high16' in s: v <<= 16
            reg[m.group(1)] = v; continue
        m = re.match(r'const-wide(?:/16|/32|/high16)? ([vp]\d+), (-?0x[0-9a-f]+|-?\d+)L?$', s)
        if m:
            v = int(m.group(2), 0)
            if '/high16' in s: v <<= 48
            reg[m.group(1)] = ('wide', v); continue
        m = re.match(r'new-array ([vp]\d+), ([vp]\d+), \[(\S+)$', s)
        if m: n = reg.get(m.group(2)); reg[m.group(1)] = [None] * n if isinstance(n, int) and 0 <= n < 1000 else []; continue
        m = re.match(r'fill-array-data ([vp]\d+), (:array_\w+)$', s)
        if m: reg[m.group(1)] = list(arrays.get(m.group(2), [])); continue
        m = re.match(r'aput(?:-object|-boolean)? ([vp]\d+), ([vp]\d+), ([vp]\d+)$', s)
        if m and isinstance(reg.get(m.group(2)), list):
            k = reg.get(m.group(3)); a = reg[m.group(2)]
            if isinstance(k, int) and 0 <= k < len(a): a[k] = reg.get(m.group(1))
            continue
        m = re.match(r'filled-new-array(?:/range)? \{(.*)\}, \[', s)
        if m:
            g = m.group(1)
            if '..' in g:
                a, b = re.findall(r'[vp](\d+)', g); pre = g.strip()[0]
                regs = ['%s%d' % (pre, x) for x in range(int(a), int(b) + 1)]
            else:
                regs = [r.strip() for r in g.split(',') if r.strip()]
            pending = [reg.get(r) for r in regs]; reg['_last'] = pending; continue
        m = re.match(r'move-result-object ([vp]\d+)$', s)
        if m: reg[m.group(1)] = reg.pop('_last', None); continue
        m = re.match(r'invoke-virtual(?:/range)? \{(.*)\}, Landroid/os/PersistableBundle;->put(\w+)\(', s)
        if m:
            g = m.group(1)
            if '..' in g:
                a, b = re.findall(r'[vp](\d+)', g); pre = g.strip()[0]
                regs = ['%s%d' % (pre, x) for x in range(int(a), int(b) + 1)]
            else:
                regs = [r.strip() for r in g.split(',')]
            kind = m.group(2)
            if kind == 'All' or len(regs) < 3: continue
            key = reg.get(regs[1]); val = reg.get(regs[2])
            if not isinstance(key, str): continue
            if isinstance(val, tuple): val = val[1]
            if kind == 'Boolean': val = bool(val) if isinstance(val, int) else val
            elif kind == 'Double' and isinstance(val, int): val = struct.unpack('>d', struct.pack('>q', val))[0]
            elif kind == 'String' and val == 0: val = None
            elif kind.endswith('Array') and val == 0: val = None
            out[key] = val
out = {}
for p in sys.argv[1:]:
    emulate(p, out)
json.dump(out, sys.stdout, indent=1, sort_keys=True)

#!/usr/bin/python3 -B
"""No copy-paste: near-duplicate C functions in the shipped sources (less code, shared components).

    tools/dup-lint.py [--list] [--baseline] [--min-tokens 40] [--ratio 0.80]     exit status = new pairs

Scope: build/gui, build/tools and the tools/ux sources the GUI builds in (tests and device fixtures excluded).
Each function body is tokenised with comments and string contents removed and local names kept; two functions
whose token sequences match at --ratio or more are a pair. Pairs already listed in tools/dup-baseline.txt are the
allowance; a pair not in it fails. Fold a pair into one shared function, then run --baseline to lower the
allowance (--baseline refuses to ADD pairs: the allowance only ever goes down; target 0). --list prints every
pair with its line numbers. A pair is named by file and function, so line moves do not matter."""
import difflib, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIN = int(sys.argv[sys.argv.index("--min-tokens") + 1]) if "--min-tokens" in sys.argv else 40
RATIO = float(sys.argv[sys.argv.index("--ratio") + 1]) if "--ratio" in sys.argv else 0.80
SKIP = {"font_roboto_14.c", "stock_softkeys.c"}            # generated data, not code
BASELINE = ROOT / "tools/dup-baseline.txt"


def shipped(path):
    """A tools/ux source counts only when the build uses it: named by build/gui/Makefile or a build/*.sh script,
    or #included from build/gui or build/tools. Prototypes and tests are not shipped code."""
    n = path.name
    if n.startswith("test_") or n.endswith("_device.c") or "fixture" in n or "mock" in n:
        return False
    rel = str(path.relative_to(ROOT / "tools"))           # e.g. ux/music/music_core.c
    return any(rel in text or path.name in text and path.parent.name in text for text in BUILD_TEXTS)


BUILD_TEXTS = [p.read_text(errors="replace") for p in [ROOT / "build/gui/Makefile", *sorted((ROOT / "build").glob("*.sh")),
               *sorted((ROOT / "build/gui").glob("*.[ch]")), *sorted((ROOT / "build/tools").glob("*.[ch]"))] if p.exists()]
TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[A-Za-z_]\w*|\d\w*|\S')
HEAD = re.compile(r'^[A-Za-z][^;{}()\n]*?\b([A-Za-z_]\w*)\s*\([^;{}]*\)\s*\{', re.M)


def functions(path):
    text = re.sub(r'/\*.*?\*/|//[^\n]*', ' ', path.read_text(errors="replace"), flags=re.S)
    for m in HEAD.finditer(text):
        i, depth = m.end(), 1
        while depth and i < len(text):
            depth += {'{': 1, '}': -1}.get(text[i], 0); i += 1
        body = ['"S"' if t.startswith('"') else t for t in TOKEN.findall(text[m.end():i])]
        if len(body) >= MIN:
            yield f"{path.relative_to(ROOT)}:{text.count(chr(10), 0, m.start()) + 1} {m.group(1)}", body


def scan():
    files = [p for d in ("build/gui", "build/tools") for p in sorted((ROOT / d).glob("*.c")) if p.name not in SKIP]
    files += [p for p in sorted((ROOT / "tools/ux").glob("*/*.c")) if shipped(p)]
    funcs = [f for p in files for f in functions(p)]
    found = []
    for i, (a, ta) in enumerate(funcs):
        for b, tb in funcs[i + 1:]:
            if min(len(ta), len(tb)) / max(len(ta), len(tb)) < RATIO: continue
            s = difflib.SequenceMatcher(None, ta, tb, autojunk=False)
            if s.real_quick_ratio() < RATIO or s.quick_ratio() < RATIO: continue
            r = s.ratio()
            if r >= RATIO: found.append((r, len(ta) + len(tb), a, b))
    return sorted(found, key=lambda x: (-x[0], -x[1])), len(funcs)


def key(a, b):                       # "file:line name" -> "file name", order-independent
    name = lambda x: re.sub(r":\d+ ", " ", x)
    return " ~ ".join(sorted((name(a), name(b))))


def main():
    found, count = scan()
    current = {key(a, b): (r, a, b) for r, n, a, b in found}
    allowed = set()
    if BASELINE.exists():
        allowed = {line.strip() for line in BASELINE.read_text().splitlines() if line.strip() and not line.startswith("#")}
    new = sorted(set(current) - allowed)
    if "--baseline" in sys.argv:
        if new and BASELINE.exists():
            print("dup-lint: --baseline only lowers the allowance; fold these first:")
            for k in new: print("  " + k)
            return len(new)
        BASELINE.write_text("# near-duplicate function pairs still allowed (tools/dup-lint.py); only ever removed, target 0\n" +
                            "".join(k + "\n" for k in sorted(current)))
        print(f"dup-lint: allowance now {len(current)} pair(s) (was {len(allowed)})")
        return 0
    if "--list" in sys.argv:
        for r, n, a, b in found: print(f"{r:.2f} {n:5d}  {a}  ~  {b}")
        print(f"{len(found)} pair(s) at >= {RATIO} over {count} functions of >= {MIN} tokens; {len(allowed)} allowed")
    for k in new:
        r, a, b = current[k]
        print(f"dup-lint: new near-duplicate ({r:.2f}): {a}  ~  {b}  -> use one shared function")
    gone = len(allowed - set(current))
    if gone and "--list" not in sys.argv:
        print(f"dup-lint: {gone} allowed pair(s) are gone: run tools/dup-lint.py --baseline to lower the allowance")
    return len(new)


sys.exit(main())

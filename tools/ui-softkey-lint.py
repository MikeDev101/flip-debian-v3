#!/usr/bin/python3 -B
"""Softkey rule check for the GUI sources (docs/ui/STANDARD.md):

    centre (OK) = the screen's primary action; left = secondary action or Options;
    right = Back / Cancel (or the lesser live action on a call screen).

    tools/ui-softkey-lint.py [FILE.c ...]        default: build/gui/*.c      exit status = number of findings

Reads the string literals in `p->sk_left = ...; p->sk_mid = ...; p->sk_right = ...;` (one line; a field that is
not set is unknown, not empty) and in `page_set_softkeys(p, l, m, r)` calls, including multi-line calls with
?: chains: every literal an argument can produce is checked. A line can opt out with a comment
`softkey-lint: ok <reason>`. Read-only; no dependencies.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RIGHT_OK = {"", "Back", "Cancel", "Silence", "End", "Shortcuts", "Close", "Erase"}   # Erase = backspace in a field
DESTRUCTIVE = {"Delete", "Remove", "Clear all", "Erase"}   # deliberately kept off the centre key on a confirmation
BANNED = {"Toggle": "say what OK does: Change", "Off": "a state, not an action: move under Options"}
PRIMARY = ("Answer", "Reply", "Send", "Call", "Connect", "Save", "Import", "Pair", "Capture", "Play", "Test", "Zoom", "Fit",
           "Retry")

FIELD = re.compile(r'sk_(left|mid|right)\s*=\s*([^;]*);')
LITERAL = re.compile(r'"([^"]*)"')
CALL_ANY = re.compile(r'page_set_softkeys\(\s*[^,]+,\s*[^,]*,\s*"([^"]*)"')


def arguments(text, start):
    """Top-level arguments of the call whose '(' is at text[start]; None if unbalanced."""
    depth, quoted, current, out = 0, False, "", []
    for i in range(start, len(text)):
        ch = text[i]
        if ch == '"' and text[i - 1] != "\\":
            quoted = not quoted
        if not quoted:
            if ch == "(":
                depth += 1
                if depth == 1:
                    continue
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return out + [current]
            elif ch == "," and depth == 1:
                out.append(current); current = ""
                continue
        current += ch
    return None


def labels(expression):
    """Every label the expression can produce; None when it has no literal (unknown, e.g. p->sk_mid)."""
    found = LITERAL.findall(expression)
    return set(found) if found else None


def triples(text):
    """(line number, left, mid, right): each a set of possible labels, or None when unknown."""
    lines = text.splitlines()
    skip = {n for n, line in enumerate(lines, 1) if "softkey-lint: ok" in line}
    for match in re.finditer(r"page_set_softkeys\s*\(", text):
        number = text.count("\n", 0, match.start()) + 1
        args = arguments(text, match.end() - 1)
        if number in skip or not args or len(args) != 4 or text[match.start() - 5:match.start()] == "void ":
            continue
        yield (number,) + tuple(labels(a) for a in args[1:])
    for number, line in enumerate(lines, 1):
        fields = {name: labels(value) for name, value in FIELD.findall(line)}
        fields = {k: v for k, v in fields.items() if v is not None}
        if fields and number not in skip:
            yield number, fields.get("left"), fields.get("mid"), fields.get("right")


def check(left, mid, right):
    """Arguments are label sets (or plain strings / None)."""
    left, mid, right = ({x} if isinstance(x, str) else x for x in (left, mid, right))
    out = []
    every = set().union(*(x for x in (left, mid, right) if x))
    if mid == {""} and left and left - {"", "Options"} - DESTRUCTIVE:
        out.append(f'"{sorted(left - {"", "Options"} - DESTRUCTIVE)[0]}" is on the left with an empty centre key: '
                   "the only action belongs on the centre")
    for word in PRIMARY:
        if word in ((left or set()) | (right or set())) and mid is not None and word not in mid and not mid & set(PRIMARY):
            out.append(f'primary action "{word}" is not on the centre key (centre is {"/".join(sorted(mid)) or "empty"})')
    for word in sorted((right or set()) - RIGHT_OK):
        out.append(f'right key is "{word}": keep it for Back/Cancel; move this to the centre, the left or under Options')
    for a, b in ((left, mid), (mid, right), (left, right)):
        if a and b and len(a) == 1 and a == b and a != {""}:
            out.append("the same label is on two keys")
    if "Cancel" in every and "Back" in every and len(right or ()) == 1:
        out.append('"Cancel" and "Back" on one screen mean the same thing')
    for word, why in BANNED.items():
        if word in every:
            out.append(f'"{word}": {why}')
    return out


def menus(text):
    """Action menus (pages titled "... Options"/"Options") whose centre key says Open instead of Select."""
    lines = text.splitlines()
    for number, line in enumerate(lines, 1):
        if not re.search(r'page_push\("([^"]* )?[Oo]ptions"\)', line) or "softkey-lint: ok" in line:
            continue
        block = "\n".join(lines[number - 1:number + 9])
        end = block.find("\n}")
        block = block if end < 0 else block[:end]
        explicit = CALL_ANY.search(block) or re.search(r'sk_mid\s*=\s*"([^"]*)"', block)
        centre = explicit.group(1) if explicit else "Open"          # page_list() default
        if centre == "Open":
            yield number, 'Options menu: the centre key should say "Select" (Open is for opening a page)'


def lint(paths):
    findings = []
    for path in paths:
        for number, message in menus(Path(path).read_text(errors="replace")):
            findings.append(f"{path}:{number}: {message}")
        for number, left, mid, right in triples(Path(path).read_text(errors="replace")):
            for message in check(left, mid, right):
                findings.append(f"{path}:{number}: {message}")
    return findings


if __name__ == "__main__":
    files = sys.argv[1:] or sorted(str(p.relative_to(ROOT)) for p in (ROOT / "build/gui").glob("*.c"))
    found = lint([ROOT / f if not Path(f).is_absolute() else f for f in files])
    for line in found:
        print(line.replace(str(ROOT) + "/", ""))
    print(f"{len(found)} softkey finding(s)")
    sys.exit(min(len(found), 100))

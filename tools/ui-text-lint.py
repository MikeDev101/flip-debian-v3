#!/usr/bin/python3 -B
"""Wording check for user-visible strings in the GUI sources (terse, one word for one meaning).

    tools/ui-text-lint.py [FILE.c ...]      default: build/gui/*.c      exit status = number of findings

Looks only at literals passed to page_push, shell_toast(_outcome), page_label, list_item, lv_label_set_text and softkeys.
Opt out per line with a comment `text-lint: ok <reason>`. Read-only; no dependencies.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CALLS = r"(?:page_push|shell_toast(?:_outcome)?|shell_busy|page_label|list_item|lv_label_set_text(?:_fmt)?|page_set_softkeys)"
RULES = [
    (re.compile(r"\bWiFi\b|\bWifi\b|\bwifi\b(?![-_.])"), 'spell it "Wi-Fi"'),
    (re.compile(r"^.+ options$"), 'menu title: just "Options"'),
    (re.compile(r"\bToggle\b"), 'say what OK does: "Change"'),
    (re.compile(r"^Too many screens$"), "developer wording: never show this; close the oldest page instead"),
    (re.compile(r"\((-?\d+|%d) dBm\)"), "raw signal numbers do not belong on a list row"),
    (re.compile(r"^(On|Off)$"), "a switch already shows its state: no On/Off text beside it"),
    (re.compile(r"^From: |^To: "), "no field labels in front of a name or number"),
]
LITERAL = re.compile(r'"((?:[^"\\]|\\.)*)"')


def findings(text):
    out = []
    for number, line in enumerate(text.splitlines(), 1):
        if "text-lint: ok" in line or not re.search(CALLS + r"\s*\(", line):
            continue
        start = re.search(CALLS + r"\s*\(", line).start()
        for literal in LITERAL.findall(line[start:]):
            if " " not in literal and "/" in literal or literal.startswith(("flip-", "echo ", "/")):
                continue                                   # a command or path, not UI text
            for pattern, message in RULES:
                if pattern.search(literal):
                    out.append((number, literal, message))
    return out


if __name__ == "__main__":
    files = sys.argv[1:] or sorted(str(p.relative_to(ROOT)) for p in (ROOT / "build/gui").glob("*.c"))
    total = 0
    for name in files:
        path = Path(name) if Path(name).is_absolute() else ROOT / name
        for number, literal, message in findings(path.read_text(errors="replace")):
            print(f'{name}:{number}: "{literal}": {message}'); total += 1
    print(f"{total} wording finding(s)")
    sys.exit(min(total, 100))

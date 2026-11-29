#!/usr/bin/python3 -B
"""Shared-component rule for the GUI (everything possible is built from shared components).

    tools/ui-component-lint.py [--baseline]        exit status = files over their allowed count

App screens are composed from the shell's components (page_*, list_item, row_*, page_options, page_empty,
page_search_*, confirm, bubble, …). Creating LVGL widgets or setting styles directly in an app file is the
copy-paste this rule removes. Component files (shell.c and the platform layer) are exempt.

The check counts, per app file, direct `lv_*_create(` calls and `lv_obj_set_style_*(` calls, and compares them
with the allowance in tools/ui-component-baseline.txt. The allowance only goes down: when a file is converted,
run with --baseline to record the lower numbers; a count above the allowance fails. Target is zero.
A line that must touch LVGL directly can say why:  /* component-lint: ok <reason> */
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUI = ROOT / "build/gui"
BASE = ROOT / "tools/ui-component-baseline.txt"
EXEMPT = {"shell.c", "platform.c", "main.c", "font_roboto_14.c", "stock_softkeys.c", "ui_components.c", "inline_media.c", "bubble.c", "outer_card.c"}
CREATE = re.compile(r"\blv_(?!timer_|anim_|group_|style_|display_|indev_)[a-z_]+_create\s*\(")   # widgets, not timers or groups
STYLE = re.compile(r"\blv_obj_set_style_[a-z_]+\s*\(")


def count(path):
    creates = styles = 0
    for line in path.read_text(errors="replace").splitlines():
        if "component-lint: ok" in line:
            continue
        creates += len(CREATE.findall(line)); styles += len(STYLE.findall(line))
    return creates, styles


def current():
    return {p.name: count(p) for p in sorted(GUI.glob("*.c")) if p.name not in EXEMPT}


def baseline():
    out = {}
    if BASE.exists():
        for line in BASE.read_text().splitlines():
            parts = line.split()
            if len(parts) == 3 and not line.startswith("#"):
                out[parts[0]] = (int(parts[1]), int(parts[2]))
    return out


if __name__ == "__main__":
    now = current()
    if "--baseline" in sys.argv:
        old = baseline()
        rows = {name: (min(c, old.get(name, (c, s))[0]), min(s, old.get(name, (c, s))[1])) for name, (c, s) in now.items()}
        BASE.write_text("# file  direct lv_*_create  direct lv_obj_set_style_*   (allowance; only ever lowered; target 0)\n" +
                        "".join(f"{n} {c} {s}\n" for n, (c, s) in rows.items()))
        print(f"baseline written: {sum(c for c, _ in rows.values())} creates, {sum(s for _, s in rows.values())} styles")
        sys.exit(0)
    allowed, over = baseline(), 0
    for name, (creates, styles) in now.items():
        a = allowed.get(name, (0, 0))
        flag = creates > a[0] or styles > a[1]
        over += flag
        print(f"{'OVER ' if flag else '     '}{name:16} widgets built by hand {creates:3} (allowed {a[0]:3})   styles set by hand {styles:3} (allowed {a[1]:3})")
    print(f"total: {sum(c for c, _ in now.values())} widgets and {sum(s for _, s in now.values())} styles set outside shared components; {over} file(s) over allowance")
    sys.exit(over)

#!/usr/bin/python3 -B
"""Which captures in docs/ui really changed? Every run of tools/ui-previews-all.sh rewrites hundreds of PNGs that
differ from the committed ones only by the clock in the status bar (the fixtures run on the host's time). This
compares each modified capture with its committed version and tells the two kinds apart.

    tools/ui-captures-changed.py             list the captures that differ beyond the clock, with the box that differs
    tools/ui-captures-changed.py --restore   also put the clock-only ones back (git checkout), so only real changes stay

Ignored when comparing: the status bar's clock (the main display's top-left corner) and the outer display (it shows
the time whenever it is lit; a change of the outer display is therefore NOT seen here: look at those by eye, or
pass --outer to compare it too). A capture that shows a clock in its body (Home, Date & time, a ringing alarm) or a
moving thing (a spinner, a cursor) is listed as changed: that is for a person to judge.
Exit 0; the list is the result. Needs Pillow."""
import io
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
CLOCK = (0, 0, 110, 72)                  # the status bar's time, at the captures' 2x scale
OUTER_X = 484                            # the outer display begins to the right of the main one


def differs(old, new, outer=False):
    """The box in which NEW differs from OLD outside the ignored parts, or None."""
    if old.size != new.size:
        return (0, 0, *new.size)
    delta = ImageChops.difference(old.convert("RGB"), new.convert("RGB"))
    draw = ImageDraw.Draw(delta)
    draw.rectangle(CLOCK, fill=0)
    if not outer and delta.width > OUTER_X:          # a capture of the main display alone has no outer part
        draw.rectangle((OUTER_X, 0, delta.width, delta.height), fill=0)
    return delta.getbbox()


def modified(root):
    status = subprocess.run(["git", "status", "--short", "--", "docs/ui"], cwd=root, capture_output=True, text=True, check=True).stdout
    return [line[3:] for line in status.splitlines() if line[:2] == " M" and line.endswith(".png")]


def main(arguments, root=ROOT):
    restore, outer = "--restore" in arguments, "--outer" in arguments
    if set(arguments) - {"--restore", "--outer"}:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    same, changed = [], []
    for name in modified(root):
        committed = subprocess.run(["git", "show", f"HEAD:{name}"], cwd=root, capture_output=True, check=True).stdout
        box = differs(Image.open(io.BytesIO(committed)), Image.open(Path(root) / name), outer)
        (changed if box else same).append((name, box))
    for name, box in changed:
        print(f"changed  {name}  {box}")
    if restore and same:
        subprocess.run(["git", "checkout", "-q", "--", *[name for name, _ in same]], cwd=root, check=True)
    print(f"{len(changed)} changed beyond the clock; {len(same)} differ by the clock only" + (" (put back)" if restore and same else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

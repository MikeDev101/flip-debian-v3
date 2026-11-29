#!/usr/bin/env python3
"""The recovery console's capture (docs/ui/terminal.md): build/flipterm/flipterm under qemu-arm drawing into a file with the
phone's pixel format, driven by its key script, over synthetic shell output (nothing from the host). Written to
docs/ui at twice the size, as every capture there.

usage: ui-terminal-previews.py [NAME,NAME...]     (default: all; called by tools/ui-previews-all.sh)"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/flipterm/flipterm"
OUT = Path(os.environ.get("FLIP_UI_PREVIEW_OUT") or ROOT / "docs/ui")    # a parallel run's shard: its own folder
HOLD, OK, UP, DOWN = "139h800:900", "28:900", "103:300", "108:300"     # the left softkey held: Options

LISTING = r"""printf 'media# ls -la\n'
printf 'total 20\n'
printf 'drwx------  7 root root 4096 Nov 21 09:12 .\n'
printf 'drwxr-xr-x  5 root root 4096 Nov 15 14:10 ..\n'
printf 'drwx------  2 root root 4096 Nov 20 18:03 Music\n'
printf 'drwx------  2 root root 4096 Nov 21 11:46 Note\n'
printf 'drwx------  4 root root 4096 Nov 19 08:30 Pictures\n'
printf 'drwx------  2 root root 4096 Nov 18 22:41 Recordings\n'
printf 'media# uptime\n'
printf ' 12:40:07 up 3:51,  load average: 0.08, 0.11\n'
printf 'media# '
sleep 60"""

# name: (text size, keys, seconds). The everyday terminal is the GUI's (its captures: tools/ui-previews-all.sh);
# this is the recovery console flip-session runs when the GUI cannot.
SCREENS = {
    "968-recovery-console": ("Medium", "", 3),
}


def capture(name, size, keys, seconds, work):
    (work / "size").write_text(size + "\n")
    fb = work / f"{name}.fb"
    env = dict(os.environ, FLIPTERM_FAKEFB=str(fb), FLIPTERM_SIZE_FILE=str(work / "size"), FLIPTERM_TIMEOUT="0",
               FLIPTERM_EXIT_AFTER=str(seconds), FLIPTERM_KEYSCRIPT=keys, TZ="UTC")
    subprocess.run(["qemu-arm", str(BINARY), "/bin/bash", "--norc", "-c", LISTING], env=env, timeout=seconds + 60,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    data = fb.read_bytes()
    image = Image.frombytes("RGBA", (256, 960), data[:256 * 4 * 960]).crop((0, 0, 240, 320)).convert("RGB")
    image.resize((480, 640), Image.NEAREST).save(OUT / f"{name}.png")


def owned(name):
    """This run renders NAME: always, unless it is a shard of a parallel run and another shard owns it."""
    status = subprocess.run([str(ROOT / "tools/ui-preview-owner.sh"), name + ".png"]).returncode
    if status not in (0, 3):
        raise SystemExit(f"{name}: no shard decision")
    return status == 0


def main():
    wanted = set(sys.argv[1].split(",")) if len(sys.argv) > 1 and sys.argv[1] else set(SCREENS)
    if not os.environ.get("FLIP_UI_FROZEN"):        # frozen: a parallel capture run built it before its shards
        subprocess.run(["make", "-s", "-C", str(BINARY.parent)], check=True)
    with tempfile.TemporaryDirectory(prefix="terminal-previews-") as tmp:
        for name, (size, keys, seconds) in SCREENS.items():
            if name in wanted and owned(name):
                capture(name, size, keys, seconds, Path(tmp))
                print(name)


if __name__ == "__main__":
    main()

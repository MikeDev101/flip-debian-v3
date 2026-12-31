#!/usr/bin/python3 -B
"""Find list rows or text cut off by the softkey bar in the UI previews (docs/ui/*.png, 2x: main display 480x640).

    tools/ui-clip-lint.py [PNG ...]        exit status = number of clipped screens

A screen is reported when glyph-like marks (short runs that differ from the page background) sit on the pixel
last pixel rows of the content area (just above the page's bottom padding and
the softkey bar), i.e. something continues underneath it. Media pages (photo, camera, gallery
grid) are skipped: their content legitimately reaches the bar. Scrolled long text is also "clipped" by design;
list it in ALLOW. Needs Pillow.
"""
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ALLOW = {"39-alert-scroll", "33-image-zoom",           # deliberately scrolled content
         "41-gallery", "45-gallery-scroll", "46-gallery-unavailable-thumb",
         "255-row-action-gallery-folder", "256-row-action-gallery-folder-dark",
         "761-gallery-favourites", "762-gallery-favourites-dark",
         "843-gallery-select", "844-gallery-select-dark",  # gallery caption above the bar
         "55-display-dropdown",                         # Display continues below the focused row (Wallpaper, Shortcuts, 2026-12-30)
         "412-clock-settings", "413-clock-settings-dark",  # Clock Settings continues below (the timer's rows: 458, 2026-11-23)
         "968-recovery-console",                        # flipterm's own 18 px bar: its last line meets it by design
         "1027-legal-info-own", "1028-legal-info-own-dark",          # a licence: long text, read by scrolling
         "1029-legal-info-package", "1030-legal-info-package-dark"}
BAR_TOP, WIDTH = 580, 480                             # softkey bar starts here in the 2x previews


def clipped(path):
    im = Image.open(path).convert("L").crop((0, 0, WIDTH, 640))
    px = im.load()
    def row(y):
        values = [px[x, y] for x in range(WIDTH)]
        background = sorted(values)[WIDTH // 2]
        return background, values
    # media pages: the band above the bar is not a flat page background
    background, _ = row(BAR_TOP - 6)                 # the page's own bottom padding (8 px) is always clean
    marks = 0
    for y in range(BAR_TOP - 14, BAR_TOP - 9):         # the last rows of the content viewport
        bg, values = row(y)
        if abs(bg - background) > 12:
            return False                              # banded/gradient content: a picture, not a list
        runs, inside = 0, False
        for v in values[8:WIDTH - 12]:                # ignore the scrollbar gutter and edges
            different = abs(v - bg) > 70
            if different and not inside:
                runs += 1
            inside = different
        if runs > 40:
            return False                              # texture: a photo
        marks = max(marks, runs)
    return marks >= 3


if __name__ == "__main__":
    files = [Path(f) for f in sys.argv[1:]] or sorted((ROOT / "docs/ui").glob("[0-9]*.png"))
    found = [f.stem for f in files if f.stem not in ALLOW and clipped(f)]
    for name in found:
        print(f"{name}: content is cut off by the softkey bar")
    print(f"{len(found)} clipped screen(s) of {len(files)}")
    sys.exit(min(len(found), 100))

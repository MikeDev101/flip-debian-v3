#!/bin/bash
# What moves in the interface (build/gui/motion.c), a row of pictures for each motion.  tools/ui-slide-strip.sh OUT.png
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
make -s -C "$R/build/gui" -j4
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
settings=28:700,106:400,106:400,108:400,28:900
n=0
# the last motion of each key script: the Menu rises, its next page, a tile, Settings opens, a row, the list scrolls
# with the selection, back, the Menu goes down
for keys in 28:900 28:700,106:400,106:400,106:900 28:700,108:900 "$settings" "$settings,108:900" \
	"$settings,108:400,108:400,108:400,108:400,108:400,108:900" "$settings,158:900" 28:700,158:900; do
	n=$((n + 1)); wait=$(($(tr ',' '\n' <<< "$keys" | awk -F: '{s += $2} END {print s}') / 1000 + 2))
	FLIPUI_MOCK="$work/mock" FLIPUI_EVENTS="$work/events" FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" \
		FLIPUI_SLIDES="$work/slides$n" FLIPUI_KEYSCRIPT="$keys" FLIPUI_EXIT_AFTER=$wait \
		qemu-arm "$R/build/gui/flip-ui" >/dev/null 2>&1
done
python3 - "$work" "$n" "$1" <<'PY'
import sys
from PIL import Image
FRAME, STEPS = 1024 * 320, (10, 9, 8, 7, 5, 2)          # counted from a motion's end: its first pictures move most
work, n, out = sys.argv[1], int(sys.argv[2]), sys.argv[3]
sheet = Image.new("RGB", (246 * len(STEPS) - 6, 326 * n - 6), (40, 40, 40))
for row in range(n):
    data = open(f"{work}/slides{row + 1}", "rb").read()
    assert len(data) >= STEPS[0] * FRAME, f"motion {row + 1}: only {len(data) // FRAME} pictures"
    for column, step in enumerate(STEPS):
        at = len(data) - step * FRAME
        picture = Image.frombuffer("RGBA", (256, 320), data[at:at + FRAME], "raw", "RGBA", 1024, 1)
        sheet.paste(picture.convert("RGB").crop((0, 0, 240, 320)), (246 * column, 326 * row))
sheet.save(out)
PY

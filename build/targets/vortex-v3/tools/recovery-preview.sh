#!/usr/bin/env bash
# Draws every recovery screen on the computer, with made-up numbers, into one picture: recovery-preview.sh [OUT.png]
set -euo pipefail
HERE="$(dirname "$(realpath "$0")")"
OUT="${1:-$HERE/../../../../docs/platform/vortex-v3/vortex-recovery-v3-preview.png}"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
gcc -O1 -w "$HERE/vortex-recovery-ui.c" -o "$TMP/ui" -lm
"$TMP/ui" --dump-ppm "$TMP"
python3 -I - "$TMP" "$OUT" <<'PY'
import glob, sys
from PIL import Image
files = sorted(glob.glob(sys.argv[1] + "/*.ppm"))
columns = 6
sheet = Image.new("RGB", (12 + columns * 252, 12 + (len(files) + columns - 1) // columns * 332), 0x080605)
for i, name in enumerate(files):
    shot = Image.open(name)
    sheet.paste(shot, (12 + i % columns * 252 + (240 - shot.width) // 2, 12 + i // columns * 332 + (320 - shot.height) // 2))
sheet.save(sys.argv[2], optimize=True)
PY

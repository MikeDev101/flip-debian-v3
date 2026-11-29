#!/bin/bash
# Real ARM UI: a dark main display has no frame due after an event, and is redrawn whole when lit.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tests/ui_dark_draw_device.c" "$work/dark-draw" apps shell
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
FLIPUI_MOCK="$work/mock" FLIPUI_EVENTS="$work/events" FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" \
	qemu-arm "$work/dark-draw"

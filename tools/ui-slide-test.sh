#!/bin/bash
# Real ARM UI: the slide between pages (tests/ui_slide_device.c).
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tests/ui_slide_device.c" "$work/slide"
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
FLIPUI_MOCK="$work/mock" FLIPUI_EVENTS="$work/events" FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" \
	FLIPUI_SLIDES="$work/slides" qemu-arm "$work/slide"

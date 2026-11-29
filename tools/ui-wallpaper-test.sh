#!/bin/bash
# Actual ARM shell, Display and wallpaper renderer with private preferences.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tests/ui_wallpaper_device.c" "$work/wallpaper-test" wallpaper
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts" FLIPUI_EVENTS="$work/events"
export FLIP_STOCK_MEDIA="$R/build/rootfs-overlay/usr/share/flip"
FLIP_WALLPAPER_STATE="$work/wallpaper" FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" qemu-arm "$work/wallpaper-test"

#!/bin/bash
# Actual ARM shell, deterministic LVGL clock, isolated mock data.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tests/ui_held_keys_device.c" "$work/held-keys" shell --wrap=plat_backlight
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts" FLIPUI_EVENTS="$work/events"
FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" qemu-arm "$work/held-keys"
FLIP_TEST_BOOT_CLOSED=1 FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" qemu-arm "$work/held-keys"

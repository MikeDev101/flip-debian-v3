#!/bin/bash
# Shared geometry on actual ARM widgets, with an explicit text-only thread.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tests/gui_spacing_device.c" "$work/spacing-device"
FLIPUI_TEXT_THREAD=1 python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts" FLIPUI_EVENTS="$work/events"
FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" qemu-arm "$work/spacing-device"

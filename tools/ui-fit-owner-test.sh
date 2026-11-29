#!/bin/bash
# A late conversation load fits its own list, never the page in front (tests/ui_fit_owner_device.c): the real ARM
# page code under QEMU with the preview fixtures.
#   tools/ui-fit-owner-test.sh        FLIP_GUI_DIR=<private copy of build/gui> to build elsewhere
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
G=${FLIP_GUI_DIR:-$R/build/gui}
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
FLIP_GUI_DIR="$G" "$R/tools/build-ui-fixture.sh" "$R/tests/ui_fit_owner_device.c" "$work/fit-owner-device"
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts" FLIPUI_EVENTS="$work/events"
FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" qemu-arm "$work/fit-owner-device"

#!/bin/bash
# Toasts around the call screen and the emergency alert with nothing drawn between the events
# (tests/ui_toast_scope_device.c): the real ARM shell, pages and apps under QEMU on the preview fixture's mocks.
#   tools/ui-toast-scope-test.sh        FLIP_GUI_DIR=<private copy of build/gui> to build elsewhere
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
G=${FLIP_GUI_DIR:-$R/build/gui}
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
FLIP_GUI_DIR="$G" "$R/tools/build-ui-fixture.sh" "$R/tests/ui_toast_scope_device.c" "$work/toast-device" apps shell
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts" FLIPUI_EVENTS="$work/events"
export FLIP_SETTINGS_DIR="$work/settings"
mkdir "$FLIP_SETTINGS_DIR"
for setting in call_sound call_vibration alert_vibration; do printf '0\n' > "$FLIP_SETTINGS_DIR/$setting"; done
FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" qemu-arm "$work/toast-device"

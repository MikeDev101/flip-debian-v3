#!/bin/bash
# The ARM UI journal reader across a rotation (ui_journal_rotation_device.c), on a fake framebuffer. No phone.
set -euo pipefail
R=$(cd "$(dirname "$0")/../../.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tools/acceptance/log-bounds/ui_journal_rotation_device.c" "$work/rotation" apps
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts"
export FLIPUI_EVENTS="$work/journal/events" FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1"
mkdir -p "$work/journal"
qemu-arm "$work/rotation"

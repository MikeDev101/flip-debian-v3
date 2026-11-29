#!/bin/bash
# Real ARM Dialer + Service, isolated commands/transport; no hardware calls or codes.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tests/gui_dial_device.c" "$work/dial-device" apps service
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts" FLIPUI_EVENTS="$work/events" FLIP_DIAL_POLICY="$work/dial-policy"
FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" qemu-arm "$work/dial-device"

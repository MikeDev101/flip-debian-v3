#!/bin/bash
# The ARM interface with the jack and the headset button (ui_headset_device.c), on a fake framebuffer. No phone.
set -euo pipefail
R=$(cd "$(dirname "$0")/../../.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tools/acceptance/headset-routing/ui_headset_device.c" "$work/headset" apps shell media
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts"
export FLIPUI_EVENTS="$work/events" FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" FLIPUI_JOB_LOG="$work/jobs"
: > "$work/jobs"
: > "$work/events"
qemu-arm "$work/headset"

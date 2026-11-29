#!/bin/bash
# Run Settings with a private fake framebuffer and mock commands.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tests/ui_settings_facts_device.c" "$work/settings-facts"
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
mkdir "$work/settings"
: > "$work/jobs"
FLIPUI_MOCK="$work/mock" FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" \
    FLIP_SETTINGS_DIR="$work/settings" FLIPUI_EVENTS="$work/events" FLIPUI_JOB_LOG="$work/jobs" \
    qemu-arm "$work/settings-facts"

#!/bin/bash
# Real call UI on ARM with an isolated tone peer.
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
for name in ui_dtmf_device ui_tone_sequence; do
    fixture="$work/$name"
    mkdir "$fixture"
    "$R/tools/build-ui-fixture.sh" "$R/tests/$name.c" "$fixture/dtmf" apps call_tones
    python3 -I "$R/tools/ui-preview-fixtures.py" "$fixture" >/dev/null
    env FLIPUI_MOCK="$fixture/mock" FLIP_CONTACTS="$fixture/contacts" FLIP_FILE_ROOT="$fixture/files" \
        FLIP_FILE_MOUNTS="$fixture/mounts" FLIPUI_EVENTS="$fixture/events" \
        FLIPUI_FAKEFB="$fixture/fb0" FLIPUI_FAKEFB1="$fixture/fb1" qemu-arm "$fixture/dtmf"
done

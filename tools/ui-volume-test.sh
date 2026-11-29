#!/bin/bash
# Volume keys and Sound slider acceptance (tests/ui_volume_device.c): the real ARM page code under QEMU with
# stand-in settings and audio command. With "previews": the captures docs/ui/152-154 instead.
#   tools/ui-volume-test.sh [previews]        FLIP_GUI_DIR=<private copy of build/gui> to build elsewhere
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
G=${FLIP_GUI_DIR:-$R/build/gui}
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
FLIP_GUI_DIR="$G" "$R/tools/build-ui-fixture.sh" "$R/tests/ui_volume_device.c" "$work/volume-device" apps
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts" FLIPUI_EVENTS="$work/events"
if [ "${1:-}" = previews ]; then
    export FLIP_UI_PREVIEW_BINARY="$work/volume-device"
    VOLUME_PREVIEW=sound-call  "$R/tools/ui-preview.sh" 152-volume-call-steps "" 2
    VOLUME_PREVIEW=key-call    "$R/tools/ui-preview.sh" 153-volume-call-key "" 2
    FLIPUI_THEME=dark VOLUME_PREVIEW=key-call "$R/tools/ui-preview.sh" 1008-volume-call-key-dark "" 2
    VOLUME_PREVIEW=key-alert   "$R/tools/ui-preview.sh" 1009-volume-key "" 2
    FLIPUI_THEME=dark VOLUME_PREVIEW=key-alert "$R/tools/ui-preview.sh" 1010-volume-key-dark "" 2
    VOLUME_PREVIEW=sound-media "$R/tools/ui-preview.sh" 154-volume-media "" 2
    VOLUME_PREVIEW=sound-preview "$R/tools/ui-preview.sh" 235-sound-preview "" 2
    FLIPUI_THEME=dark VOLUME_PREVIEW=sound-preview "$R/tools/ui-preview.sh" 236-sound-preview-dark "" 2
    VOLUME_PREVIEW=sound-muted "$R/tools/ui-preview.sh" 237-sound-muted "" 1
    FLIPUI_THEME=dark VOLUME_PREVIEW=sound-muted "$R/tools/ui-preview.sh" 238-sound-muted-dark "" 1
    VOLUME_PREVIEW=sound-invalid-media "$R/tools/ui-preview.sh" 261-sound-invalid-media "" 2
    FLIPUI_THEME=dark VOLUME_PREVIEW=sound-invalid-media "$R/tools/ui-preview.sh" 262-sound-invalid-media-dark "" 2
    VOLUME_PREVIEW=sound-invalid-call "$R/tools/ui-preview.sh" 263-sound-invalid-call "" 2
    FLIPUI_THEME=dark VOLUME_PREVIEW=sound-invalid-call "$R/tools/ui-preview.sh" 264-sound-invalid-call-dark "" 2
else
    FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" qemu-arm "$work/volume-device"
fi

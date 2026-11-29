#!/bin/bash
# File actions acceptance (tests/file_actions_device.c) against the real ARM/LVGL build under QEMU.
#   tools/ui-file-actions-test.sh            uses build/gui (FLIP_GUI_DIR overrides); synthetic files in a temp dir
# The same binary runs on the handset: FLIP_FILE_ROOT=<empty private dir> ./file-actions-device
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
G=${FLIP_GUI_DIR:-$R/build/gui}
work=$(mktemp -d); trap 'chmod -R u+w "$work" 2>/dev/null; rm -rf "$work"' EXIT
make -s -C "$G" -j4
objects=$(ls "$G"/obj/*.o | grep -v '/main\.o$')
arm-linux-gnueabihf-gcc -static -O2 -Wall -Wno-unused-parameter -DLV_CONF_INCLUDE_SIMPLE -I"$G" -I"$G/lvgl" -I"$G/../input" \
    -I"$R/tools/ux/contacts" -o "$work/file-actions-device" "$R/tests/file_actions_device.c" $objects "$G/obj/liblvgl.a" "$G/obj/libvterm.a" -lutil -lm
[ -n "${FLIP_KEEP_TEST_BINARY:-}" ] && cp "$work/file-actions-device" "$FLIP_KEEP_TEST_BINARY"
python3 -I "$R/tools/ui-preview-fixtures.py" "$work/fx" >/dev/null
mkdir -p "$work/root/files"
FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" FLIPUI_MOCK="$work/fx/mock" FLIP_CONTACTS="$work/fx/contacts" \
    FLIP_FILE_ROOT="$work/root/files" FLIP_FILE_MOUNTS=/dev/null FLIPUI_EVENTS="$work/events" \
    qemu-arm "$work/file-actions-device"

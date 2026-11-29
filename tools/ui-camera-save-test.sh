#!/bin/bash
# Camera shot-safety acceptance (tests/camera_save_device.c): the real ARM Camera page under QEMU, the real owner
# process built for the host with its test seam, and a delayed stand-in producer. Nothing touches a camera.
#   tools/ui-camera-save-test.sh        FLIP_GUI_DIR=<private copy of build/gui> to build elsewhere
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
G=${FLIP_GUI_DIR:-$R/build/gui}
work=$(mktemp -d); trap 'pkill -KILL -f "$work/" 2>/dev/null || true; rm -rf "$work"' EXIT
FLIP_GUI_DIR="$G" "$R/tools/build-ui-fixture.sh" "$R/tests/camera_save_device.c" "$work/camera-save-device" camera
cc -DFLIP_CAMERA_TEST -O2 -Wall -Wextra -Werror -o "$work/flip-camera" "$R/build/tools/flip-camera.c"
python3 -I "$R/tools/ui-preview-fixtures.py" "$work/fx" >/dev/null
mkdir -p "$work/photos" "$work/run"
FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" FLIPUI_MOCK="$work/fx/mock" FLIP_CONTACTS="$work/fx/contacts" \
    FLIPUI_EVENTS="$work/events" FLIP_FILE_ROOT="$work/fx/files" FLIP_FILE_MOUNTS=/dev/null \
    CAMERA_TEST_OWNER="$work/flip-camera" FLIP_CAMERA_TEST_RUN="$work/run" FLIP_CAMERA_PHOTO_DIR="$work/photos" \
    FLIP_CAMERA_TEST_PRODUCER="$R/tests/camera_producer_stub.py" STUB_LOG="$work/run/producer.log" \
    FLIP_CAMERA_TEST_SHOT_MS=6000 FLIP_CAMERA_TEST_STOP_MS=1500 FLIPUI_CAMERA_RESULT="$work/run/gui-result" \
    qemu-arm "$work/camera-save-device"
left=$(pgrep -f "$work/" || true)
[ -z "$left" ] || { echo "processes left behind: $left"; exit 1; }

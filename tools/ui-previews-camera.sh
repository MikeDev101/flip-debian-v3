#!/bin/bash
# Captures of the Camera page's shot states (docs/ui/146..151), synthetic frame, real ARM/LVGL rendering.
# Registered in tools/ui-previews-all.sh; can also run these states alone.
#   tools/ui-previews-camera.sh        FLIP_GUI_DIR=<private copy of build/gui> to build elsewhere
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
G=${FLIP_GUI_DIR:-$R/build/gui}
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
FLIP_GUI_DIR="$G" "$R/tools/build-ui-fixture.sh" "$R/tests/camera_preview_device.c" "$work/camera-preview" camera
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts"
export FLIPUI_EVENTS="$work/events" FLIPUI_CAMERA_FRAME="$work/camera.bgra" FLIP_CAMERA_PHOTO_DIR="$work/gallery"
export FLIPUI_CAMERA_RESULT="$work/no-result" FLIP_UI_PREVIEW_BINARY="$work/camera-preview"
P=$R/tools/ui-preview.sh
CAMERA_PREVIEW=saving  "$P" 146-camera-saving "" 2
CAMERA_PREVIEW=saving  FLIPUI_THEME=light "$P" 147-camera-saving-light "" 2
CAMERA_PREVIEW=saved   "$P" 148-camera-saved "" 2
CAMERA_PREVIEW=failed  "$P" 149-camera-photo-not-saved "" 2
CAMERA_PREVIEW=unknown "$P" 150-camera-photo-not-confirmed "" 2
CAMERA_PREVIEW=shutter "$P" 151-camera-shutter "" 2

CAMERA_PREVIEW=full "$P" 155-camera-storage-full "" 2

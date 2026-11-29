#!/bin/bash
# Link one native ARM UI fixture against the actual GUI objects; no mock renderer.
# Usage: build-ui-fixture.sh SOURCE OUTPUT [--wrap=SYMBOL] [object names to exclude]
set -euo pipefail
ROOT=$(dirname "$(dirname "$(realpath "$0")")")
SOURCE=$(realpath "$1"); OUTPUT=$2; shift 2
G=${FLIP_GUI_DIR:-$ROOT/build/gui}
[ -n "${FLIP_UI_FROZEN:-}" ] || make -s -C "$G" -j4      # frozen: a parallel capture run built it before its shards
excluded_objects=() link_flags=()
for argument in "$@"; do
    case "$argument" in
        --wrap=*) link_flags+=("-Wl,$argument") ;;
        *) excluded_objects+=("$argument") ;;
    esac
done
objects=()
for file in "$G"/obj/*.o; do
    name=${file##*/}; name=${name%.o}
    [ "$name" != main ] || continue
    skip=0; for excluded in "${excluded_objects[@]}"; do [ "$name" != "$excluded" ] || skip=1; done
    [ "$skip" = 1 ] || objects+=("$file")
done
vterm=()      # libvterm (vendored, build/gui/vterm): the Terminal; a tree from before it (a baseline) has none
[ ! -f "$G/obj/libvterm.a" ] || vterm=("$G/obj/libvterm.a" -lutil)
arm-linux-gnueabihf-gcc -static -O2 -Wall -Wno-unused-parameter -DLV_CONF_INCLUDE_SIMPLE \
    -I"$G" -I"$G/lvgl" -I"$ROOT/build/input" -I"$ROOT/tools/ux/contacts" \
    -o "$OUTPUT" "$SOURCE" "${objects[@]}" "$G/obj/liblvgl.a" "${vterm[@]}" -lm "${link_flags[@]}"

#!/bin/bash
# The interface with real Firefox in it, in the PC's test image:  ui.sh OUT KEYSCRIPT SECONDS SHOT_SECOND...
# FLIP_WEB_ACCOUNT=1: with a pretended Mozilla account. Pictures OUT/shots/ui-SECOND.png. The interface is built for this computer in OUT/ui-build.
set -euo pipefail
R=$(cd "$(dirname "$0")/../../.." && pwd); out=$(realpath "$1"); shift
mkdir -p "$out/ui-build"
rsync -a --exclude=obj --exclude=flip-ui --exclude=lvgl "$R/build" "$R/tools" "$out/ui-build/"
ln -sfn "$(readlink -f "$R/build/gui/lvgl")" "$out/ui-build/build/gui/lvgl"
make -s -C "$out/ui-build/build/gui" -j$(($(nproc) - 2)) CC=gcc AR=ar flip-ui 2>/dev/null
docker run --rm --shm-size=256m -e FLIP_WEB_ACCOUNT="${FLIP_WEB_ACCOUNT:-}" -v "$R:/src:ro" -v "$out:/out" flip-web-dev /src/tools/ux/web/inside-ui.sh "$@"

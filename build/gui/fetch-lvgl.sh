#!/bin/sh
# Fetch the pinned LVGL release used by flip-ui. The checksum refuses any other archive; the tree is unpacked into a
# stage that becomes lvgl/ only when complete, so an interrupted fetch never leaves a partial lvgl/ behind.
set -eu
cd "$(dirname "$0")"
V=v9.2.2
SHA256=129b4e00e06639fa79d7e8a6cab3c1ecce2445b1a246652ccd34f22e7b17ad6f
[ -d lvgl ] && exit 0
stage=$(mktemp -d lvgl.new.XXXXXX); trap 'rm -rf "$stage"' EXIT
curl -sSfL --retry 5 --retry-delay 3 --retry-all-errors "https://github.com/lvgl/lvgl/archive/refs/tags/$V.tar.gz" -o "$stage/lvgl.tar.gz"
echo "$SHA256  $stage/lvgl.tar.gz" | sha256sum -c --quiet
mkdir "$stage/lvgl" && tar -xzf "$stage/lvgl.tar.gz" -C "$stage/lvgl" --strip-components=1
mv "$stage/lvgl" lvgl

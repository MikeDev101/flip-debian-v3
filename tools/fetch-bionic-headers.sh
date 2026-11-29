#!/bin/sh
# The pinned AOSP 11 bionic headers the stock adapters compile against (build-stock-radio.sh, build-stock-camera.sh),
# never glibc's. Fetched once (sparse: headers only), into a stage that becomes the directory only when complete, and
# refused unless it is the pinned revision. Prints the directory.
#   tools/fetch-bionic-headers.sh           fetch when missing; print the directory
#   tools/fetch-bionic-headers.sh --check   fetch nothing; exit 1 when missing or not the pinned revision
# FLIP_BIONIC_HEADERS names another directory (default build/dl/bionic-headers).
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
HEADERS=$(realpath -m "${FLIP_BIONIC_HEADERS:-$ROOT/build/dl/bionic-headers}")
TAG=android-11.0.0_r48 COMMIT=673bb02eec857ef6b004e562ab41d6b3a0e21b8a
pinned() { [ "$(git -C "$1" rev-parse HEAD 2>/dev/null)" = "$COMMIT" ] && [ -f "$1/libc/include/stdio.h" ]; }
if ! pinned "$HEADERS"; then
	[ "${1:-}" != --check ] || { echo "fetch-bionic-headers: $HEADERS is missing or not $TAG" >&2; exit 1; }
	[ ! -e "$HEADERS" ] || { echo "fetch-bionic-headers: $HEADERS is not the pinned $TAG; remove it to fetch again" >&2; exit 1; }
	mkdir -p "$(dirname "$HEADERS")"
	stage=$(mktemp -d "$HEADERS.new.XXXXXX"); trap 'rm -rf "$stage"' EXIT
	git clone -q --depth 1 --branch "$TAG" --filter=blob:none --sparse \
		https://github.com/aosp-mirror/platform_bionic.git "$stage"
	git -C "$stage" sparse-checkout set libc/include libc/kernel/uapi libc/kernel/android/uapi
	pinned "$stage" || { echo "fetch-bionic-headers: $TAG is not $COMMIT upstream" >&2; exit 1; }
	mv -T "$stage" "$HEADERS"
fi
echo "$HEADERS"

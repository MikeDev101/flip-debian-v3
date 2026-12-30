#!/usr/bin/env bash
# Builds umtprd (arm64, static): the phone's files over USB, started by vortex-adb-gadget.
#
#   build.sh SOURCE_FOLDER OUTPUT_FOLDER
#
# SOURCE_FOLDER holds the source archive, or gets it from the project's own repository. This commit and not Debian's 1.3.10:
# after it came the checks of the names a computer gives (a file outside the shared folder), and the fixes for a transfer
# that is cancelled or loses its cable. Needs gcc-aarch64-linux-gnu, git and curl.
set -euo pipefail
[ $# = 2 ] || { sed -n '4s/^# *//p' "$0" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd)
COMMIT=2727e7879cb093a79c6b69aadb07189f5ee3a24e
mkdir -p "$1" "$2"
SOURCE=$(realpath "$1")/umtp-responder-$COMMIT.tar.gz
[ -s "$SOURCE" ] || { curl -fsSL --retry 5 --retry-all-errors -o "$SOURCE.part" \
	"https://github.com/viveris/uMTP-Responder/archive/$COMMIT.tar.gz"; mv "$SOURCE.part" "$SOURCE"; }
echo "ddd228e4b1b0b6da716176ae39c7d1c8e333b4bc74458ffd92f81ce171f7d184  $SOURCE" | sha256sum -c --quiet
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
tar -xzf "$SOURCE" -C "$W" --strip-components=1
for patch in "$HERE"/*.patch; do git -C "$W" apply "$patch"; done
# The version text has the build's date and time in it: the source's own, so that a build is repeatable
export SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-0}
make -s -C "$W" CC=aarch64-linux-gnu-gcc CFLAGS="-I./inc -O2 -ffile-prefix-map=$W=. -fstack-protector-strong -D_FORTIFY_SOURCE=2 -Wall" \
	LDFLAGS="-static -s -lpthread -lrt"
install -m 0755 "$W/umtprd" "$2/umtprd"
install -m 0644 "$W/LICENSE" "$2/umtprd.copyright"

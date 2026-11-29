#!/bin/bash
# One bounded GNSS session on the connected phone, reproducible from the repo (docs/telephony/E-gnss-e911.md):
# builds tools/telephony/gnss-fix/gnss-assisted.c against the stock bionic libc (as tools/build-stock-radio.sh), then
# runs gnss-session-phone.sh there with it. Prints counts only (satellites, fixes), never a position.
#   tools/telephony/gnss/gnss-session.sh [SECONDS]            standalone (default 60; 900 for the outdoor test)
#   FLIP_GNSS_ASSIST=1 tools/telephony/gnss/gnss-session.sh   with time and the network reported (Wi-Fi: wlan0)
#   FLIP_GNSS_TRACE=1 ...                                      also mnld's network and file calls, summarised
set -euo pipefail
ROOT=$(realpath "$(dirname "$0")/../../..")
cd "$ROOT"
SECONDS_ASKED=${1:-60}
case $SECONDS_ASKED in ''|*[!0-9]*) echo "seconds: 1-900" >&2; exit 2 ;; esac
[ "$SECONDS_ASKED" -ge 1 ] && [ "$SECONDS_ASKED" -le 900 ] || { echo "seconds: 1-900" >&2; exit 2; }
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
HEADERS=$(tools/fetch-bionic-headers.sh)
clang --target=armv7a-linux-androideabi30 \
    -isystem "$HEADERS/libc/include" -isystem "$HEADERS/libc/kernel/uapi/asm-arm" \
    -isystem "$HEADERS/libc/kernel/uapi" -isystem "$HEADERS/libc/kernel/android/uapi" \
    -O2 -fPIC -shared -nostdlib -fno-stack-protector -fuse-ld=lld -Wall -Wextra -Werror -Wl,--no-undefined \
    -o "$work/libgnss-assisted.so" tools/telephony/gnss-fix/gnss-assisted.c \
    build/android-rt/apex/com.android.runtime/lib/bionic/libc.so build/android-rt/apex/com.android.runtime/lib/bionic/libdl.so
cp tools/telephony/gnss/gnss-session-phone.sh "$work/"
assist=""
if [ "${FLIP_GNSS_ASSIST:-}" = 1 ]; then
	assist="FLIP_GNSS_ASSIST=1 FLIP_GNSS_IFACE=${FLIP_GNSS_IFACE:-wlan0} FLIP_GNSS_CONNECTED=${FLIP_GNSS_CONNECTED:-1} FLIP_GNSS_UNMETERED=${FLIP_GNSS_UNMETERED:-1} FLIP_GNSS_APN=${FLIP_GNSS_APN:-}"
fi
cd "$work"
"$ROOT/tools/flip" run libgnss-assisted.so gnss-session-phone.sh -- \
    "env FLIP_GNSS_DURATION=$SECONDS_ASKED FLIP_GNSS_TRACE=${FLIP_GNSS_TRACE:-} $assist sh ./gnss-session-phone.sh"

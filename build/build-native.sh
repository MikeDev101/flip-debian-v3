#!/bin/bash
# Everything compiled natively for the phone that needs neither root nor an extraction step of its own:
#   build-native.sh tools     the interface (gui) and the one-command tools
#   build-native.sh runtime   the libraries built against the stock runtime's bionic (needs build/android-rt)
#   build-native.sh           both
# build-all.sh runs both stages at their places; tools/flip-deploy.sh runs it before it stages anything, so the
# phone never gets a binary older than its sources (a deploy that pushed whatever binaries existed could install
# binaries built before later source changes).
# A build that gives the same bytes leaves the file as it was (same time), so a deploy does not replace a running
# daemon's binary with an identical one.
set -euo pipefail
cd "$(dirname "$0")"
stage=${1:-all}

arm-linux-gnueabihf-gcc() {   # the compile lines below stay plain commands: tools/acceptance/fresh-clone-build runs them as written
	local args=() out="" i
	for ((i = 1; i <= $#; i++)); do
		if [ "${!i}" = -o ]; then i=$((i + 1)); out=${!i}; args+=(-o "$out.fresh"); else args+=("${!i}"); fi
	done
	command arm-linux-gnueabihf-gcc "${args[@]}"
	[ -n "$out" ] || return 0
	if [ -f "$out" ] && cmp -s "$out" "$out.fresh"; then rm -f "$out.fresh"; else mv -f "$out.fresh" "$out"; fi
}
kept() {   # FILE... -- COMMAND...: a FILE the command rewrote with the same bytes gets its earlier time back
	local files=() snap f s
	while [ "$1" != -- ]; do files+=("$1"); shift; done; shift
	snap=$(mktemp -d)
	for f in "${files[@]}"; do [ ! -f "$f" ] || cp -p "$f" "$snap/${f//\//_}"; done
	"$@"
	for f in "${files[@]}"; do
		s="$snap/${f//\//_}"
		if [ -f "$s" ] && cmp -s "$s" "$f"; then touch -r "$s" "$f"; fi
	done
	rm -rf "$snap"
}

if [ "$stage" = tools ] || [ "$stage" = all ]; then
[ -d gui/lvgl ] || gui/fetch-lvgl.sh
make -s -C gui -j"$(nproc)"
arm-linux-gnueabihf-gcc -static -O2 -Wall -o tools/fbkeys tools/fbkeys.c
arm-linux-gnueabihf-gcc -static -O2 -Wall -o tools/reboot2 tools/reboot2.c
arm-linux-gnueabihf-gcc -static -O2 -Wall -o tools/android-shim tools/android-shim.c
arm-linux-gnueabihf-gcc -static -O2 -Wall -o tools/stpbt-vhci tools/stpbt-vhci.c
arm-linux-gnueabihf-gcc -static -O2 -Wall -o tools/flip-modemd tools/flip-modemd.c
arm-linux-gnueabihf-gcc -static -Os -Wall -Wextra -Werror -o tools/flip-ims-watch tools/flip-ims-watch.c
arm-linux-gnueabihf-gcc -static -Os -Wall -Wextra -Werror -o tools/flip-radio-shutdown tools/flip-radio-shutdown.c
arm-linux-gnueabihf-gcc -static -Os -s -Wall -Wextra -Werror -o tools/flip-power-record ../tools/platform/power-provenance/flip-power-record.c
arm-linux-gnueabihf-gcc -static -Os -Wall -Wextra -Werror -o tools/flip-battery-guard tools/flip-battery-guard.c
arm-linux-gnueabihf-gcc -static -Os -s -Wall -Wextra -Werror -I../tools/ux/audio-session-ownership -o tools/flip-music ../tools/ux/music/flip-music.c
arm-linux-gnueabihf-gcc -static -Os -s -Wall -Wextra -Werror -o tools/flip-suspendd tools/flip-suspendd.c
arm-linux-gnueabihf-gcc -static -Os -s -Wall -Wextra -Werror -o tools/flip-hotspotd ../tools/platform/hotspot-native/flip-hotspotd.c
arm-linux-gnueabihf-gcc -static -Os -s -Wall -Wextra -Werror -o tools/flip-mobiled ../tools/platform/mobile-data/flip-mobiled.c
arm-linux-gnueabihf-gcc -static -Os -Wall -Wextra -Werror -o tools/ccci-reset ../tools/telephony/ccci-reset.c
arm-linux-gnueabihf-gcc -static -Os -s -Wall -Wextra -Werror -o tools/flip-hookd tools/flip-hookd.c
arm-linux-gnueabihf-gcc -static -Os -s -Wall -Wextra -Werror -o tools/flip-stock-owners tools/flip-stock-owners.c
arm-linux-gnueabihf-gcc -static -Os -s -Wall -Wextra -Werror -o tools/flip-charger tools/flip-charger.c
arm-linux-gnueabihf-gcc -static -Os -Wall -Wextra -Werror -o tools/flip-nitz ../tools/telephony/nitz/flip-nitz.c ../tools/telephony/nitz/nitz.c ../tools/telephony/nitz/sntp.c
arm-linux-gnueabihf-gcc -std=c11 -static -Os -Wall -Wextra -Werror -o tools/flip-bt-pair ../tools/platform/bt-pairing-agent/flip_bt_pair.c ../tools/platform/bt-pairing-agent/dbus_wire.c
arm-linux-gnueabihf-gcc -static -Os -Wall -Wextra -o tools/flip-bootanim tools/flip-bootanim.c
arm-linux-gnueabihf-gcc -std=c99 -static -O2 -s -Wall -Wextra -Werror -pedantic -o tools/flip-contacts ../tools/ux/contacts/flip-contacts.c ../tools/ux/contacts/contacts.c
./fetch-sqlite.sh    # SQLite's header and static library, the phone's own version, for flip-message-read
arm-linux-gnueabihf-gcc -static -O2 -s -Wall -Wextra -Werror -I dl/sqlite -o tools/flip-message-read ../tools/ux/message-read/flip-message-read.c dl/sqlite/libsqlite3.a -lm -lpthread -ldl
arm-linux-gnueabihf-gcc -shared -fPIC -O2 -Wall -Wextra -Werror -o tools/libflip-atomic.so ../tools/platform/atomic-file/flip_atomic.c
arm-linux-gnueabihf-gcc -shared -fPIC -O2 -Wall -Wextra -o tools/libalsa-time-compat.so tools/alsa-time-compat.c
fi
if [ "$stage" = runtime ] || [ "$stage" = all ]; then
kept tools/libflip-rild.so -- ../tools/build-stock-radio.sh
kept tools/libflip-audiod.so -- ../tools/build-stock-radio.sh build/tools/flip-audiod.c build/tools/libflip-audiod.so
kept tools/libflip-bt-chip.so -- ../tools/build-stock-radio.sh build/tools/flip-bt-chip.c build/tools/libflip-bt-chip.so
kept tools/libflip-hwservice.so -- ../tools/build-stock-radio.sh build/tools/flip-hwservice.c build/tools/libflip-hwservice.so
kept tools/flip-camera tools/libflip-camera-probe.so -- ../tools/build-stock-camera.sh
kept android-rt/system/lib/libpropshim.so -- ./build-propshim.sh
fi

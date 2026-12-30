#!/usr/bin/env bash
# Builds libmm-plugin-vortex.so (arm64) against the source of the ModemManager that Debian ships, and tests its parser.
# The daemon itself stays Debian's: only its headers are used, generated here on the host.
#
#   build.sh SOURCE_FOLDER OUTPUT_FOLDER
#
# SOURCE_FOLDER holds modemmanager_1.24.0.orig.tar.xz, or gets it from Debian's snapshot archive. Needs meson,
# libglib2.0-dev for this machine and arm64, libsystemd-dev, libdbus-1-dev, gettext, xsltproc and gcc-aarch64-linux-gnu.
set -euo pipefail
[ $# = 2 ] || { sed -n '5s/^# *//p' "$0" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$1" "$2"
ORIG=$(realpath "$1")/modemmanager_1.24.0.orig.tar.xz
[ -s "$ORIG" ] || { curl -fsSL --retry 5 --retry-all-errors -o "$ORIG.part" \
	https://snapshot.debian.org/archive/debian/20261201T000000Z/pool/main/m/modemmanager/modemmanager_1.24.0.orig.tar.xz
	mv "$ORIG.part" "$ORIG"; }
echo "63ded4c0f3936bb0db5ae35ef1dfd57c5d5b4dd8a5cdaa7fb2182255218c9168  $ORIG" | sha256sum -c --quiet
OUT=$(realpath "$2")
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT

# suspend/resume adds members to the classes this plugin extends, so it must be as in Debian's build (on)
mkdir "$W/src"; tar -xJf "$ORIG" -C "$W/src" --strip-components=1
meson setup "$W/gen" "$W/src" -Dudev=false -Dudevdir=/x -Dqmi=false -Dmbim=false -Dqrtr=false -Dpolkit=no \
	-Dintrospection=false -Dman=false -Dbash_completion=false -Dtests=false -Dexamples=false \
	-Dsystemd_suspend_resume=true -Dsystemdsystemunitdir=/x -Dplugin_generic=disabled --auto-features=disabled >"$W/log" || { cat "$W/log" >&2; exit 1; }
grep -q '^#define WITH_SUSPEND_RESUME' "$W/gen/config.h"
mapfile -t HEADERS < <(ninja -C "$W/gen" -t targets all | sed -nE 's/^((src|libmm-glib)\/[^:]*\.h): .*/\1/p')
ninja -C "$W/gen" "${HEADERS[@]}" >"$W/log" || { cat "$W/log" >&2; exit 1; }

INC=()
for d in . include libmm-glib libmm-glib/generated src src/kerneldevice src/plugins; do INC+=("-I$W/gen/$d" "-I$W/src/$d"); done
FLAGS=("-ffile-prefix-map=$HERE=." "-ffile-prefix-map=$W=." -std=gnu11 -O2 -g0 -Wall -Wextra -Wno-unused-parameter -Werror -fstack-protector-strong -D_FORTIFY_SOURCE=2)
gcc "${FLAGS[@]}" -fsanitize=address,undefined $(pkg-config --cflags gio-2.0) -o "$W/test" \
	"$HERE/vortex-parse.c" "$HERE/test-vortex-parse.c" $(pkg-config --libs gio-2.0)
"$W/test"

export PKG_CONFIG_LIBDIR=/usr/lib/aarch64-linux-gnu/pkgconfig:/usr/share/pkgconfig
# the daemon's own symbols stay open: it has them, and the check on the phone is that it loads the plugin
aarch64-linux-gnu-gcc "${FLAGS[@]}" -Wno-cast-function-type -fPIC -shared -Wl,-z,relro,-z,now \
	-DHAVE_CONFIG_H -DMM_MODULE_NAME='"vortex"' "${INC[@]}" $(pkg-config --cflags gio-unix-2.0) \
	-o "$W/plugin.so" "$HERE/mm-plugin-vortex.c" "$HERE/vortex-parse.c" "$HERE/vortex-service.c" \
	"$HERE/../../../../tools/telephony/dial-guard/dial_guard.c" "$HERE/../../../../tools/telephony/emergency/ecc.c" $(pkg-config --libs gio-2.0)
aarch64-linux-gnu-strip --strip-unneeded "$W/plugin.so"
# the SIM's PIN, before ModemManager may have the modem
aarch64-linux-gnu-gcc "${FLAGS[@]}" -Wl,-z,relro,-z,now $(pkg-config --cflags gio-unix-2.0) -o "$OUT/vortex-sim-lock" \
	"$HERE/vortex-sim-lock.c" "$HERE/vortex-service.c" "$HERE/vortex-parse.c" "$HERE/../../../../tools/telephony/dial-guard/dial_guard.c" "$HERE/../../../../tools/telephony/emergency/ecc.c" $(pkg-config --libs gio-2.0)
aarch64-linux-gnu-strip "$OUT/vortex-sim-lock"
for s in mm_plugin_major_version mm_plugin_minor_version mm_plugin_create; do
	aarch64-linux-gnu-nm -D --defined-only "$W/plugin.so" | grep -q " $s\$" || { echo "$s is missing" >&2; exit 1; }
done
install -m 0644 "$W/plugin.so" "$OUT/libmm-plugin-vortex.so"
sha256sum "$OUT/libmm-plugin-vortex.so"

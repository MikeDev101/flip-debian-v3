#!/usr/bin/env bash
# Builds vvmd, the visual voicemail daemon, for this phone: Debian's source, vvmd.patch, and the files beside it.
#
#   build.sh SOURCE_FOLDER OUTPUT_FOLDER [CC]
#
# SOURCE_FOLDER holds vvmd_1.1.orig.tar.bz2, or gets it from Debian's snapshot archive. CC: aarch64-linux-gnu-gcc, or the
# host's gcc for the tests (then with the sanitizers). Needs that compiler's libglib2.0-dev and libcurl4-openssl-dev.
set -euo pipefail
[ $# = 2 ] || [ $# = 3 ] || { sed -n '4s/^# *//p' "$0" >&2; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd)
CC=${3:-aarch64-linux-gnu-gcc}
mkdir -p "$1" "$2"
ORIG=$(realpath "$1")/vvmd_1.1.orig.tar.bz2
OUT=$(realpath "$2")
[ -s "$ORIG" ] || { curl -fsSL --retry 5 --retry-all-errors -o "$ORIG.part" \
	https://snapshot.debian.org/archive/debian/20261201T000000Z/pool/main/v/vvmd/vvmd_1.1.orig.tar.bz2
	mv "$ORIG.part" "$ORIG"; }
echo "f36a78b8d979888aa6236820cf79562cb188eeda7eb01b09326826ee0aef0c1d  $ORIG" | sha256sum -c --quiet
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
tar -xf "$ORIG" -C "$W" --strip-components=1
patch -s -d "$W" -p1 < "$HERE/vvmd.patch"
cp "$HERE"/flip*.[ch] "$W/src/"
sh "$W/src/genbuiltin" flip > "$W/src/builtin.h"
cat > "$W/config.h" <<-C
	#define VERSION "1.1"
	#define HAVE_LIBCURL_CURLOPT_PROTOCOLS_STR 1
C
echo '#define PACKAGE_VCS_VERSION "flip"' > "$W/version.h"
FLAGS=(-std=gnu11 -g0 "-ffile-prefix-map=$W=." -Wall -Wno-unused -DHAVE_CONFIG_H -DVVM_PLUGIN_BUILTIN '-DPLUGINDIR="/nonexistent"' "-I$W" "-I$W/src")
if [ "$CC" = aarch64-linux-gnu-gcc ]; then
	export PKG_CONFIG_LIBDIR=/usr/lib/aarch64-linux-gnu/pkgconfig:/usr/share/pkgconfig
	FLAGS+=(-O2 -s -fstack-protector-strong -D_FORTIFY_SOURCE=2 -fPIE -pie -Wl,-z,relro,-z,now)
else
	FLAGS+=(-O1 -fsanitize=address,undefined -fno-omit-frame-pointer)
fi
cd "$W/src"
# our own files with every warning; vvmd's as they are
"$CC" "${FLAGS[@]}" -Wextra -Wno-unused-parameter -Werror $(pkg-config --cflags gio-unix-2.0 libcurl) -c flip.c flip-standins.c
"$CC" "${FLAGS[@]}" $(pkg-config --cflags gio-unix-2.0 libcurl) -o "$OUT/vvmd" \
	flip.o flip-standins.o main.c dbus.c service.c store.c plugin.c itu-e212-iso.c vvmutil.c $(pkg-config --libs gio-unix-2.0 libcurl)
install -m 0644 "$W/COPYING" "$OUT/vvmd.copyright"

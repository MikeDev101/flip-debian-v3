#!/bin/bash
# Compile the arm64 programs of manifest.txt (@built/) inside the build container:  compile-userspace.sh REPO OUT
# The sources are copied first: the repository is read-only here, and build/gui/obj keeps the armhf build's objects.
set -euo pipefail
repo=$1 out=$2
work=/work/src
mkdir -p "$work/build" "$out"
tar -C "$repo" --exclude=build/gui/obj --exclude=build/gui/flip-ui --exclude=__pycache__ -cf - \
	build/gui build/input build/tools tools/ux tools/platform tools/telephony | tar -C "$work" -xf -
export SOURCE_DATE_EPOCH
cc=aarch64-linux-gnu-gcc
[ -f "$work/build/gui/native_drm.c" ] || {
	echo "build/gui/native_drm.c is not in this checkout: the interface has no display backend for this phone" >&2; exit 1; }
make -s -C "$work/build/gui" -j"${BUILD_JOBS:-1}" CC="$cc" AR=aarch64-linux-gnu-ar NATIVE_DRM=1 DRMLIBS=-ldrm flip-ui
install -m 0755 "$work/build/gui/flip-ui" "$out/flip-ui"
cd "$work/build"
"$cc" -static -Os -s -Wall -Wextra -Werror -DNATIVE_DRM -I/usr/include/libdrm -o "$out/flip-bootanim" \
	tools/flip-bootanim.c gui/native_drm.c -ldrm
tools=../tools
"$cc" -static -Os -s -Wall -Wextra -Werror -o "$out/flip-hookd" tools/flip-hookd.c
"$cc" -static -Os -Wall -Wextra -Werror -o "$out/flip-nitz" \
	$tools/telephony/nitz/flip-nitz.c $tools/telephony/nitz/nitz.c $tools/telephony/nitz/sntp.c
"$cc" -std=c99 -static -O2 -s -Wall -Wextra -Werror -pedantic -o "$out/flip-contacts" \
	$tools/ux/contacts/flip-contacts.c $tools/ux/contacts/contacts.c
"$cc" -static -O2 -s -Wall -Wextra -Werror -o "$out/flip-message-read" \
	$tools/ux/message-read/flip-message-read.c -lsqlite3 -lm -lpthread -ldl
"$cc" -shared -fPIC -O2 -Wall -Wextra -Werror -o "$out/libflip-atomic.so" $tools/platform/atomic-file/flip_atomic.c
# The interface's audio service on ALSA (flip-audiod-alsa.h); Debian's libasound, which alsa-utils brings
"$cc" -O2 -s -Wall -Wextra -Werror -pthread -DFLIP_AUDIO_ALSA -o "$out/flip-audiod" tools/flip-audiod.c -lasound
"$cc" -static -Os -s -Wall -Wextra -Werror -I$tools/ux/audio-session-ownership -o "$out/flip-music" $tools/ux/music/flip-music.c
"$cc" -std=c11 -static -Os -s -Wall -Wextra -Werror -o "$out/flip-bt-pair" \
	$tools/platform/bt-pairing-agent/flip_bt_pair.c $tools/platform/bt-pairing-agent/dbus_wire.c
"$cc" -std=c11 -static -Os -s -Wall -Wextra -Werror -o "$out/flip-bt-receive" \
	$tools/platform/bt-receive/flip_bt_receive.c $tools/platform/bt-pairing-agent/dbus_wire.c
"$cc" -std=c11 -static -Os -s -Wall -Wextra -Werror -o "$out/flip-hfp" \
	$tools/platform/bt-audio/flip_hfp.c $tools/platform/bt-audio/hfp_ag.c $tools/platform/bt-pairing-agent/dbus_wire.c
"$cc" -std=c11 -static -Os -s -Wall -Wextra -Werror -o "$out/flip-mm-status" \
	$tools/platform/modem-status/flip_mm_status.c $tools/platform/bt-pairing-agent/dbus_wire.c
# Camera: the lifecycle owner on its Linux (V4L2) producer, which processes the raw frames and writes the JPEGs
"$cc" -static -O2 -s -Wall -Wextra -Werror -DFLIP_CAMERA_V4L2 -o "$out/flip-camera" tools/flip-camera.c
"$cc" -O3 -ffast-math -mcpu=cortex-a53 -s -Wall -Wextra -Werror -o "$out/flip-camera-v4l2" tools/flip-camera-v4l2.c tools/flip-camera-store.c -ljpeg -lm
# only its client is used here (-c, -c-): the plugin of ModemManager answers it
"$cc" -static -Os -s -Wall -Wextra -Werror -o "$out/flip-modemd" tools/flip-modemd.c
"$cc" -static -Os -s -Wall -Wextra -Werror -o "$out/vortex-adb-gadget" "$repo/build/targets/vortex-v3/tools/vortex-adb-gadget.c"
"$cc" -static -Os -s -Wall -Wextra -Werror -o "$out/vortex-cpu-watchdog" "$repo/build/targets/vortex-v3/tools/vortex-cpu-watchdog.c"
"$cc" -static -Os -s -Wall -Wextra -Werror -o "$out/vortex-calling-mode" "$repo/build/targets/vortex-v3/tools/vortex-calling-mode.c"
# VoLTE (vortex-ims): the launcher, and the shim the stock 32-bit programs preload (freestanding: bionic at run time).
# ims-run is linked to Debian's libc, not static: it answers the stock programs' name lookups with glibc's resolver,
# whose NSS modules a static program cannot load.
"$cc" -Os -s -Wall -Wextra -Werror -o "$out/ims-run" "$repo/build/targets/vortex-v3/ims/ims-run.c" \
	"$repo/build/targets/vortex-v3/ims/ipsec-join.c"
arm-linux-gnueabihf-gcc -marm -march=armv7-a -mfpu=vfpv3-d16 -mfloat-abi=softfp -O2 -ffreestanding -fno-builtin \
	-fno-stack-protector -fPIC -shared -nostdlib -Wl,-soname,libims-shim.so -Wl,--hash-style=both -DPHONE -DMAINLINE -DQUIET \
	-o "$out/libims-shim.so" "$repo/scripts/volte-bench/shim.c"
# The browser's Wayland server, on Debian's libwayland-server, which Firefox's GTK uses too
CC="$cc" "$repo/build/web/build.sh" "$out/flip-web"
"$repo/build/targets/vortex-v3/umtprd/build.sh" /work/umtprd "$out" >/dev/null
"$repo/tools/telephony/visual-voicemail/build.sh" /work/vvmd "$out" >/dev/null
"$repo/build/targets/vortex-v3/modemmanager/build.sh" /work/modemmanager "$out" >/dev/null
FLIP_BUILD_JOBS="${BUILD_JOBS:-1}" "$repo/tools/build-media.sh" arm64 "$out" /work/media >/dev/null
aarch64-linux-gnu-strip "$out/flip-ui" "$out/flip-nitz" "$out/libflip-atomic.so"

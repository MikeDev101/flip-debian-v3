#!/bin/sh
# libpropshim.so, the property preload every stock process loads, compiled into the Android runtime against its own
# bionic libc (build-all.sh after the extraction; android-rt-check.py without --extracted requires it).
set -eu
cd "$(dirname "$0")"
clang --target=armv7a-linux-androideabi30 -O2 -fPIC -shared -nostdlib -fno-stack-protector \
	-ffreestanding -fuse-ld=lld -Wl,-soname,libpropshim.so -o android-rt/system/lib/libpropshim.so \
	tools/propshim.c android-rt/apex/com.android.runtime/lib/bionic/libc.so

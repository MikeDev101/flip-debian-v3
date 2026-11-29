#!/bin/bash
# Compile the stock camera adapter with bionic and libc++ ABI1; no host runtime.
set -euo pipefail
ROOT=$(dirname "$(dirname "$(realpath "$0")")")
cd "$ROOT"
HEADERS=$(tools/fetch-bionic-headers.sh)
CXX_HEADERS=${FLIP_LIBCXX_HEADERS:-/usr/lib/llvm-21/include/c++/v1}
[ -f "$CXX_HEADERS/__config" ] || { echo 'Install libc++-21-dev headers' >&2; exit 1; }
work=$(mktemp -d)
trap 'rm -r "$work"' EXIT
arm-linux-gnueabihf-gcc -static -O2 -Wall -Wextra -Werror build/tools/flip-camera.c -o build/tools/flip-camera
common=(--target=armv7a-linux-androideabi30 -isystem "$HEADERS/libc/include"
    -isystem "$HEADERS/libc/kernel/uapi/asm-arm" -isystem "$HEADERS/libc/kernel/uapi"
    -isystem "$HEADERS/libc/kernel/android/uapi" -O2 -fPIC -fno-stack-protector
    -ffreestanding -Wall -Wextra -Werror)
clang "${common[@]}" -c build/tools/flip-camera-probe.c -o "$work/probe.o"
clang "${common[@]}" -c build/tools/flip-camera-pixels.c -o "$work/pixels.o"
clang "${common[@]}" -c build/tools/flip-camera-store.c -o "$work/store.o"
clang++ -isystem "$CXX_HEADERS" "${common[@]}" -std=c++14 -nostdinc++ -fno-exceptions -fno-rtti \
    -c build/tools/flip-camera-session.cpp -o "$work/session.o"
clang++ --target=armv7a-linux-androideabi30 -shared -nostdlib -fuse-ld=lld \
    -Wl,--no-undefined -Wl,-soname,libflip-camera-probe.so -o build/tools/libflip-camera-probe.so \
    "$work/probe.o" "$work/session.o" "$work/pixels.o" "$work/store.o" build/android-rt/apex/com.android.vndk.current/lib/libc++.so \
    build/android-rt/apex/com.android.runtime/lib/bionic/{libc,libdl,libm}.so

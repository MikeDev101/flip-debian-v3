#!/bin/bash
# Build the Debian stock-RIL adapter against AOSP 11 bionic, never glibc headers.
set -euo pipefail
ROOT=$(dirname "$(dirname "$(realpath "$0")")")
cd "$ROOT"
SOURCE=${1:-build/tools/flip-rild.c}
OUTPUT=${2:-build/tools/libflip-rild.so}
HEADERS=$(tools/fetch-bionic-headers.sh)
clang --target=armv7a-linux-androideabi30 \
    -isystem "$HEADERS/libc/include" \
    -isystem "$HEADERS/libc/kernel/uapi/asm-arm" \
    -isystem "$HEADERS/libc/kernel/uapi" \
    -isystem "$HEADERS/libc/kernel/android/uapi" \
    -O2 -fPIC -shared -nostdlib -fno-stack-protector -ffreestanding \
    -fuse-ld=lld -Wall -Wextra -Werror -Wl,--no-undefined \
    -Wl,-soname,"$(basename "$OUTPUT")" -o "$OUTPUT" "$SOURCE" tools/telephony/signal/signal_level.c tools/telephony/signal/data_registration.c tools/telephony/sar/wifi_sar.c \
    build/android-rt/apex/com.android.runtime/lib/bionic/libc.so \
    build/android-rt/apex/com.android.runtime/lib/bionic/libdl.so

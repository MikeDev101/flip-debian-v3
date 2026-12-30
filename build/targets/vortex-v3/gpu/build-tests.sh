#!/usr/bin/env bash
# The off-screen tests for the phone: the Vulkan battery (github.com/NoBlobs/testGpuFwVulkan) and gl-menu.c (OpenGL ES).
# build-tests.sh [ARTIFACT_DIR]   needs sources.sh and build-mesa.sh (its container) first
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
G=$(realpath "${1:-$HERE/../../../../artifacts/vortex-v3-gpu}")
mkdir -p "$G/out/tests"
docker run --rm --network none -u "$(id -u):$(id -g)" -v "$G/src/testGpuFwVulkan:/s:ro" -v "$HERE:/h:ro" -v "$G/out/mesa/opt/vortex-gpu:/m:ro" -v "$G/out/tests:/o" vortex-gpu-mesa sh -euc '
cp -r /s /tmp/t && cd /tmp/t
make -s CC=aarch64-linux-gnu-gcc PKG_CONFIG=true VK_CFLAGS= VK_LIBS=-lvulkan
aarch64-linux-gnu-strip -o /o/testGpuFwVulkan build/testGpuFwVulkan
aarch64-linux-gnu-gcc -O3 -mcpu=cortex-a53 -Wall -Wextra -s -o /o/gl-menu /h/gl-menu.c -L/m/lib -lEGL -lGLESv2 -Wl,--allow-shlib-undefined'
file "$G"/out/tests/*

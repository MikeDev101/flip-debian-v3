#!/bin/bash
# Build the free GE8100 firmware (github.com/phhusson/Imagination_Rogue) from source, as its own workflow does.
# build-firmware.sh [ARTIFACT_DIR]
# NAME=diag EXP=-DEXP_DIAG build-firmware.sh   a test build in firmware/diag that traces the chip's state at every hang
# needs sources.sh first; no network while it compiles
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
G=$(realpath "${1:-$HERE/../../../../artifacts/vortex-v3-gpu}")
O=$G/firmware${NAME:+/$NAME}
mkdir -p "$O"
docker build -q -t vortex-gpu-fw - <<D
FROM debian:trixie-slim
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends gcc-14-mipsel-linux-gnu binutils-mipsel-linux-gnu make patch python3 >/dev/null
D
docker run --rm --network none -u "$(id -u):$(id -g)" -v "$G/src/rogue:/s:ro" -v "$O:/o" -v "$HERE:/p:ro" -e EXP="${EXP:-}" vortex-gpu-fw sh -c '
  cp -r /s/src /s/tools /tmp/ && { [ -z "$EXP" ] || patch -s -d /tmp -p1 </p/firmware-state-dump.patch; } && make -C /tmp/src EXP="$EXP" BVNC=22.49.21.16 CROSS=mipsel-linux-gnu- GCC=mipsel-linux-gnu-gcc-14 >/tmp/log 2>&1 || { tail -20 /tmp/log; exit 1; }
  cp /tmp/build/free_rogue_22.49.21.16_v1.1.fw /o/rogue_22.49.21.16_v1.fw'
sha256sum "$O/rogue_22.49.21.16_v1.fw"

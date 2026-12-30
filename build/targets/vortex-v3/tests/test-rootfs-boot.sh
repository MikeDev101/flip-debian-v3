#!/usr/bin/env bash
# Boot the built root filesystem in an emulator (QEMU, in the build container; no phone, no root) and check it from the
# inside: it must come up as arm64 with no failed service, have grown to the whole of a userdata-sized disk, have made
# its own identity, accept the SSH key and keep all of it over a second boot.
#   test-rootfs-boot.sh [IMAGE]         default: $VORTEX_ARTIFACTS/image/vortex-v3-rootfs.ext4
# Debian's own arm64 kernel stands in for the phone's: nothing here says anything about the phone's hardware or kernel.
# The image is only read. A throwaway copy gets a temporary key.
set -euo pipefail
TARGET="$(cd "$(dirname "$0")/.." && pwd)"
ART="$(realpath -m "${VORTEX_ARTIFACTS:-$TARGET/../../../artifacts/vortex-v3}")"
image=$(realpath "${1:-$ART/image/vortex-v3-rootfs.ext4}")
snapshot=$(python3 -B "$TARGET/rootfs/stage.py" snapshot)
docker build -q --target test --build-arg SNAPSHOT="$snapshot" -t vortex-v3-rootfs-test:"$snapshot" - < "$TARGET/rootfs/Dockerfile" >/dev/null
docker run --rm -v "$image:/image.ext4:ro" -v "$TARGET/tests/rootfs-boot-inside.sh:/test.sh:ro" \
	vortex-v3-rootfs-test:"$snapshot" bash /test.sh

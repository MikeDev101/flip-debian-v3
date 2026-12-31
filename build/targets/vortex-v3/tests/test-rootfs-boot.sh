#!/usr/bin/env bash
# Start the built images in an emulator (QEMU, in the build container; no phone, no root), as a clean install would: the
# boot image's own ramdisks find a userdata partition of the phone's size, first without Debian (it must go to the
# recovery and write nothing), then with the root filesystem in it. Debian must come up as arm64 with no failed service,
# have grown to the whole partition, have made its own identity, accept the SSH key and keep all of it over a restart.
#   test-rootfs-boot.sh [ROOTFS [BOOT]]     default: vortex-v3-rootfs.ext4 and vortex-v3-boot.img of $VORTEX_ARTIFACTS/image
# Debian's own arm64 kernel stands in for the phone's, which has the phone's device tree inside and starts on nothing else:
# this says nothing about the phone's kernel or hardware. The images are only read.
# VORTEX_TEST_RESULTS=DIR keeps the picture of the emulated screen. A throwaway copy gets a temporary key.
set -euo pipefail
TARGET="$(cd "$(dirname "$0")/.." && pwd)"
ART="$(realpath -m "${VORTEX_ARTIFACTS:-$TARGET/../../../artifacts/vortex-v3}")"
image=$(realpath "${1:-$ART/image/vortex-v3-rootfs.ext4}")
boot=$(realpath "${2:-$ART/image/vortex-v3-boot.img}")
parts=$(mktemp -d); trap 'rm -rf "${parts:?}"' EXIT
python3 -B "$TARGET/tests/check-boot-image.py" "$boot" --extract "$parts"
snapshot=$(python3 -B "$TARGET/rootfs/stage.py" snapshot)
results=()
if [ -n "${VORTEX_TEST_RESULTS:-}" ]; then mkdir -p "$VORTEX_TEST_RESULTS"; results=(-v "$(realpath "$VORTEX_TEST_RESULTS"):/results"); fi
docker build -q --target test --build-arg SNAPSHOT="$snapshot" -t vortex-v3-rootfs-test:"$snapshot" - < "$TARGET/rootfs/Dockerfile" >/dev/null
docker run --rm -v "$image:/image.ext4:ro" -v "$parts:/boot-image:ro" "${results[@]}" -v "$TARGET/tests/rootfs-boot-inside.sh:/test.sh:ro" \
	vortex-v3-rootfs-test:"$snapshot" bash /test.sh

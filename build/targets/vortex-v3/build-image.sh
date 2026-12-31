#!/usr/bin/env bash
# The two images a Vortex V3 needs for a clean install, built from this checkout and the pinned kernel: the boot image
# (kernel, device tree, recovery) for boot_a and the arm64 Debian root filesystem for userdata. It only builds: no phone
# is touched. Flashing is a separate step (docs/platform/vortex-v3/IMAGE.md, which also lists what has to come from your
# own phone).
#
#   build-image.sh [--keep-kernel]
#
# --keep-kernel: use the boot image and modules already in $VORTEX_ARTIFACTS instead of building them.
# Writes $VORTEX_ARTIFACTS/image/: vortex-v3-boot.img, vortex-v3-rootfs.ext4, vortex-v3-rootfs.ext4.zst, packages.txt,
# SHA256SUMS. Environment: VORTEX_ARTIFACTS, and what build-boot.sh and build-rootfs.sh document (access keys, the
# phone's own firmware and calibration).
set -euo pipefail
TARGET="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(realpath "$TARGET/../../..")"
export VORTEX_ARTIFACTS="$(realpath -m "${VORTEX_ARTIFACTS:-$ROOT/artifacts/vortex-v3}")"
ART=$VORTEX_ARTIFACTS
keep=0
case "${1:-}" in "") ;; --keep-kernel) keep=1 ;; *) sed -n '2,/^set/p' "$0" | sed '$d' >&2; exit 2 ;; esac
# shellcheck source=build.env
source "$TARGET/build.env"
for tool in docker zstd python3; do
	command -v "$tool" >/dev/null || { echo "build-image: $tool is not installed" >&2; exit 1; }
done
boot=$ART/images/vortex-v3-$KERNEL_VERSION.img
[ "$keep" = 1 ] || "$TARGET/build-boot.sh"
[ -s "$boot" ] || { echo "build-image: no boot image at $boot (docs/platform/vortex-v3/IMAGE.md)" >&2; exit 1; }

"$TARGET/build-rootfs.sh"

image=$ART/image
mkdir -p "$image"
rm -f "${image:?}/SHA256SUMS"
cp "$boot" "$image/vortex-v3-boot.img"
mv "$ART/rootfs/rootfs.ext4" "$image/vortex-v3-rootfs.ext4"
cp "$ART/rootfs/packages.txt" "$image/packages.txt"
zstd -q -f -T"$BUILD_JOBS" -12 "$image/vortex-v3-rootfs.ext4" -o "$image/vortex-v3-rootfs.ext4.zst"
(cd "$image" && sha256sum vortex-v3-boot.img vortex-v3-rootfs.ext4 vortex-v3-rootfs.ext4.zst packages.txt > SHA256SUMS)
ls -l "$image"
echo "PASS: boot image and root filesystem built; nothing was flashed"

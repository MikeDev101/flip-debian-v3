#!/usr/bin/env bash
# The Vortex V3's image: the arm64 Debian root filesystem, built from this checkout, beside a boot image built from the
# kernel's own repository (linux_vortex_v3). It only builds: no phone is touched. Flashing is a separate step
# (docs/platform/vortex-v3/IMAGE.md, which also lists what has to be in $VORTEX_ARTIFACTS first).
#
#   build-image.sh
#
# Writes $VORTEX_ARTIFACTS/image/: vortex-v3-boot.img, vortex-v3-rootfs.ext4, vortex-v3-rootfs.ext4.zst, packages.txt,
# SHA256SUMS. Environment: VORTEX_ARTIFACTS, and what build-rootfs.sh documents (access keys, the phone's own firmware and
# calibration).
set -euo pipefail
TARGET="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(realpath "$TARGET/../../..")"
export VORTEX_ARTIFACTS="$(realpath -m "${VORTEX_ARTIFACTS:-$ROOT/artifacts/vortex-v3}")"
ART=$VORTEX_ARTIFACTS
[ $# = 0 ] || { sed -n '2,/^set/p' "$0" | sed '$d' >&2; exit 2; }
# shellcheck source=build.env
source "$TARGET/build.env"
for tool in docker zstd python3; do
	command -v "$tool" >/dev/null || { echo "build-image: $tool is not installed" >&2; exit 1; }
done
boot=$ART/images/vortex-v3-$KERNEL_VERSION.img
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
echo "PASS: root filesystem built, boot image copied; nothing was flashed"

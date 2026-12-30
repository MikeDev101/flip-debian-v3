#!/usr/bin/env bash
# Everything the Vortex V3 needs to run flip-debian, built from this checkout and the private inputs: the boot image
# (arm64 kernel, device tree and recovery) and the arm64 Debian root filesystem. It only builds: no phone is touched.
# Flashing is a separate step (docs/platform/vortex-v3/IMAGE.md).
#
#   build-image.sh [--keep-kernel]
#
# --keep-kernel: use the kernel, its modules and the boot image already in $VORTEX_ARTIFACTS instead of building them.
# Writes $VORTEX_ARTIFACTS/image/: vortex-v3-boot.img, vortex-v3-rootfs.ext4, vortex-v3-rootfs.ext4.zst, packages.txt,
# SHA256SUMS. Environment: VORTEX_ARTIFACTS, what build-rootfs.sh documents (access keys, the phone's own firmware and
# calibration), and VORTEX_EXTRA_MODULES: directories of further out-of-tree modules (a Kbuild file or Makefile each;
# space separated) to build and install. Like every module outside the kernel tree they never load by themselves.
set -euo pipefail
TARGET="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(realpath "$TARGET/../../..")"
export VORTEX_ARTIFACTS="$(realpath -m "${VORTEX_ARTIFACTS:-$ROOT/artifacts/vortex-v3}")"
ART=$VORTEX_ARTIFACTS
KEEP_KERNEL=0
case "${1:-}" in "") ;; --keep-kernel) KEEP_KERNEL=1 ;; *) sed -n '2,/^set/p' "$0" | sed '$d' >&2; exit 2 ;; esac
# shellcheck source=kernel-source.env
source "$TARGET/kernel-source.env"
for tool in docker zstd python3 aarch64-linux-gnu-gcc dtc; do
	command -v "$tool" >/dev/null || { echo "build-image: $tool is not installed" >&2; exit 1; }
done

kbuild=(make -C "$ART/linux-$KERNEL_VERSION" O="$ART/kernel-out" ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- -j"$BUILD_JOBS")
if [ "$KEEP_KERNEL" = 0 ]; then
	"$TARGET/prepare-kernel.sh"
	"$TARGET/build-kernel.sh"
	"${kbuild[@]}" modules                  # also writes Module.symvers, which the Wi-Fi modules are linked against
	"$TARGET/build-wireless.sh"
fi

"$TARGET/build-modules.sh"

"$TARGET/build-rootfs.sh"

image=$ART/image
mkdir -p "$image"
rm -f "${image:?}/SHA256SUMS"
cp "$ART/images/vortex-v3-$KERNEL_VERSION.img" "$image/vortex-v3-boot.img"
mv "$ART/rootfs/rootfs.ext4" "$image/vortex-v3-rootfs.ext4"
cp "$ART/rootfs/packages.txt" "$image/packages.txt"
zstd -q -f -T"$BUILD_JOBS" -12 "$image/vortex-v3-rootfs.ext4" -o "$image/vortex-v3-rootfs.ext4.zst"
(cd "$image" && sha256sum vortex-v3-boot.img vortex-v3-rootfs.ext4 vortex-v3-rootfs.ext4.zst packages.txt > SHA256SUMS)
ls -l "$image"
echo "PASS: kernel $release and root filesystem built; nothing was flashed"

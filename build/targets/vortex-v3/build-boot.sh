#!/usr/bin/env bash
# Build the Vortex V3's boot image: the kernel of linux_vortex_v3, joined with this repository's recovery. In a container
# (Docker): nothing is installed on this computer, and no phone is touched. build-image.sh runs this.
#
#   build-boot.sh
#
# Writes to $VORTEX_ARTIFACTS:
#   boot/                       Image.gz (kernel, device tree, recovery), ramdisk.cpio.gz, kernel.config, System.map
#   modules/RELEASE/            the kernel's modules, with Wi-Fi and Bluetooth, for build-rootfs.sh
#   wireless/build/mtk_stp_launcher
#   images/vortex-v3-VERSION.img   for boot_a, complete: nothing of a phone is needed for it
# Environment, all optional:
#   VORTEX_KERNEL_REPO, VORTEX_KERNEL_COMMIT   another kernel than build.env's: an address or a local clone, and a commit
#   VORTEX_SSH_KEYS      public key file for the recovery's SSH   (default ~/.ssh/id_ed25519.pub; "none" for no access)
#   VORTEX_OUTER_LCD     the outer screen's start-up commands (vortex,v3-outer-lcd.bin, 185 bytes). They are not in Git;
#                        without them the outer screen stays dark
#   VORTEX_STOCK_BOOT    the boot_a partition of a phone as stock Android had it: the boot loader's device tree and signature
#                        block then come from it, not from boot-loader.dts and pack-boot.py. For a phone that refuses ours
set -euo pipefail
TARGET="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(realpath "$TARGET/../../..")"
ART="$(realpath -m "${VORTEX_ARTIFACTS:-$ROOT/artifacts/vortex-v3}")"
[ $# = 0 ] || { sed -n '2,/^set/p' "$0" | sed '$d' >&2; exit 2; }
die() { echo "build-boot: $*" >&2; exit 1; }
for tool in docker git python3; do command -v "$tool" >/dev/null || die "$tool is not installed"; done
# shellcheck source=build.env
source "$TARGET/build.env"
VORTEX_ARTIFACTS=$ART "$TARGET/fetch-inputs.sh"

mounts=(-v "$ROOT:/src:ro" -v "$ART:/art")
keys=${VORTEX_SSH_KEYS:-$HOME/.ssh/id_ed25519.pub}
if [ "$keys" != none ]; then
	[ -s "$keys" ] || die "no public key at $keys (set VORTEX_SSH_KEYS, or none)"
	! grep -q 'PRIVATE KEY' "$keys" || die "$keys is a private key"
	mounts+=(-v "$(realpath "$keys"):/access/ssh:ro")
fi
if [ -n "${VORTEX_OUTER_LCD:-}" ]; then
	[ -s "$VORTEX_OUTER_LCD" ] || die "no file $VORTEX_OUTER_LCD"
	mounts+=(-v "$(realpath "$VORTEX_OUTER_LCD"):/outer-lcd.bin:ro")
else
	echo "build-boot: no VORTEX_OUTER_LCD: the outer screen will stay dark"
fi

# The kernel's source: exactly the commit, and nothing changed in it
linux=$ART/linux
if [ ! -d "$linux/.git" ]; then
	mkdir -p "$linux"
	git -C "$linux" init -q
fi
if [ "$(git -C "$linux" rev-parse -q --verify HEAD || true)" != "$KERNEL_COMMIT" ]; then
	git -C "$linux" fetch -q --depth 1 --no-tags "$KERNEL_REPO" "$KERNEL_COMMIT"
	git -C "$linux" checkout -q --detach "$KERNEL_COMMIT"
fi
[ -z "$(git -C "$linux" status --porcelain)" ] || die "$linux has changes: commit them in the kernel's repository, or delete the folder"

[ -z "${VORTEX_STOCK_BOOT:-}" ] || [ -s "$VORTEX_STOCK_BOOT" ] || die "no file $VORTEX_STOCK_BOOT"
snapshot=$(python3 -B "$TARGET/rootfs/stage.py" snapshot)
docker build -q --target kernel --build-arg SNAPSHOT="$snapshot" -t vortex-v3-kernel:"$snapshot" - < "$TARGET/rootfs/Dockerfile" >/dev/null
rm -f "$ART/images/vortex-v3-$KERNEL_VERSION.img"            # a build that fails leaves no image of an earlier one
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -e BUILD_JOBS="$BUILD_JOBS" -e KERNEL_VERSION="$KERNEL_VERSION" \
	"${mounts[@]}" vortex-v3-kernel:"$snapshot" bash /src/build/targets/vortex-v3/boot-inside.sh

mkdir -p "$ART/images"
image=$ART/images/vortex-v3-$KERNEL_VERSION.img
python3 -B "$TARGET/pack-boot.py" "$ART/boot/Image.gz" "$ART/boot/ramdisk.cpio.gz" "$ART/boot/boot-loader.dtb" "$image" ${VORTEX_STOCK_BOOT:+"$VORTEX_STOCK_BOOT"}
python3 -B "$TARGET/tests/check-boot-image.py" "$image"
echo "PASS: $image"

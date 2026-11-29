#!/bin/bash
# The flashable images of a release, made on your computer with your phone's own stock firmware: the stock runtime
# extracted from its super (as build-all.sh does), the boot images from its own stock kernel, your SSH key added.
# The result is what build-all.sh makes from the same commit (build/release.sh; the test is in docs/RELEASES.md).
#   FLIP_ROOT_AUTHORIZED_KEYS=<your ssh public key file> build/assemble.sh RELEASE_DIR    (or FLIP_NO_REMOTE_ACCESS=1)
# Needs this checkout at the release's commit, the phone's dump/super.img, dump/logo.img, stock/boot.img and
# stock/recovery.img (docs/USING.md), and the host tools of docs/FLASHING.md. Writes build/out/.
set -euo pipefail
cd "$(dirname "$0")"
die() { echo "assemble: $*" >&2; exit 1; }
[ $# -eq 1 ] || die "usage: FLIP_ROOT_AUTHORIZED_KEYS=<file> $0 RELEASE_DIR"
R=$(realpath "$1")
(cd "$R" && sha256sum -c --quiet SHA256SUMS) || die "$R: files do not match its SHA256SUMS"
field() { sed -n "s/^$1=\([A-Za-z0-9.]*\)$/\1/p" "$R/release.env"; }
V=$(field VERSION) REV=$(field REV) SOURCE_DATE_EPOCH=$(field SOURCE_DATE_EPOCH)
[ -n "$V" ] && [ -n "$REV" ] && [ -n "$SOURCE_DATE_EPOCH" ] || die "$R/release.env is incomplete"
[ "$(git rev-parse HEAD)" = "$REV" ] || die "check out the release's commit first: git checkout $REV"
[ -f ../dump/super.img ] && [ -f ../dump/logo.img ] && [ -f ../stock/boot.img ] && [ -f ../stock/recovery.img ] \
	|| die "the phone's stock dumps are missing: dump/super.img, dump/logo.img, stock/boot.img, stock/recovery.img"
[ -n "${FLIP_ROOT_AUTHORIZED_KEYS:-}${FLIP_NO_REMOTE_ACCESS:-}" ] || die "set FLIP_ROOT_AUTHORIZED_KEYS (or FLIP_NO_REMOTE_ACCESS=1)"
./extract-android-rt.sh ../dump/super.img ../dump/logo.img
install -m 0755 "$R/libpropshim.so" android-rt/system/lib/libpropshim.so    # ours, prebuilt: no compiler needed
python3 -I ../tools/platform/android-rt/android-rt-check.py android-rt
W=$(mktemp -d)
trap 'sudo -A rm -rf --one-file-system -- "${W:?}"' EXIT
mkdir "$W/root" "$W/bringup"
sudo -A tar -xp -I zstd -f "$R/flipian-$V-root.tar.zst" -C "$W/root"
sudo -A tar -xp -I zstd -f "$R/flipian-$V-bringup.tar.zst" -C "$W/bringup"
sudo -A python3 -I ../tools/install/install.py stage-stock "$W/root"
for tree in "$W/root" "$W/bringup"; do
	sudo -A --preserve-env=FLIP_ROOT_AUTHORIZED_KEYS,FLIP_NO_REMOTE_ACCESS python3 provision-rootfs-access.py --apply "$tree"
done
REV=$REV SOURCE_DATE_EPOCH=$SOURCE_DATE_EPOCH FLIP_RAMDISK_DIR=$R ./make-images.sh "$W/root" "$W/bringup"

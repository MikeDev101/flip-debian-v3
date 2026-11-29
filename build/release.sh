#!/bin/bash
# A release of this build: the parts of the images that are this project's to redistribute. The stock runtime
# (/opt/android, extracted from the phone's firmware: install.py stock-paths) and the stock kernel (in the boot
# images) are left out; build/assemble.sh adds them on the user's computer from the user's own phone.
#   release.sh VERSION        after FLIP_NO_REMOTE_ACCESS=1 build-all.sh, on a clean checkout
# Writes out/release/VERSION/: flipian-VERSION-root.tar.zst (the main root), flipian-VERSION-bringup.tar.zst (stage
# 1's root), ramdisk-{boot,rescue}.cpio.gz, libpropshim.so, release.env (the commit and time the images are made with),
# flipian-VERSION-sources.tar (the source of every binary in it: release-sources.py), SHA256SUMS.
set -euo pipefail
cd "$(dirname "$0")"
die() { echo "release: $*" >&2; exit 1; }
[ $# -eq 1 ] && [[ $1 =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "usage: $0 vMAJOR.MINOR.PATCH"
V=$1
[ -z "$(git status --porcelain --untracked-files=no)" ] || die "the checkout has changes: a release names its commit"
REV=$(git rev-parse HEAD)
SOURCE_DATE_EPOCH=$(git log -1 --format=%ct)
for f in out/rootfs-1g.ext4 out/ramdisk-boot.cpio.gz out/ramdisk-rescue.cpio.gz; do
	[ -s "$f" ] && [ "$f" -nt ../.git/HEAD ] || die "$f is missing or older than the checkout: run build-all.sh first"
done
# No remote access in a release: a key here would open every phone it is flashed on to its holder.
sudo -A test ! -s rootfs/root/.ssh/authorized_keys || die "rootfs has authorized SSH keys: build with FLIP_NO_REMOTE_ACCESS=1"
sudo -A test ! -s rootfs-bringup/root/.ssh/authorized_keys || die "rootfs-bringup has authorized SSH keys"
# Nothing of the build machine: neither this checkout's path nor the home folder appears in a file of either root.
for tree in rootfs rootfs-bringup; do
	leaked=$(sudo -A grep -rlaF -e "$(realpath ..)" -e "$HOME/" "$tree" 2>/dev/null | head -3 || true)   # none: grep fails
	[ -z "$leaked" ] || die "$tree names the build machine's paths: $leaked"
done
mapfile -t stock < <(python3 -I ../tools/install/install.py stock-paths)
for p in "${stock[@]}"; do sudo -A test ! -e "rootfs-bringup$p" || die "the bring-up root holds stock $p"; done
O=out/release/$V
rm -rf "$O"; mkdir -p "$O"
pack() {  # TREE OUTPUT [EXCLUDED...]
	local tree=$1 output=$2; shift 2
	sudo -A tar --sort=name --format=gnu --mtime="@$SOURCE_DATE_EPOCH" --owner=0 --group=0 --numeric-owner \
		"${@/#/--exclude=.}" -cf - -C "$tree" . | zstd -19 -T0 -q > "$output"
}
pack rootfs "$O/flipian-$V-root.tar.zst" "${stock[@]}"
pack rootfs-bringup "$O/flipian-$V-bringup.tar.zst"
cp out/ramdisk-boot.cpio.gz out/ramdisk-rescue.cpio.gz "$O/"
cp android-rt/system/lib/libpropshim.so "$O/"         # ours, built against the stock bionic: it lives in /opt/android
printf 'VERSION=%s\nREV=%s\nSOURCE_DATE_EPOCH=%s\n' "$V" "$REV" "$SOURCE_DATE_EPOCH" > "$O/release.env"
# the complete source of every binary it ships (Debian's packages, TCL's kernel tree for the modules, FFmpeg)
SOURCE_DATE_EPOCH=$SOURCE_DATE_EPOCH python3 -B release-sources.py rootfs "$O/flipian-$V-sources.tar"
(cd "$O" && sha256sum flipian-* ramdisk-* libpropshim.so release.env > SHA256SUMS)
ls -l "$O"

#!/bin/bash
# The flashable images from the two configured trees: the main root (out/rootfs-1g.ext4), stage 1's bring-up root
# (out/rootfs-432m.ext4) and the boot and rescue images (mkboot.sh, with the stock kernel). Run by build-all.sh and by
# assemble.sh (a release), so both make the same bytes from the same trees, commit and time.
#   make-images.sh ROOT BRINGUP
# REV and SOURCE_DATE_EPOCH default to this checkout's commit; FLIP_RAMDISK_DIR=DIR packs DIR/ramdisk-{boot,rescue}
# .cpio.gz instead of building the ramdisks.
set -euo pipefail
cd "$(dirname "$0")"
[ $# -eq 2 ] || { echo "usage: $0 ROOT BRINGUP" >&2; exit 2; }
ROOT=$1 BRINGUP=$2
SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-$(git log -1 --format=%ct 2>/dev/null || echo 1700000000)}
export SOURCE_DATE_EPOCH TZ=UTC LC_ALL=C
REV=${REV:-$(git rev-parse HEAD 2>/dev/null || echo unknown)}
mkdir -p out
ext4() {  # TREE IMAGE SIZE LABEL: same bytes for the same tree and commit; features the stock 4.14 kernel mounts rw
	local seed
	seed=$(printf '%s:%s:%s' "$4" "$REV" "$SOURCE_DATE_EPOCH" | sha256sum | cut -d' ' -f1)
	rm -f "$2"
	sudo -A tar --sort=name --format=gnu --mtime="@$SOURCE_DATE_EPOCH" --owner=0 --group=0 --numeric-owner -cf - -C "$1" . | \
		E2FSPROGS_FAKE_TIME="$SOURCE_DATE_EPOCH" /usr/sbin/mkfs.ext4 -q -F -L "$4" -O ^orphan_file,^metadata_csum_seed \
		-U "${seed:0:8}-${seed:8:4}-4${seed:13:3}-8${seed:17:3}-${seed:20:12}" \
		-E "root_owner=0:0,hash_seed=${seed:32:8}-${seed:40:4}-4${seed:45:3}-9${seed:49:3}-${seed:52:12}" -d - "$2" "$3"
	e2fsck -fn "$2" | tail -1
}
ext4 "$ROOT" out/rootfs-1g.ext4 1G flip-root
ext4 "$BRINGUP" out/rootfs-432m.ext4 432M flip-bringup
python3 -I ../tools/lpsuper.py bringup-image out/rootfs-432m.ext4    # the slot and its margin, or the build stops
for flavour in boot rescue; do
	FLAVOUR=$flavour FLIP_RAMDISK=${FLIP_RAMDISK_DIR:+$FLIP_RAMDISK_DIR/ramdisk-$flavour.cpio.gz} ./mkboot.sh >/dev/null
done
(cd out && sha256sum rootfs-1g.ext4 rootfs-432m.ext4 flip-boot.img flip-rescue.img flip-boot-in-recovery.img flip-rescue-in-boot.img > SHA256SUMS.local && sha256sum -c SHA256SUMS.local >/dev/null)
ls -l out/rootfs-1g.ext4 out/rootfs-432m.ext4 out/flip-boot.img out/flip-rescue.img out/flip-boot-in-recovery.img out/flip-rescue-in-boot.img out/SHA256SUMS.local

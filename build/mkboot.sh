#!/bin/bash
# Build the Debian boot image: stock (running) kernel + stock dtb + our ramdisk.
# Output: out/flip-{boot,rescue}.img, including the partition's AVB footer (and the same for the other
# partition: flip-boot-in-recovery.img, flip-rescue-in-boot.img), and the ramdisk alone
# (out/ramdisk-{boot,rescue}.cpio.gz). FLIP_RAMDISK=FILE packs that ramdisk instead of building one: a release ships
# its ramdisks, and build/assemble.sh packs them with the phone's own stock kernel (the kernel is not ours to ship).
set -euo pipefail
cd "$(dirname "$0")"
# The ramdisk's time is the last commit of what goes into this image (not of the whole tree): the image's bytes
# change only when its content does, so the phone's boot and recovery partitions can be compared byte for byte with
# a build of any later commit (tools/acceptance/phone-drift; they differed by the time alone, 2026-11-22).
INPUTS="initramfs mkboot.sh fetch-busybox.sh tools/fbkeys.c tools/reboot2.c tools/flip-bootanim.c tools/flip-run-file.h tools/boot-art.h rootfs-overlay/usr/local/lib/flip/flip-run.sh ../tools/avb-footer.py"
SOURCE_DATE_EPOCH=$(git log -1 --format=%ct -- $INPUTS 2>/dev/null || true)
SOURCE_DATE_EPOCH=${SOURCE_DATE_EPOCH:-1700000000}
export TZ=UTC LC_ALL=C
STOCK=../stock/unpack
OUT=out
# The stock kernel, dtb and recovery dtbo come from the stock boot and recovery images (the phone's own
# boot/recovery partition dumps), unpacked once.
for need in boot/kernel boot/dtb recovery/recovery_dtbo; do
	[ -s "$STOCK/$need" ] || unpack_bootimg --boot_img "../stock/${need%%/*}.img" --out "$STOCK/${need%%/*}" >/dev/null
done
mkdir -p "$OUT"
FLAVOUR=${FLAVOUR:-boot}
# Each image is also made for the other partition (its vbmeta names the partition; LK resets on another's):
# flip-boot-in-recovery.img is what stage 1 boots the bring-up root with, flip-rescue-in-boot.img the BROM
# catcher's last resort.
case "$FLAVOUR" in
boot) AVB_STOCK=../stock/boot.img OTHER=recovery AVB_OTHER=../stock/recovery.img ;;
rescue) AVB_STOCK=../stock/recovery.img OTHER=boot AVB_OTHER=../stock/boot.img ;;
*) echo "unknown image flavour: $FLAVOUR" >&2; exit 1 ;;
esac
for dump in "$AVB_STOCK" "$AVB_OTHER"; do [ -f "$dump" ] || { echo "missing stock partition dump: $dump" >&2; exit 1; }; done
RAMDISK=$OUT/ramdisk-$FLAVOUR.cpio.gz

# --- ramdisk -------------------------------------------------------------
if [ -n "${FLIP_RAMDISK:-}" ]; then
	[ -s "$FLIP_RAMDISK" ] || { echo "no ramdisk at $FLIP_RAMDISK" >&2; exit 1; }
	[ "$(realpath "$FLIP_RAMDISK")" = "$(realpath -m "$RAMDISK")" ] || cp "$FLIP_RAMDISK" "$RAMDISK"
else
rm -rf "$OUT/rd"; mkdir -p "$OUT/rd"/{bin,sbin,etc,dev,proc,sys,tmp,run,newroot,var/lib/misc}
install -m 0755 initramfs/init "$OUT/rd/init"
install -m 0755 busybox.static "$OUT/rd/bin/busybox"
install -m 0755 tools/fbkeys "$OUT/rd/bin/fbkeys"
install -m 0755 tools/reboot2 "$OUT/rd/bin/reboot2"
install -m 0755 tools/flip-bootanim "$OUT/rd/bin/flip-bootanim"
install -D -m 0644 rootfs-overlay/usr/local/lib/flip/flip-run.sh "$OUT/rd/lib/flip/flip-run.sh"   # the stage-2 watchdog's run_marker
sed -i "s/^FLAVOUR=boot /FLAVOUR=$FLAVOUR /" "$OUT/rd/init"
find "$OUT/rd" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
(cd "$OUT/rd" && find . | LC_ALL=C sort | cpio -o -H newc --owner=0:0 --reproducible --quiet | gzip -9 -n) > "$RAMDISK"
fi

# --- boot image (values from unpack_bootimg of stock boot/recovery) --------
mkbootimg \
	--header_version 2 \
	--kernel "$STOCK/boot/kernel" \
	--ramdisk "$RAMDISK" \
	--dtb "$STOCK/boot/dtb" \
	--recovery_dtbo "$STOCK/recovery/recovery_dtbo" \
	--base 0x40000000 --kernel_offset 0x00008000 --ramdisk_offset 0x05000000 \
	--tags_offset 0x04000000 --dtb_offset 0x04000000 \
	--pagesize 2048 --os_version 11.0.0 --os_patch_level 2021-09 \
	--board RUPEJ1J0CT00 \
	--cmdline "bootopt=64S3,32S1,32S1 buildvariant=user ${EXTRA_CMDLINE:-}" \
	-o "$OUT/flip-$FLAVOUR.raw.img"
# LK still parses AVB metadata on the unlocked phone. Writing only the payload
# leaves an old footer pointing into the new image and prevented normal boot.
python3 ../tools/avb-footer.py "$OUT/flip-$FLAVOUR.raw.img" "$AVB_STOCK" "$OUT/flip-$FLAVOUR.img"
python3 ../tools/avb-footer.py "$OUT/flip-$FLAVOUR.raw.img" "$AVB_OTHER" "$OUT/flip-$FLAVOUR-in-$OTHER.img" >/dev/null
ls -l "$OUT/flip-$FLAVOUR.img" "$OUT/flip-$FLAVOUR-in-$OTHER.img"

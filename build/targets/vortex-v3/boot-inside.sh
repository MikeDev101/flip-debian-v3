#!/bin/bash
# The container's half of build-boot.sh: kernel, modules, Wi-Fi and Bluetooth, and the two ramdisks. /src is this
# repository (read-only), /art is $VORTEX_ARTIFACTS, with the kernel's source in /art/linux.
set -euo pipefail
[ -f /.dockerenv ] || { echo "boot-inside.sh runs in the build container only (build-boot.sh)" >&2; exit 1; }
TARGET=/src/build/targets/vortex-v3 LINUX=/art/linux OUT=/art/kernel-out IN=/art/inputs BOOT=/art/boot
RAMDISK_ADDRESS=$((0x45000000))              # where the boot loader puts it (pack-boot.py)
export ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- LC_ALL=C TZ=UTC
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0='*'
SOURCE_DATE_EPOCH=$(git -C "$LINUX" log -1 --format=%ct); export SOURCE_DATE_EPOCH
KBUILD_BUILD_TIMESTAMP=$(date -u -d "@$SOURCE_DATE_EPOCH"); export KBUILD_BUILD_TIMESTAMP
export KBUILD_BUILD_USER=vortex KBUILD_BUILD_HOST=build     # not this computer's: the phone shows them
version=$(make -s -C "$LINUX" kernelversion)
[ "$version" = "$KERNEL_VERSION" ] || { echo "the kernel is $version, build.env says $KERNEL_VERSION" >&2; exit 1; }
mkdir -p "$OUT/recovery" "$OUT/firmware" "$OUT/arch/arm64/boot" "$BOOT"
rm -f "${BOOT:?}"/*
make=(make -C "$LINUX" O="$OUT" -j"$BUILD_JOBS")

echo "== recovery programs"
for program in vortex-recovery-ui vortex-keycheck vortex-restart2; do
	"${CROSS_COMPILE}gcc" -static -O2 -s -Wall -I"$TARGET/tools" "$TARGET/tools/$program.c" -o "$OUT/recovery/$program" -lm
done
if [ ! -x "$OUT/recovery/dropbearmulti" ]; then
	source=/tmp/dropbear; mkdir -p "$source"
	tar -xjf "$IN/dropbear-2025.89.tar.bz2" -C "$source" --strip-components=1
	(cd "$source" && ./configure --host=aarch64-linux-gnu --disable-zlib --disable-lastlog --disable-utmp --disable-utmpx \
		--disable-wtmp --disable-wtmpx --disable-shadow --enable-static CFLAGS='-Os -ffunction-sections -fdata-sections' \
		LDFLAGS='-static -Wl,--gc-sections' && make -j"$BUILD_JOBS" PROGRAMS="dropbear dropbearkey scp" MULTI=1 STATIC=1) >/tmp/dropbear.log 2>&1 \
		|| { tail -40 /tmp/dropbear.log; exit 1; }
	"${CROSS_COMPILE}strip" -o "$OUT/recovery/dropbearmulti" "$source/dropbearmulti"
fi

echo "== recovery ramdisk (inside the kernel)"
list=$OUT/vortex-initramfs.list
cat > "$list" <<L
dir /bin 0755 0 0
dir /sbin 0755 0 0
dir /dev 0755 0 0
dir /proc 0555 0 0
dir /sys 0555 0 0
dir /run 0755 0 0
dir /sd 0755 0 0
dir /newroot 0755 0 0
nod /dev/console 0600 0 0 c 5 1
nod /dev/null 0666 0 0 c 1 3
file /init $TARGET/initramfs/init 0755 0 0
file /bin/busybox $IN/busybox-aarch64 0755 0 0
slink /bin/sh /bin/busybox 0777 0 0
file /sbin/e2fsck $IN/e2fsck-aarch64 0755 0 0
L
for script in vortex-arm64-sd vortex-arm64-emmc vortex-recovery vortex-boot-class; do
	echo "file /bin/$script $TARGET/initramfs/$script 0755 0 0"
done >> "$list"
for program in vortex-recovery-ui vortex-keycheck vortex-restart2; do
	echo "file /bin/$program $OUT/recovery/$program 0755 0 0"
done >> "$list"

echo "== second ramdisk (beside the kernel): the recovery's SSH, and your public key"
extra=/tmp/ramdisk
mkdir -p "$extra"/{etc,usr/sbin,usr/bin,root/.ssh}
chmod 0700 "$extra/root" "$extra/root/.ssh"
printf 'root:x:0:0:root:/root:/bin/sh\n' > "$extra/etc/passwd"
printf 'root:x:0:\n' > "$extra/etc/group"
printf 'VORTEX_EXTRD_MARKER_K122\n' > "$extra/etc/vortex-extrd-marker"
install -m 0755 "$OUT/recovery/dropbearmulti" "$extra/usr/sbin/dropbearmulti"
ln -s dropbearmulti "$extra/usr/sbin/dropbear"
ln -s ../sbin/dropbearmulti "$extra/usr/bin/dropbearkey"
ln -s ../sbin/dropbearmulti "$extra/usr/bin/scp"
[ ! -f /access/ssh ] || install -m 0600 /access/ssh "$extra/root/.ssh/authorized_keys"
find "$extra" -exec touch -h -d "@$SOURCE_DATE_EPOCH" {} +
(cd "$extra" && find . -mindepth 1 | sort | cpio -o -H newc --owner 0:0 --reproducible --quiet | gzip -9 -n) > "$BOOT/ramdisk.cpio.gz"

echo "== device tree, with that ramdisk's place in memory"
cat > "$OUT/vortex-v3-boot.dts" <<D
/dts-v1/;
/include/ "vortex-v3.dts"
/ {
	chosen {
		linux,initrd-start = <0x0 $(printf '0x%x' "$RAMDISK_ADDRESS")>;
		linux,initrd-end = <0x0 $(printf '0x%x' $((RAMDISK_ADDRESS + $(stat -c %s "$BOOT/ramdisk.cpio.gz"))))>;
	};
};
D
dtc -q -I dts -O dtb -i "$LINUX/arch/arm64/boot/dts/mediatek/vortex-v3" \
	-o "$OUT/arch/arm64/boot/vortex-v3-arm64.dtb" "$OUT/vortex-v3-boot.dts"
dtc -q -@ -I dts -O dtb -o "$BOOT/boot-loader.dtb" "$TARGET/boot-loader.dts"      # the boot loader's own (pack-boot.py)
rm -f "$OUT/arch/arm64/kernel/head.o"        # it contains that device tree, which make does not know

echo "== kernel"
"${make[@]}" -s vortex_v3_defconfig
"$LINUX/scripts/config" --file "$OUT/.config" --set-str INITRAMFS_SOURCE "$list"
if [ -f /outer-lcd.bin ]; then
	cp /outer-lcd.bin "$OUT/firmware/vortex,v3-outer-lcd.bin"
	"$LINUX/scripts/config" --file "$OUT/.config" --set-str EXTRA_FIRMWARE "vortex,v3-outer-lcd.bin" --set-str EXTRA_FIRMWARE_DIR "$OUT/firmware"
fi
"${make[@]}" -s olddefconfig
# Every option the defconfig sets has to hold: a changed dependency drops one without a word
grep '^CONFIG_' "$LINUX/arch/arm64/configs/vortex_v3_defconfig" | while read -r line; do
	case $line in CONFIG_INITRAMFS_SOURCE=*|CONFIG_EXTRA_FIRMWARE*) continue ;; esac
	grep -qxF -- "$line" "$OUT/.config" || { echo "kernel option did not hold: $line" >&2; exit 1; }
done
"${make[@]}" Image.gz modules > "$OUT/build.log" 2>&1 || { tail -60 "$OUT/build.log"; exit 1; }
for symbol in vortex_v3_boot_fdt vortex_dbi_dma_probe vortex_bl_probe; do
	grep -q " $symbol\$" "$OUT/System.map" || { echo "the kernel has no $symbol" >&2; exit 1; }
done
cp "$OUT/arch/arm64/boot/Image.gz" "$OUT/System.map" "$BOOT/"
cp "$OUT/.config" "$BOOT/kernel.config"

echo "== modules, Wi-Fi and Bluetooth"
wireless=/art/wireless/build
rm -rf "$wireless/modules"                   # an older kernel's
JOBS=$BUILD_JOBS "$LINUX/vortex-v3/wireless/build.sh" "$OUT" "$wireless" > "$OUT/wireless.log" 2>&1 || { tail -60 "$OUT/wireless.log"; exit 1; }
release=$(cat "$OUT/include/config/kernel.release")
stage=/art/modules-stage
rm -rf "${stage:?}" /art/modules
"${make[@]}" -s INSTALL_MOD_PATH="$stage" INSTALL_MOD_STRIP=1 modules_install
mkdir -p /art/modules
cp -r "$wireless/modules/lib/modules/$release/extra" "$stage/lib/modules/$release/extra"
for module in wlan_gen2 mtk_stp_wmt_soc mtk_btif_drv vortex_btstp vortex_ccci powervr; do      # Wi-Fi, chip, Bluetooth, modem, graphics
	[ -n "$(find "$stage/lib/modules/$release" -name "$module.ko")" ] || { echo "no module $module" >&2; exit 1; }
done
rm -f "$stage/lib/modules/$release/build" "$stage/lib/modules/$release/source"
mv "$stage/lib/modules/$release" "/art/modules/$release"
rm -rf "${stage:?}"
echo "== $release: $(stat -c %s "$BOOT/Image.gz") bytes of kernel, $(find "/art/modules/$release" -name '*.ko' | wc -l) modules"

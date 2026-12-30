#!/bin/sh
# Run on the V3 under the 4.14 kernel. Nothing here writes to a partition.
set -eu
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
umask 077
cd /run/lte
for f in * ; do [ -e "/run/$f" ] || ln -s "/run/lte/$f" "/run/$f"; done
rm -rf /run/v3-nvram-fstab /run/v3-modem
cp -a v3-nvram-fstab /run/; ln -s v3-nvram-fstab /run/v3-modem
grep -qx PARTNAME=super /sys/class/block/mmcblk0p44/uevent
grep -qx PARTNAME=nvram /sys/class/block/mmcblk0p14/uevent
dmsetup info v3-vendor >/dev/null 2>&1 || dmsetup create --readonly --noudevsync v3-vendor --table '0 411320 linear /dev/mmcblk0p44 983040'
dmsetup mknodes v3-vendor || true
mkdir -p /run/vortex-stock-vendor
busybox mount -t ext4 -o ro,noload /dev/mapper/v3-vendor /run/vortex-stock-vendor
mkdir -p /run/nvram-live-input
busybox dd if=/dev/mmcblk0p14 of=/run/nvram-live-input/nvram.img bs=4096 2>/dev/null
busybox cmp -s /dev/mmcblk0p14 /run/nvram-live-input/nvram.img
sha256sum /dev/mmcblk0p14 /dev/mmcblk0p5 /dev/mmcblk0p6 /dev/mmcblk0p9 /dev/mmcblk0p10 /dev/mmcblk0p2 /dev/mmcblk0p13 > /run/parts.before
/bin/sh /run/lte/modem-stock-inputs-test.sh /run/nvram-live-input/nvram.img

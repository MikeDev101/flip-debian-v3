#!/bin/bash
# Stage 2 (run while the bring-up Debian from super's tail is up, see stage 1):
#  - cache    -> fresh ext4 'flip-state' with devmode enabled
#  - super    -> golden Debian root (from offset 0; refused unless it ends before the running
#                bring-up rootfs, which fills the last 436 MiB of super: build/initramfs/init)
#  - userdata -> main Debian root, grown to the whole partition   (wipes Android data)
#  - boot     -> flip-boot.img, recovery -> flip-rescue.img
#  - para     -> no pending recovery request
# then reboot into main.
set -euo pipefail
T=$(dirname "$(realpath "$0")")
B=$T/../build/out
F="$T/flip"

[ "$("$F" state)" = debian ] || { echo "Debian not reachable"; exit 1; }
"$F" commit
[ "$("$F" ssh 'cat /run/flip-root')" = legacy ] || { echo "not running from the bring-up root; refusing"; exit 1; }

echo "== state partition"
"$F" ssh 'set -e
	for u in /sys/class/block/*/uevent; do grep -q "^PARTNAME=cache$" $u && P=/dev/$(basename $(dirname $u)); done
	umount /state 2>/dev/null || true
	mkfs.ext4 -q -F -L flip-state -O ^orphan_file,^metadata_csum_seed $P
	mount -t ext4 -o rw,noatime,data=journal $P /state
	mkdir -p /state/logs; echo 0 > /state/attempts; touch /state/devmode; sync
	echo "state ok on $P"'
"$F" commit

echo "== golden -> super"
# The loop's status is its last device's (never super's on a phone): end with true, the number check decides.
super_sectors=$("$F" ssh 'for u in /sys/class/block/*/uevent; do grep -q "^PARTNAME=super$" $u && cat ${u%/uevent}/size; done; true')
golden_mib=$(( ($(stat -c %s "$B/rootfs-1g.ext4") + 1048575) / 1048576 ))
[[ $super_sectors =~ ^[0-9]+$ ]] && [ "$golden_mib" -le $((super_sectors / 2048 - 436)) ] ||
	{ echo "golden root ($golden_mib MiB) would overwrite the bring-up root at the end of super; refusing"; exit 1; }
"$F" flash super "$B/rootfs-1g.ext4"
"$F" ssh 'set -e
	for u in /sys/class/block/*/uevent; do grep -q "^PARTNAME=super$" $u && P=/dev/$(basename $(dirname $u)); done
	e2fsck -fy $P >/dev/null || [ $? -le 1 ]; tune2fs -L flip-golden $P >/dev/null; echo "golden ok on $P"'

echo "== main -> userdata"
"$F" flash userdata "$B/rootfs-1g.ext4"
"$F" ssh 'set -e
	for u in /sys/class/block/*/uevent; do grep -q "^PARTNAME=userdata$" $u && P=/dev/$(basename $(dirname $u)); done
	e2fsck -fy $P >/dev/null || [ $? -le 1 ]; resize2fs $P >/dev/null 2>&1; e2fsck -fn $P | tail -1'
"$F" commit

echo "== boot images"
"$F" flash boot "$B/flip-boot.img"
"$F" flash recovery "$B/flip-rescue.img"

echo "== bootloader message"
# A recovery request left in para makes the bootloader start recovery, now the rescue image, on every boot. Stock
# Android leaves one when it cannot unlock userdata (seen on a 4058G: --reason=init_user0_failed). Clear the
# 2048-byte message as stock recovery does when it finishes.
"$F" ssh 'for u in /sys/class/block/*/uevent; do grep -q "^PARTNAME=para$" $u && P=/dev/$(basename $(dirname $u)); done; [ -n "${P:-}" ] && dd if=/dev/zero of=$P bs=2048 count=1 conv=notrunc,fsync 2>/dev/null && [ -z "$(head -c 2048 $P | tr -d "\0")" ] && echo "para: no recovery request"' ||
	{ echo "could not clear the bootloader message in para: the phone would start the rescue image"; exit 1; }

echo "== reboot into main"
"$F" reboot
sleep 15
"$F" wait 400
"$F" commit
"$F" ssh 'echo root=$(cat /run/flip-root) attempt=$(cat /run/flip-attempt); df -h / /state | tail -2'

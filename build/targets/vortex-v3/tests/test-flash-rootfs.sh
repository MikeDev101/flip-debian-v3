#!/usr/bin/env bash
# Host test of flash-rootfs.sh with files standing in for the phone's disk: what it must refuse, and one write.
set -euo pipefail
flash="$(cd "$(dirname "$0")/.." && pwd)/flash-rootfs.sh"
T=$(mktemp -d); trap 'rm -rf "${T:?}"' EXIT
truncate -s 8M "$T/rootfs.ext4"; /sbin/mkfs.ext4 -q -F "$T/rootfs.ext4"; (cd "$T" && sha256sum rootfs.ext4 > SHA256SUMS)
usb=$T/sys/devices/usb1/1-1 lun=$T/sys/devices/usb1/1-1/host0/lun; mkdir -p "$lun" "$T/sys/block/sdz" "$T/dev"
export VORTEX_FLASH_SYS=$T/sys VORTEX_FLASH_DEV=$T/dev VORTEX_FLASH_MOUNTS=$T/mounts
reset() {
	echo 0e8d > "$usb/idVendor"; echo 201c > "$usb/idProduct"; echo VORTEXV3-DIAG > "$usb/serial"
	ln -sfn "$lun" "$T/sys/block/sdz/device"; echo $((12394135552 / 512)) > "$T/sys/block/sdz/size"; echo 0 > "$T/sys/block/sdz/ro"
	: > "$T/mounts"; truncate -s 0 "$T/dev/sdz"; truncate -s 12394135552 "$T/dev/sdz"
}
refuses() {   # WHAT MESSAGE
	if out=$("$flash" "$T/rootfs.ext4" --write 2>&1); then echo "FAIL: accepted $1"; exit 1; fi
	grep -q "$2" <<< "$out" || { echo "FAIL: $1: $out"; exit 1; }
	[ "$(du -k "$T/dev/sdz" | cut -f1)" = 0 ] || { echo "FAIL: wrote despite $1"; exit 1; }
	echo "PASS refuses $1"
}
reset; echo 1234 > "$usb/idVendor"; refuses "another USB disk" "0 recovery disks"
reset; echo 62333952 > "$T/sys/block/sdz/size"; refuses "a disk of another size (microSD)" "microSD"
reset; echo 1 > "$T/sys/block/sdz/ro"; refuses "a read-only export" "read-only"
reset; echo "$T/dev/sdz /media ext4 rw 0 0" > "$T/mounts"; refuses "a mounted disk" "mounted"
reset; sed -i 's/^./x/' "$T/SHA256SUMS"; refuses "an image that is not in SHA256SUMS" "SHA256SUMS"
(cd "$T" && sha256sum rootfs.ext4 > SHA256SUMS)
"$flash" "$T/rootfs.ext4" | grep -q 'nothing written'; [ "$(du -k "$T/dev/sdz" | cut -f1)" = 0 ]; echo "PASS writes nothing without --write"
"$flash" "$T/rootfs.ext4" --write 2>/dev/null | grep -q '^PASS'; cmp -n "$(stat -c %s "$T/rootfs.ext4")" "$T/rootfs.ext4" "$T/dev/sdz"
[ "$(stat -c %s "$T/dev/sdz")" = 12394135552 ]; echo "PASS writes and reads back"

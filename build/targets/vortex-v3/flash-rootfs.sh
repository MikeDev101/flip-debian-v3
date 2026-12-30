#!/usr/bin/env bash
# Write the root filesystem image to the phone's internal storage over the recovery's USB mass storage.
#
#   flash-rootfs.sh IMAGE             check everything and say what would be written; writes nothing
#   sudo flash-rootfs.sh IMAGE --write
#
# First, on the phone: recovery > USB recovery tools > Internal storage, read-write, mass storage on. This REPLACES the
# Debian system and all its data on the phone's userdata partition: back it up first (docs/platform/vortex-v3/IMAGE.md).
# Only a disk that is this phone's recovery export, is exactly as large as its userdata partition (so never the
# microSD), is writable and is not mounted is accepted. IMAGE is checked against the SHA256SUMS beside it, and read
# back from the phone afterwards.
set -euo pipefail
USERDATA_BYTES=12394135552                  # mmcblk0p45 (docs/platform/vortex-v3/HANDOFF.md)
SYS=${VORTEX_FLASH_SYS:-/sys} DEV=${VORTEX_FLASH_DEV:-/dev} MOUNTS=${VORTEX_FLASH_MOUNTS:-/proc/mounts}   # host tests
die() { echo "flash-rootfs: $*" >&2; exit 1; }
[ $# -ge 1 ] && [ $# -le 2 ] && { [ $# -eq 1 ] || [ "$2" = --write ]; } || { sed -n '2,/^set/p' "$0" | sed '$d' >&2; exit 2; }
image=$(realpath "$1") write=${2:-}
[ -f "$image" ] || die "no image $image"
name=$(basename "$image")
(cd "$(dirname "$image")" && grep -E "^[0-9a-f]{64}  ${name//./\\.}\$" SHA256SUMS | sha256sum -c --quiet) \
	|| die "$name does not match the SHA256SUMS beside it"
bytes=$(stat -c %s "$image")
[ "$bytes" -le "$USERDATA_BYTES" ] || die "$name is larger than the partition"
[ "$(od -An -tx1 -j1080 -N2 "$image" | tr -d ' ')" = 53ef ] || die "$name is not a raw ext4 image (the .zst is for SSH)"

found=()
for block in "$SYS"/block/sd*; do
	[ -e "$block/size" ] || continue
	usb=$(realpath "$block/device")
	while [ "$usb" != / ] && [ ! -f "$usb/idVendor" ]; do usb=$(dirname "$usb"); done
	[ "$usb" != / ] || continue
	[ "$(cat "$usb/idVendor"):$(cat "$usb/idProduct"):$(cat "$usb/serial" 2>/dev/null)" = 0e8d:201c:VORTEXV3-DIAG ] || continue
	found+=("$block")
done
[ ${#found[@]} -eq 1 ] || die "${#found[@]} recovery disks found, need exactly one: on the phone, recovery > USB recovery tools > mass storage"
block=${found[0]} disk=$DEV/$(basename "${found[0]}")
size=$(( $(cat "$block/size") * 512 ))
[ "$size" -eq "$USERDATA_BYTES" ] || die "$disk has $size bytes, the phone's internal storage $USERDATA_BYTES: is the microSD exported, or nothing?"
! grep -qE "^$disk[0-9]* " "$MOUNTS" || die "$disk is mounted on this computer: unmount it first"
[ "$(cat "$block/ro")" = 0 ] || die "$disk is read-only: switch the export to read-write in the recovery"

echo "$name ($bytes bytes) -> $disk (the phone's internal storage, $size bytes)"
if [ "$write" != --write ]; then echo "checks passed; nothing written (add --write)"; exit 0; fi
# direct: the progress is what the phone has, not what this computer has put into its memory
dd if="$image" of="$disk" bs=4M oflag=direct conv=fsync,notrunc status=progress
blockdev --flushbufs "$disk" 2>/dev/null || true
echo "Written. Reading it back to compare, a few minutes without output; leave the phone connected."
cmp -n "$bytes" "$image" "$disk" || die "what the phone holds differs from the image: do not boot it, write it again"
echo "PASS: written and read back. On the phone: mass storage off, then Reboot into Debian."

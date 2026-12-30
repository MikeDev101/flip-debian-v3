#!/usr/bin/env bash
# Reads the phone's exported storage twice over USB and compares both with the checksum that the phone computed itself.
# The first read is kept as the backup image if it matches. Nothing is written to the phone.
#   sudo usb-read-test.sh SHA256 IMAGE
# The checksum, in the recovery's root shell, with the storage neither mounted nor exported: sha256sum /dev/mmcblk0p45
set -euo pipefail
DISK="${VORTEX_DISK:-$(ls /dev/disk/by-id/usb-*VORTEXV3-DIAG* 2>/dev/null | grep -v part | head -1)}"
want="${1:-}" image="${2:-}"
[[ "$want" =~ ^[0-9a-f]{64}$ && -n "$image" ]] || { sed -n '4p' "$0" >&2; exit 2; }
[ -n "$DISK" ] || { echo "The phone's storage is not exported." >&2; exit 1; }
[ ! -e "$image" ] || { echo "$image exists already." >&2; exit 1; }
DISK="$(realpath "$DISK")"
[ -z "${VORTEX_DISK:-}" ] && { [ "$(blockdev --getro "$DISK")" = 1 ] || { echo "$DISK is not read-only." >&2; exit 1; }; }
! grep -q "^$DISK" /proc/mounts || { echo "$DISK is mounted." >&2; exit 1; }
trap 'rm -f "$image.part"' EXIT
since="$(date '+%F %T')" failed=0
resets() { journalctl -k --since "$since" 2>/dev/null | grep -cE 'usb .*: (reset|USB disconnect)|I/O error.*'"${DISK##*/}" || true; }
# Straight from the disk: a second read must not come from the computer's memory.
copy() { dd if="$DISK" bs=1M iflag=direct status=progress; }
for n in 1 2; do
	echo "Read $n of 2 from $DISK"
	if [ "$n" = 1 ]; then
		got="$(copy | tee "$image.part" | sha256sum)"
	else
		got="$(copy | sha256sum)"
	fi || { echo "FAIL: read $n broke off"; failed=1; break; }
	got="${got%% *}"
	if [ "$got" = "$want" ]; then echo "read $n matches: $got"; else echo "FAIL: read $n differs: $got"; failed=1; fi
	if [ "$n" = 1 ] && [ "$failed" = 0 ]; then
		[ -z "${SUDO_UID:-}" ] || chown "$SUDO_UID:$SUDO_GID" "$image.part"
		mv "$image.part" "$image"
		echo "backup: $image"
	fi
done
n="$(resets)"
echo "USB resets and disk errors: $n"
[ "$failed" = 0 ] && [ "$n" = 0 ] && echo "PASS: USB storage" || { echo "FAIL: USB storage"; exit 1; }

#!/usr/bin/env bash
# Hands-free Vortex V3 boot_a flasher (ADB -> reboot bootloader -> fastboot -> boot_a -> ADB).
set -euo pipefail

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
	echo "Usage: $0 <boot.img> [boot.sha256]" >&2
	exit 1
fi

IMG="$1"
SHA="${2:-}"
# The phone in fastboot: its serial number there, or the only one connected
FASTBOOT_SERIAL=${VORTEX_FASTBOOT_SERIAL:-}
in_fastboot() {
	local found; found=$(fastboot devices | awk 'NF { print $1 }')
	if [ -n "$FASTBOOT_SERIAL" ]; then grep -qxF -- "$FASTBOOT_SERIAL" <<<"$found"; return; fi
	[ -n "$found" ] || return 1
	[ "$(wc -l <<<"$found")" = 1 ] || { echo "ERROR: several phones in fastboot: set VORTEX_FASTBOOT_SERIAL" >&2; exit 1; }
	FASTBOOT_SERIAL=$found
}

[ -f "$IMG" ] || { echo "ERROR: image not found: $IMG" >&2; exit 1; }
# The boot loader reads the AVB footer at the end of boot_a (build/targets/vortex-v3/pack-boot.py). An image that is not
# the whole partition with its own footer leaves an old footer pointing into the new data: past a certain size it makes
# the boot loader loop (kernel #176).
python3 - "$IMG" <<'PY' || exit 1
import struct, sys
d = open(sys.argv[1], "rb").read()
ok = len(d) == 0x1800000 and d[-64:-60] == b"AVBf"
if ok:
    off, size = struct.unpack_from(">2Q", d, len(d) - 44)
    ok = d[off:off + 4] == b"AVB0" and off + size <= len(d) - 64
if not ok:
    sys.exit("ERROR: not a full boot_a image with its own AVB footer and vbmeta (rebuild with pack-boot.py)")
PY
if [ -n "$SHA" ]; then
	sha256sum -c "$SHA"
else
	sha256sum "$IMG"
fi

if ! in_fastboot; then
	echo "Checking battery capacity before flashing..."
	adb wait-for-device
	# Early after a boot the level may still be an estimate from the voltage under load, which can be far too low or too
	# high. The kernel says when it is good; older kernels say nothing, and are judged as before.
	DIAG=/sys/bus/platform/devices/mt6357-battery/soc_diag
	for i in $(seq 1 60); do
		SETTLED=$(adb shell "cat $DIAG 2>/dev/null" | tr -d '\r' | sed -n 's/^settled=//p')
		[ "$SETTLED" = 0 ] || break
		[ "$i" = 1 ] && echo "Waiting for the battery level to settle (up to 10 min)..."
		sleep 10
	done
	if [ "$SETTLED" = 0 ]; then
		echo "ERROR: the battery level did not settle; refusing to flash." >&2
		exit 1
	fi
	CAP=$(adb shell 'cat /sys/class/power_supply/battery/capacity 2>/dev/null' | tr -dc '0-9' || true)
	if [ -z "$CAP" ]; then
		echo "ERROR: battery capacity telemetry unavailable; refusing to flash (set VORTEX_ALLOW_LOW_BAT_FLASH=1 to override for stock recharge)." >&2
		[ "${VORTEX_ALLOW_LOW_BAT_FLASH:-0}" = "1" ] || exit 1
	elif [ "$CAP" -le 25 ] && [ "${VORTEX_ALLOW_LOW_BAT_FLASH:-0}" != "1" ]; then
		echo "ERROR: battery capacity ${CAP}% <= 25% mandatory cutoff; transition to stock 4.14.186 for recharging." >&2
		exit 1
	elif [ "$CAP" -le 30 ]; then
		echo "WARNING: low battery (${CAP}%, 26-30% band); avoid lengthy tests or unnecessary flashing." >&2
	else
		echo "Battery capacity: ${CAP}% (OK)"
	fi
	echo "Requesting hands-free reboot to bootloader via ADB..."
	adb wait-for-device
	adb shell 'nohup sudo -n sh -c "sleep 1; sync; reboot bootloader" >/dev/null 2>&1 &' || true
	for i in $(seq 1 30); do
		if in_fastboot; then
			break
		fi
		sleep 1
	done
fi

in_fastboot || {
	echo "ERROR: timed out waiting for the phone in fastboot" >&2
	exit 1
}

fastboot -s "$FASTBOOT_SERIAL" flash boot_a "$IMG"
fastboot -s "$FASTBOOT_SERIAL" reboot

echo "Waiting for ADB after reboot (up to 90s for cold boot / ext4 recovery)..."
timeout 90 adb wait-for-device
adb shell 'uname -a; echo "capacity=$(cat /sys/class/power_supply/battery/capacity 2>/dev/null) blockers=$(cat /sys/bus/platform/devices/mt6357-battery/charge_blockers 2>/dev/null)"'

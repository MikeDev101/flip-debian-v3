#!/bin/bash
# Unattended BROM catcher (runs as the systemd user unit flip-brom-catcher).
#
# Phase A: at the next BROM window flash flip-boot.img -> boot and
#          flip-rescue.img -> recovery, verify by read-back, reboot (bootmode 1),
#          then wait up to A_WAIT s for Debian or the rescue shell on USB.
# Phase B: if nothing answered, catch the next BROM window and put our Debian
#          rescue ramdisk in BOTH slots (each image with its partition's AVB footer), so normal boot enters rescue.
#          Debian only: never restore Android automatically.
#
# Log: build/logs/brom-catcher.log. Final line reports Debian/rescue or failure.
# NEVER use plain `mtk reset` here - it powers the phone off. flip-mtk reset reboots.
set -o pipefail
T=$(dirname "$(realpath "$0")")
B=$T/../build/out
LOG=$T/../build/logs/brom-catcher.log
A_WAIT=${A_WAIT:-720}
mkdir -p "$(dirname "$LOG")"
exec >>"$LOG" 2>&1
MTK=$T/flip-mtk
echo "=== $(date '+%F %T') catcher started (pid $$)"
. "$T/flip-lib.sh"
for pair in boot:flip-boot.img recovery:flip-rescue.img boot:flip-rescue-in-boot.img; do
	image=$B/${pair#*:}
	[ -s "$image" ] || { echo "Missing Debian image: $image"; exit 2; }
	flip_image_fits "${pair%%:*}" "$image" || exit 2
done

# flash_pair BOOTIMG RECIMG: loop until both are written and verified, then reboot
flash_pair() {
	local boot=$1 rec=$2 attempt=0 tmp ok
	while true; do
		attempt=$((attempt + 1))
		echo "--- $(date +%T) attempt $attempt: waiting for BROM, writing $(basename "$boot") + $(basename "$rec")"
		"$MTK" w boot,recovery "$boot,$rec" 2>&1 | grep -vE '^\.+$' | tail -6
		tmp=$(mktemp -d)
		"$MTK" r boot,recovery "$tmp/boot.bin,$tmp/rec.bin" 2>&1 | grep -vE '^\.+$' | tail -2
		ok=1
		cmp -s -n "$(stat -c %s "$boot")" "$boot" "$tmp/boot.bin" || ok=0
		cmp -s -n "$(stat -c %s "$rec")" "$rec" "$tmp/rec.bin" || ok=0
		rm -rf "$tmp"
		if [ $ok = 1 ]; then
			echo "$(date +%T) VERIFIED; rebooting (bootmode 1)"
			"$MTK" reset 2>&1 | grep -vE '^\.+$' | tail -2
			return 0
		fi
		echo "$(date +%T) not caught / verify failed, retrying"
		sleep 5
	done
}

# ---- phase A ------------------------------------------------------------------
flash_pair "$B/flip-boot.img" "$B/flip-rescue.img"
echo "$(date +%T) phase A: waiting up to ${A_WAIT}s for Debian/rescue"
if "$T/flip" wait "$A_WAIT"; then
	if [ "$("$T/flip" state)" = rescue ]; then
		echo "$(date '+%F %T') CATCHER RESCUE (phase A)"
		exit 0
	fi
	# the bring-up rootfs may lack flip-commit: `flip commit` falls back to raw flags
	"$T/flip" commit 2>&1 || { echo "CATCHER FAILED to commit Debian boot"; exit 1; }
	echo "$(date '+%F %T') CATCHER DONE state=$("$T/flip" state)"
	# unattended install + verification (Android is wiped; authorized)
	if [ "$("$T/flip" ssh 'cat /run/flip-root' 2>/dev/null)" = legacy ]; then
		echo "$(date +%T) running install-stage2"
		"$T/install-stage2.sh" 2>&1 || { echo "CATCHER FAILED stage2 install"; exit 1; }
	fi
	if ! "$T/flip" wait 600 || ! "$T/verify-phone.sh" 2>&1 | tail -3; then
		echo "CATCHER FAILED Debian verification"
		exit 1
	fi
	echo "$(date '+%F %T') CATCHER FINISHED state=$("$T/flip" state)"
	exit 0
fi

# ---- phase B ------------------------------------------------------------------
echo "$(date +%T) phase A FAILED (state=$("$T/flip" state)); booting Debian rescue at next BROM"
flash_pair "$B/flip-rescue-in-boot.img" "$B/flip-rescue.img"
if "$T/flip" wait "$A_WAIT"; then
	echo "$(date '+%F %T') CATCHER RESCUE state=$("$T/flip" state)"
	exit 0
fi
echo "$(date '+%F %T') CATCHER FAILED state=$("$T/flip" state); Debian rescue retained"
exit 1

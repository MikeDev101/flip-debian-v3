#!/usr/bin/env bash
# Does a reset of the phone also reset the MT6357? Restarts the phone. Procedure: CHARGING-HANG-BACKSTOPS.md, bench B.
# Usage: vortex-pmic-reset-bench.sh PROBE.ko reboot|bite-control|bite
set -euo pipefail
KO="$1" MODE="$2" MARK=0x5a5a
ADB=(adb -s VORTEXV3-DIAG)
probe() { "${ADB[@]}" shell "insmod /run/probe.ko $* && rmmod vortex-pmic-reset-probe; dmesg | grep 'reset-probe: marker' | tail -1"; }
boot_id() { timeout 15 "${ADB[@]}" shell cat /proc/sys/kernel/random/boot_id 2>/dev/null || true; }
case "$MODE" in reboot | bite) EXRST=1 ;; bite-control) EXRST=0 ;; *) sed -n 2,3p "$0"; exit 2 ;; esac
"${ADB[@]}" shell 'grep -qx charger_enabled=0 /sys/bus/platform/devices/mt6357-battery/charger_hw' || { echo "REFUSED: charger is on"; exit 1; }
"${ADB[@]}" push "$KO" /run/probe.ko >/dev/null
before="$(boot_id)"
echo "$MODE before: $(probe marker=$MARK exrst=$EXRST)"
if [ "$MODE" = reboot ]; then
	"${ADB[@]}" shell 'nohup sh -c "sleep 1; sync; reboot" >/dev/null 2>&1 &'
else
	# Opened and never fed: the watchdog resets the phone after its 30 s.
	"${ADB[@]}" shell 'sync; nohup sh -c "exec 3>/dev/watchdog; sleep 600" >/dev/null 2>&1 & sleep 2; cat /sys/class/watchdog/watchdog0/state'
	probe | sed 's/^/armed: /'
fi
start=$SECONDS
until after="$(boot_id)"; [ -n "$after" ] && [ "$after" != "$before" ]; do
	[ $((SECONDS - start)) -lt 180 ] || { echo "NO RETURN after 180 s"; exit 1; }
	sleep 3
done
echo "back after $((SECONDS - start)) s"
"${ADB[@]}" push "$KO" /run/probe.ko >/dev/null
echo "$MODE after:  $(probe)"
"${ADB[@]}" shell 'grep -E "^(charger_enabled|hw_shutdown_fault)=" /sys/bus/platform/devices/mt6357-battery/charger_hw; cat /sys/class/watchdog/watchdog0/bootstatus; dmesg | grep -iE "EXT4-fs.*(error|recover)|Oops|Unable to handle" | tail -3'

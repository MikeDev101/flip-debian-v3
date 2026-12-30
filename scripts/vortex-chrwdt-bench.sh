#!/usr/bin/env bash
# One supervised run of the charger-watchdog cutoff test (Kernel #148 or later, owner at the phone).
# Procedure and limits: docs/platform/vortex-v3/CHARGING-HANG-BACKSTOPS.md, bench A. Usage: vortex-chrwdt-bench.sh LOG
set -euo pipefail
LOG="${1:?usage: $0 LOG}"
adb -s VORTEXV3-DIAG shell sh -s <<'PHONE' | tee "$LOG"
D=/sys/bus/platform/devices/mt6357-battery
get() { sed -n "s/^$2=//p" "$D/$1"; }
off() { echo 0 > $D/charge_supervised_auth_sec; }
trap off EXIT; trap 'exit 1' HUP INT TERM
vbus=$(cat /sys/class/power_supply/usb/voltage_now); vbat=$(get soc_diag vbat_uv); temp=$(get soc_diag temp_0p1c)
echo "before: vbus_uv=$vbus vbat_uv=$vbat temp_0p1c=$temp"
[ "$vbus" -ge 4800000 ] && [ "$vbus" -le 5400000 ] && [ "$vbat" -ge 3800000 ] && [ "$vbat" -le 4200000 ] &&
	[ "$temp" -ge 150 ] && [ "$temp" -le 350 ] && [ "$(get charger_hw hw_shutdown_fault)" = 0 ] || { echo "REFUSED: precondition"; exit 1; }
echo 40 > $D/charge_supervised_auth_sec
# Start right after a 1 s unloaded pulse, with the current back up: the next pulse is then 9 s away.
n=0; pulsed=0; started=0
while [ $n -lt 120 ]; do
	n=$((n + 1)); p=$(get vendor_linear_shadow unloaded_pulse_active); i=$(get vendor_linear_shadow ichg_ua)
	[ "$p" = 1 ] && pulsed=1
	if [ $pulsed = 1 ] && [ "$p" = 0 ] && [ "$i" -ge 300000 ]; then
		echo "charging: ichg_ua=$i cic2_ua=$(get soc_diag cic2_ua) state=$(get vendor_linear_shadow state)"
		if echo 1 > $D/chrwdt_cutoff_test; then started=1; break; fi
	fi
	sleep 0.2
done
[ $started = 1 ] || { echo "NOT STARTED"; exit 1; }
n=0; while [ "$(get chrwdt_cutoff_test active)" = 1 ] && [ $n -lt 60 ]; do n=$((n + 1)); sleep 0.2; done
cat $D/chrwdt_cutoff_test
off; sleep 2
echo "after: charger_enabled=$(get charger_hw charger_enabled) fault=$(get charger_hw hw_shutdown_fault) auth=$(cat $D/charge_supervised_auth_sec) cic2_ua=$(get soc_diag cic2_ua) boot=$(uname -v | cut -d' ' -f1)"
dmesg | grep wdt_cut | tail -2
PHONE

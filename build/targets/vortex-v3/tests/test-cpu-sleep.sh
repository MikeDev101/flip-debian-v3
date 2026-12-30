#!/usr/bin/env bash
# Host test of vortex-cpu-sleep in a made-up /sys: on only with the watchdog running and after an orderly restart.
set -euo pipefail
script=$(dirname "$(realpath "$0")")/../rootfs/overlay/usr/local/sbin/vortex-cpu-sleep
r=$(mktemp -d); trap 'rm -rf "$r"' EXIT
mkdir -p "$r/sys/kernel/vortex_reset" "$r/sys/class/watchdog/watchdog0" "$r"/sys/devices/system/cpu/cpu{0..3}/cpuidle/state{0..2}
fail=0
check() {	# REASON WATCHDOG EXPECTED_STATUS EXPECTED_DISABLE
	for c in 0 1 2 3; do
		n=0; for name in WFI cpu-off cluster-off; do
			s=$r/sys/devices/system/cpu/cpu$c/cpuidle/state$n; echo $name > "$s/name"; echo $((n > 0)) > "$s/disable"; n=$((n + 1)); done
	done
	echo "$1" > "$r/sys/kernel/vortex_reset/reason"; echo "$2" > "$r/sys/class/watchdog/watchdog0/state"
	st=0; VORTEX_ROOT=$r "$script" on >/dev/null 2>&1 || st=$?
	got=$(cat "$r"/sys/devices/system/cpu/cpu*/cpuidle/state[12]/disable | sort -u)
	wfi=$(cat "$r"/sys/devices/system/cpu/cpu*/cpuidle/state0/disable | sort -u)
	if [ "$st $got $wfi" = "$3 $4 0" ]; then echo "ok   $1, watchdog $2"; else echo "FAIL $1, watchdog $2: $st $got $wfi"; fail=1; fi
}
for reason in normal power_loss_or_first_boot long_press forced_restart; do check $reason active 0 0; done
for reason in watchdog panic unknown_forced not_read ""; do check "$reason" active 0 1; done
check normal inactive 1 1
check normal active 0 0
VORTEX_ROOT=$r "$script" off
[ "$(cat "$r"/sys/devices/system/cpu/cpu*/cpuidle/state[12]/disable | sort -u)" = 1 ] && echo "ok   off" || { echo "FAIL off"; fail=1; }
exit $fail

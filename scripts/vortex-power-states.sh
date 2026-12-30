#!/usr/bin/env bash
# The Vortex's processor sleep states and frequency, by hand (kernel #182 and later). Nothing here outlasts a restart:
# at boot vortex-cpu-watchdog.service turns the sleep states on, and off when it stops.
#
#   vortex-power-states.sh status               states, time spent in each, frequency, supplies
#   vortex-power-states.sh idle STATE on|off    STATE: cpu-off or cluster-off, on all processors
#   vortex-power-states.sh freq on|off          load the frequency driver with schedutil, or unload it (962 MHz stays)
#                                               "on" starts the watchdog that resets the phone within 40 s if a
#                                               processor stops (vortex-cpu-watchdog.service)
#   vortex-power-states.sh sample SECONDS       average battery current, timer interrupts and state use over that time;
#                                               the current is the phone's use only while it is not charging
set -euo pipefail
SERIAL=${ANDROID_SERIAL:-VORTEXV3-DIAG}
adb_sh() { adb -s "$SERIAL" shell "$*" | tr -d '\r'; }
usage() { sed -n '2,12s/^# \{0,1\}//p' "$0" >&2; exit 2; }
CPU=/sys/devices/system/cpu
arm_watchdog() {
	adb_sh 'systemctl start vortex-cpu-watchdog && sleep 1 && systemctl is-active vortex-cpu-watchdog' | grep -qx active ||
		{ echo "the watchdog is not running: nothing turned on" >&2; exit 1; }
}

adb_sh "test -d $CPU/cpu0/cpuidle || echo missing" | grep -q missing &&
	{ echo "this kernel has no processor sleep states (needs #182)" >&2; exit 1; }

case ${1:-} in
status)
	adb_sh "for s in $CPU/cpu[0-3]/cpuidle/state*; do
		echo \"\$(echo \$s | cut -d/ -f6) \$(cat \$s/name) off=\$(cat \$s/disable) times=\$(cat \$s/usage) failed=\$(cat \$s/rejected) us=\$(cat \$s/time)\"; done
	P=$CPU/cpufreq/policy0; if [ -d \$P ]; then echo \"\$(cat \$P/scaling_governor) \$(cat \$P/cpuinfo_cur_freq) kHz\"; cat \$P/stats/time_in_state; fi
	grep -iE 'vproc|vsram_proc' /sys/kernel/debug/regulator/regulator_summary; dmesg | grep -iE 'mt6739-cpufreq|cpuidle|mtk-clkevt' | tail -5"
	;;
idle)
	case ${2:-} in cpu-off | cluster-off) ;; *) usage ;; esac
	case ${3:-} in on) v=0; arm_watchdog ;; off) v=1 ;; *) usage ;; esac
	adb_sh "for s in $CPU/cpu[0-3]/cpuidle/state*; do [ \"\$(cat \$s/name)\" != $2 ] || echo $v > \$s/disable; done; echo done" | grep -qx done
	exec "$0" status
	;;
freq)
	case ${2:-} in
	on) arm_watchdog
		adb_sh "modprobe mt6739-cpufreq && echo schedutil > $CPU/cpufreq/policy0/scaling_governor && echo done" | grep -qx done ;;
	off) adb_sh "rmmod mt6739-cpufreq && echo done" | grep -qx done ;;
	*) usage ;;
	esac
	exec "$0" status
	;;
sample)
	[[ ${2:-} =~ ^[1-9][0-9]*$ ]] || usage
	adb_sh "snap() { awk '/arch_timer/{s=0;for(i=2;i<=5;i++)s+=\$i;print \"timer\",s}' /proc/interrupts
			for s in $CPU/cpu[0-3]/cpuidle/state*; do echo \"\$(echo \$s | cut -d/ -f6)-\$(cat \$s/name) \$(cat \$s/time)\"; done; }
		B=/sys/class/power_supply/battery; car() { sed -n 's/^car_uah=//p' /sys/bus/platform/devices/mt6357-battery/soc_diag; }
		snap > /run/pm-a; a=\$(car); sleep $2; b=\$(car); snap > /run/pm-b
		echo \"battery \$(cat \$B/status), \$(((b - a) * 36 / 10 / $2)) mA over $2 s by the charge counter, \$(cat \$B/voltage_now) uV\"
		awk -v t=$2 'NR==FNR{a[\$1]=\$2;next} \$1==\"timer\"{printf \"timer interrupts %.0f/s\n\",(\$2-a[\$1])/t;next} {printf \"%s %.1f%%\n\",\$1,(\$2-a[\$1])/t/10000}' /run/pm-a /run/pm-b
		rm -f /run/pm-a /run/pm-b"
	;;
*) usage ;;
esac

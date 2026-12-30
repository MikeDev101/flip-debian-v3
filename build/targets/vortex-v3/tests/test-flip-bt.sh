#!/usr/bin/env bash
# Host test of the Vortex V3's flip-bt (up, down, resume) with made-up commands in a temporary folder. Touches no radio
# and no systemd. Not covered: the real controller and headset, flip-bt-peers (tools/platform/bt-chip/test_bt_peers.py).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
overlay=$here/../rootfs/overlay/usr/local/sbin/flip-bt
preference=$(realpath "$here/../../../rootfs-overlay/usr/local/lib/flip/radio-preference")
work=$(mktemp -d); trap 'rm -rf "${work:?}"' EXIT
mkdir -p "$work"/{bin,etc}
sed -e "s#^PREFERENCE=.*#PREFERENCE=$preference#" -e "s#/sys/class/bluetooth/hci0#$work#" -e "s#/run/lock#$work#g" \
	-e "s#/dev/kmsg#/dev/null#" "$overlay" >"$work/flip-bt"
chmod +x "$work/flip-bt"
stub() { printf '#!/bin/sh\n%s\n' "$2" >"$work/bin/$1"; chmod +x "$work/bin/$1"; }
stub rfkill "echo \"rfkill \$1\" >>$work/calls"
stub bluetoothctl "case \"\$*\" in show) echo \"	Powered: \$(cat $work/power)\";; 'power on') echo yes >$work/power;; 'power off') echo no >$work/power;; esac"
stub systemctl "echo \"systemctl \$1\" >>$work/calls; exit \${START_RC:-0}"
stub pidof 'exit ${PID_RC:-0}'
stub flip-bt-peers "sleep 1; echo \"peers \$1\" >>$work/calls"
fails=0
run() {	# run NAME VERB POWER-BEFORE EXPECTED-RC EXPECTED-CALLS [VAR=VALUE...]
	name=$1 verb=$2 want_rc=$4 want=$5; echo "$3" >"$work/power"; : >"$work/calls"; shift 5
	rc=0; start=$(date +%s%N)
	env "$@" FLIP_ETC="$work/etc" PATH="$work/bin:/usr/bin:/bin" "$work/flip-bt" "$verb" >/dev/null </dev/null || rc=$?
	held=$(( ($(date +%s%N) - start) / 1000000 )); sleep 1.2
	got=$(paste -sd, "$work/calls")
	if [ "$rc" = "$want_rc" ] && [ "$got" = "$want" ]; then echo "ok    $name (${held} ms)"
	else echo "FAIL  $name: rc $rc, calls '$got'; expected $want_rc, '$want'"; fails=$((fails + 1)); fi
}
run "on already: nothing is reconnected, systemd is not asked" up yes 0 "rfkill unblock"
held_on=$held
run "turned on: the last headset is reconnected" up no 0 "rfkill unblock,peers reconnect"
[ "$held" -lt $((held_on + 1900)) ] || { echo "FAIL  the reconnection held flip-bt up"; fails=$((fails + 1)); }
run "bluetoothd not running: started" up yes 0 "rfkill unblock,systemctl start" PID_RC=1
run "it does not start: failed, nothing reconnected" up no 1 "rfkill unblock,systemctl start" PID_RC=1 START_RC=1
run "airplane mode on" pause yes 0 "rfkill block"
run "airplane mode off: back on, with the headset" resume no 0 "rfkill unblock,peers reconnect"
run "off" down yes 0 "rfkill block"
run "airplane mode off after off: stays off" resume no 0 ""
[ "$fails" = 0 ] && echo "ALL PASS" || { echo "$fails FAILED"; exit 1; }

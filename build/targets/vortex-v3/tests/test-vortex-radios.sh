#!/usr/bin/env bash
# Host test of vortex-radios' failure paths with made-up commands and devices in a temporary folder: what is switched
# off, and in which order. Not covered: the drivers themselves and systemd (needs the phone).
#   test-vortex-radios.sh [vortex-radios]
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
script=${1:-$here/../rootfs/overlay/usr/local/sbin/vortex-radios}
work=$(mktemp -d); trap 'rm -rf "${work:?}"' EXIT
mkdir -p "$work/bin"
sed -e "s#/dev/#$work/dev/#g" -e "s#/proc/#$work/proc/#g" -e "s#/sys/#$work/sys/#g" -e 's/\[ ! -c /[ ! -e /g' \
	-e 's/\[ -c /[ -e /g' "$script" >"$work/vortex-radios"
stub() { printf '#!/bin/sh\n%s\n' "$2" >"$work/bin/$1"; chmod +x "$work/bin/$1"; }
stub sleep :
stub modprobe "echo \"modprobe \$1\" >>$work/calls; [ \"\$1\" != \"\${FAIL:-}\" ]"
stub rmmod "echo \"rmmod \$1\" >>$work/calls"
stub mknod :
# timeout 25 sh -c 'echo 0 >/dev/wmtWifi' is recorded as "wifi 0"; anything else runs
stub timeout "shift; case \"\$*\" in 'sh -c echo '*) set -- \$3; echo \"wifi \$2\" >>$work/calls; [ \"wifi\$2\" != \"\${FAIL:-}\" ];; *) \"\$@\";; esac"
fails=0
run() {	# run NAME VERB EXPECTED-RC EXPECTED-CALLS [VAR=VALUE...]; NET=1: wlan0 exists
	name=$1 verb=$2 want_rc=$3 want=$4; shift 4
	rm -rf "$work"/{dev,proc,sys}; mkdir -p "$work"/{dev,proc/driver,sys/module,sys/class/net}
	touch "$work/dev/wmtWifi"
	for module in wlan_gen2 mtk_wmt_wifi_soc mtk_stp_wmt_soc mtk_btif_drv; do mkdir "$work/sys/module/$module"; done
	case " $* " in *" NET=1 "*) mkdir "$work/sys/class/net/wlan0";; esac
	: >"$work/calls"; rc=0
	env "$@" PATH="$work/bin:/usr/bin:/bin" sh "$work/vortex-radios" "$verb" >/dev/null 2>&1 || rc=$?
	got=$(paste -sd, "$work/calls")
	if [ "$rc" = "$want_rc" ] && [ "$got" = "$want" ]; then echo "ok    $name"
	else echo "FAIL  $name: rc $rc, calls '$got'; expected $want_rc, '$want'"; fails=$((fails + 1)); fi
}
up="modprobe mtk_wmt_wifi_soc,modprobe wlan_gen2,wifi 1"
run "start" start 0 "$up,modprobe vortex_btstp" X=
run "Bluetooth does not load: Wi-Fi stays, the start succeeds" start 0 "$up,modprobe vortex_btstp" FAIL=vortex_btstp
run "Wi-Fi does not start: switched off again, the start fails" start 1 "$up,wifi 0" FAIL=wifi1
run "unload" unload 0 "rmmod wlan_gen2,rmmod mtk_wmt_wifi_soc,rmmod mtk_stp_wmt_soc,rmmod mtk_btif_drv" X=
run "unload with Wi-Fi still on: refused, no rmmod" unload 1 "" NET=1
[ "$fails" = 0 ] && echo "ALL PASS" || { echo "$fails FAILED"; exit 1; }

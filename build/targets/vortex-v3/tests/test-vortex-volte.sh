#!/usr/bin/env bash
# Host test of vortex-volte (the VoLTE switch while the modem runs) with made-up flip-modemd and systemctl: what it tells
# the modem and the services for each position of the switch, without a modem, and when the modem refuses.
# Not covered: the modem's answer to them and the registration that follows (on the phone).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
script=$here/../rootfs/overlay/usr/local/sbin/vortex-volte
work=$(mktemp -d); trap 'rm -rf "${work:?}"' EXIT
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok    $1"; else echo "FAIL  $1: got '$2', expected '$3'"; fails=$((fails + 1)); fi; }

setup() {	# setup SWITCH [refuse]: the file as the interface wrote it; refuse: the modem answers ERROR
	rm -rf "$work/r" "$work/bin"; mkdir -p "$work/r/etc/flip" "$work/r/run/flip-device" "$work/r/proc" "$work/bin"; : >"$work/log"
	mkdir -p "$work/r/usr/local/lib/flip"; cp "$here/../rootfs/overlay/usr/local/lib/flip/vortex-publish" "$work/r/usr/local/lib/flip/"
	echo "1000.25 900.00" >"$work/r/proc/uptime"
	[ "$1" = none ] || printf '%s\n' "$1" >"$work/r/etc/flip/volte"
	python3 -c "import socket,sys; socket.socket(socket.AF_UNIX).bind(sys.argv[1])" "$work/r/run/flip-modem.sock"
	printf '#!/bin/sh\necho "systemctl $*" >>"%s"\n' "$work/log" >"$work/bin/systemctl"
	# radio_fail: the radio will not go off
	printf '#!/bin/sh\necho "radio $2" >>"%s"\n[ "$2" = on ] || [ ! -e "%s/radio_fail" ]\n' "$work/log" "$work" >"$work/bin/vortex-modem"
	rm -f "$work/radio_fail"
	printf '#!/bin/sh\necho "at $2" >>"%s"\n[ "%s" != refuse ] || { echo ERROR; exit 1; }\necho OK\n' "$work/log" "${2:-}" >"$work/bin/flip-modemd"
	chmod +x "$work/bin"/*
}
run() { rc=0; VORTEX_ROOT=$work/r VORTEX_TEST_PATH=$work/bin "$script" "$@" >"$work/out" 2>&1 || rc=$?; }
log() { tr '\n' '|' <"$work/log"; }
problem() { cat "$work/r/run/flip-device/volte-problem" 2>/dev/null || echo none; }   # Settings' "Problem"

setup 1; run apply
check "on: the programs, then the radio off and on" "$rc $(log)" '0 systemctl start vortex-ims.service|radio off|radio on|'
check "on: no problem" "$(problem)" 0
check "on: activating for 120 s from now" "$(cat "$work/r/run/flip-device/volte-activating")" 1120
check "on: an earlier move between LTE and Wi-Fi is not waited for" "$(cat "$work/r/run/flip-device/calling-switching")" 0
setup 1; printf '1\n' >"$work/r/etc/flip/flight_mode"; run apply
check "on in airplane mode: only the programs" "$rc $(log)" '0 systemctl start vortex-ims.service|'
setup 1; : >"$work/radio_fail"; run apply
check "on, the radio will not go off: put back on, and it fails" "$rc $(log)" '1 systemctl start vortex-ims.service|radio off|radio on|'
check "a failure is a problem" "$(problem)" 1
rm "$work/radio_fail"; run apply; check "applied again after it: no problem" "$(problem)" 0
setup 0; run apply
check "off: IMS off; the programs keep running" "$rc $(log)" '0 at AT+EIMSPDN="onoff",0|at AT+EIMSCFG=0,0,0,0,0,0|'
setup none; run apply
check "no file is on (the default)" "$rc $(log)" '0 systemctl start vortex-ims.service|radio off|radio on|'
setup junk; run apply
check "anything but 0 is on" "$rc $(head -1 "$work/log")" '0 systemctl start vortex-ims.service'
setup " 1 "; run apply
check "spaces around the 1" "$rc $(head -1 "$work/log")" '0 systemctl start vortex-ims.service'
setup 0 refuse; run apply
check "off refused: fails" "$rc $(log)" '1 at AT+EIMSPDN="onoff",0|'
check "off refused is a problem" "$(problem)" 1
check "off: not activating" "$(cat "$work/r/run/flip-device/volte-activating" 2>/dev/null || echo none)" none
setup 1; printf '#!/bin/sh\necho "systemctl $*" >>"%s"\necho 0 >"%s"\n' "$work/log" "$work/r/etc/flip/volte" >"$work/bin/systemctl"
run apply
check "moved while applying: applied again as it is now" "$rc $(log)" '0 systemctl start vortex-ims.service|radio off|radio on|at AT+EIMSPDN="onoff",0|at AT+EIMSCFG=0,0,0,0,0,0|'
setup 1; rm "$work/r/run/flip-modem.sock"; run apply
check "no modem: nothing, read at its start" "$rc $(log)" '0 '
check "no modem: no problem told" "$(problem)" none
setup 1; run
check "a word is needed" "$rc $(log)" '2 '
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }

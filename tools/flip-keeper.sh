#!/bin/bash
# Host-side keeper (systemd user unit flip-keeper): whenever Debian on the phone
# is reachable over USB, commit the boot (resets the ramdisk attempt counter)
# and feed the dead-man heartbeat. If the phone is unreachable the phone's own
# watchdogs reboot it and walk it towards golden/rescue - by design.
# Log: build/logs/flip-keeper.log (state changes only).
T=$(dirname "$(realpath "$0")")
LOG=$T/../build/logs/flip-keeper.log
mkdir -p "$(dirname "$LOG")"
F="$T/flip"
last=""
hb=0
while true; do
	s=$("$F" state 2>/dev/null)
	if [ "$s" = debian ]; then
		if ! "$F" ssh 'test -e /run/flip-committed' 2>/dev/null; then
			echo "$(date '+%F %T') commit: $("$F" commit 2>&1 | tail -1)" >> "$LOG"
			hb=$(date +%s)
		elif [ $(( $(date +%s) - hb )) -ge 300 ]; then
			"$F" heartbeat 2>/dev/null && hb=$(date +%s)
		fi
	fi
	[ "$s" != "$last" ] && echo "$(date '+%F %T') state: $s" >> "$LOG"
	last=$s
	sleep 30
done

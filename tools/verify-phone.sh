#!/bin/bash
# Run every remote check against Debian on the phone and write a report to
# docs/reports/<timestamp>.md (+ screenshots). It commits and pushes nothing: the report holds the network's answers
# (operator, cell), which stay on this computer. Safe to re-run. Each step has its own timeout; failures are
# recorded, not fatal. The speaker-to-microphone self-test plays sound: it runs only with FLIP_VERIFY_AUDIBLE=1.
T=$(dirname "$(realpath "$0")")
R=$(realpath "$T/..")
F="$T/flip"
ts=$(date +%Y%m%d-%H%M%S)
out=$R/docs/reports/$ts.md
mkdir -p "$R/docs/reports"

sec() { printf '\n## %s\n\n```\n' "$1" >> "$out"; }
end() { printf '```\n' >> "$out"; }
run() {  # run TITLE TIMEOUT REMOTE-COMMAND
	sec "$1"
	timeout "$2" "$F" ssh "$3" >> "$out" 2>&1
	echo "[exit $?]" >> "$out"
	end
}

echo "# Phone verification $ts" > "$out"
echo "state: $("$F" state)" >> "$out"
[ "$("$F" state)" = debian ] || { echo "Debian not reachable" >> "$out"; exit 1; }

run "system" 30 'uname -a; cat /run/flip-root /run/flip-attempt; uptime; free -m; df -h / /state; cat /proc/cmdline'
run "boot log (flipinit / errors)" 30 'dmesg | grep -iE "flipinit|flip-|error|fail|oops|panic" | tail -60'
run "init services" 30 'ls /etc/rc2.d; ps -eo pid,comm,args | grep -vE "\[|ps -eo" | head -60'
run "input devices" 20 'cat /proc/bus/input/devices | grep -E "^N:|^H:"'
run "framebuffers" 20 'for f in /dev/fb0 /dev/fb1; do fbkeys info $f; done; cat /sys/class/leds/lcd-backlight/brightness'
run "battery / charging" 20 'grep . /sys/class/power_supply/battery/{capacity,status,voltage_now,temp} 2>/dev/null; grep . /sys/class/power_supply/*/online 2>/dev/null'
run "usb gadget" 20 'cat /sys/class/udc/*/state; ip -br addr'
run "state partition logs" 30 'ls -lt /state/logs | head -20; tail -40 /state/logs/last-initramfs.log'

FLIP_SHOT_COMMIT=0 "$F" shot "verify-$ts" > /tmp/flip-verify-shots.txt 2>&1
sec "screenshots"; cat /tmp/flip-verify-shots.txt >> "$out"; end

run "wifi up" 150 'flip-wifi up; flip-wifi status; tail -40 /var/log/android-shim.log'
run "wifi scan count" 60 'iw dev wlan0 scan 2>&1 | grep -c "^BSS "'
run "bluetooth up" 120 'flip-bt up; flip-bt status; tail -20 /var/log/stpbt-vhci.log'
run "modem up" 150 'flip-modem up; flip-modem status; tail -40 /var/log/android-shim.log'
run "modem AT" 60 'for c in AT ATI AT+CPIN? AT+CSQ AT+COPS? AT+CEREG?; do echo "> $c"; flip-modem at "$c"; done'
run "audio controls" 30 'aplay -l; amixer -c 0 controls | head -80'
if [ "${FLIP_VERIFY_AUDIBLE:-}" = 1 ]; then
	sec "audio selftest (speaker -> mic)"; timeout 60 "$F" audio-selftest >> "$out" 2>&1; echo "[exit $?]" >> "$out"; end
fi
run "dmesg tail" 30 'dmesg | tail -80'

echo "$out"

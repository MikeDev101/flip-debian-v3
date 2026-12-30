#!/usr/bin/env bash
# On the phone: does systemd keep answering when USB was never connected since the gadget's start? (Field test of
# 2026-12-24: it froze, and with it restart, power-off and every service start. STATUS.md.) The gadget is started again
# with its pull-up held off, then the login prompt of ttyS0, whose end needs the console lock, is closed ten times. USB
# is away for about a minute; a frozen phone comes back when it returns. Nothing restarts.
set -euo pipefail
A=(adb -s "${ANDROID_SERIAL:-VORTEXV3-DIAG}")
"${A[@]}" shell 'cat > /run/usb-never.sh; rm -f /run/usb-never.log; nohup setsid sh /run/usb-never.sh >/run/usb-never.log 2>&1 &' <<'P'
off() { echo disconnect > "$(ls -d /sys/class/udc/* | head -1)/soft_connect"; }
off; sleep 2; systemctl kill -s HUP --kill-whom=main vortex-adbd
for i in $(seq 400); do off; sleep 0.005; done 2>/dev/null
echo "gadget: $(cat /sys/class/udc/*/state)"; sleep 8; n=0; result=PASS
while [ $n -lt 10 ]; do
	pid=$(systemctl show -P MainPID serial-getty@ttyS0); kill "$pid"; n=$((n + 1)); sleep 3.5
	timeout 5 systemctl show -P Version >/dev/null 2>&1 || { result="FAIL: systemd frozen after $n"; cat /proc/1/stack; break; }
done
echo connect > "$(ls -d /sys/class/udc/* | head -1)/soft_connect"; sleep 3; echo "$result ($n closes)"
P
for _ in $(seq 40); do
	sleep 5
	out=$(timeout 5 "${A[@]}" shell cat /run/usb-never.log 2>/dev/null) || continue
	grep -qE '^(PASS|FAIL)' <<<"$out" && { echo "$out"; grep -q '^PASS' <<<"$out"; exit; }
done
echo "FAIL: the phone did not come back"; exit 1

#!/bin/bash
# The overnight standby measurement in two commands (budget <= 1 %/h and
# < 5 wakeups/s with the screen off). tools/acceptance/power-budget/sampler.py does the measuring; this only prepares
# the phone for a night off the cable and puts it back afterwards.
#   tools/overnight.sh prepare [SECONDS]   on the cable: checks, installs the sampler, the development watchdog gets
#                                          a 10 h heartbeat timeout for the night (it would reboot an unplugged
#                                          phone after 45 min), suspend on (/etc/flip/autosuspend), then the
#                                          measurement starts 120 s later for SECONDS (default 28800 = 8 h).
#                                          Within those 120 s: close the lid and unplug the cable. Leave it alone.
#   tools/overnight.sh finish              back on the cable (after SECONDS + 2 min): the result, saved under
#                                          docs/validation/, and the watchdog and suspend switch as they were.
set -euo pipefail
tools=$(dirname "$(realpath "$0")")
. "$tools/flip-lib.sh"
root=$(dirname "$tools")
remote=/state/power-budget
case "${1:-}" in
prepare)
    seconds=${2:-28800}
    case "$seconds" in ''|*[!0-9]*) echo "SECONDS must be a number" >&2; exit 2 ;; esac
    status=$(flip_ssh 'cat /run/flip-modem.sock.status 2>/dev/null; cat /sys/class/power_supply/battery/capacity')
    read -r _ sim reg _ <<<"$(echo "$status" | head -1)" || true
    battery=$(echo "$status" | tail -1)
    [ "${sim:-}" = 1 ] && { [ "${reg:-}" = 1 ] || [ "${reg:-}" = 5 ]; } || { echo "the phone is not registered: no measurement" >&2; exit 1; }
    [ "${battery:-0}" -ge 30 ] || { echo "battery ${battery}%: charge to at least 30% first" >&2; exit 1; }
    flip_ssh "mkdir -p $remote /state/logs" </dev/null
    tar -C "$root/tools/acceptance/power-budget" -cf - sampler.py sampler.sh | flip_ssh "tar -xmf - -C $remote"
    flip_ssh "set -e
        [ -e /state/devmode.conf.overnight ] || cp -p /state/devmode.conf /state/devmode.conf.overnight 2>/dev/null || : > /state/devmode.conf.overnight
        grep -v '^HEARTBEAT_TIMEOUT=' /state/devmode.conf.overnight > /state/devmode.conf || true
        echo HEARTBEAT_TIMEOUT=36000 >> /state/devmode.conf
        kill \$(cat /run/flip-deadman.pid) 2>/dev/null || true; sleep 1
        start-stop-daemon --start --background --make-pidfile --pidfile /run/flip-deadman.pid --exec /usr/local/sbin/flip-deadman
        [ -e /etc/flip/autosuspend ] && touch /state/power-budget/autosuspend-was-set || touch /etc/flip/autosuspend
        echo flip-development > /sys/power/wake_unlock 2>/dev/null || true
        rm -f /state/logs/power-overnight.log
        nohup sh -c 'sleep 120 && exec $remote/sampler.sh $seconds' </dev/null >/state/logs/power-overnight.log 2>&1 &"
    echo "Started: the measurement begins in 120 s and lasts $((seconds / 3600)) h $((seconds % 3600 / 60)) min."
    echo "Now: close the lid and unplug the cable. Plug back in after that, then run: tools/overnight.sh finish"
    ;;
finish)
    log=$(flip_ssh 'cat /state/logs/power-overnight.log 2>/dev/null; true')
    [ -n "$log" ] || { echo "no measurement log on the phone" >&2; exit 1; }
    out="$root/docs/validation/$(date +%Y%m%d)-overnight-standby.log"
    mkdir -p "$root/docs/validation"
    printf '%s\n' "$log" > "$out"
    flip_ssh "if [ -e /state/devmode.conf.overnight ]; then
            if [ -s /state/devmode.conf.overnight ]; then mv -f /state/devmode.conf.overnight /state/devmode.conf
            else rm -f /state/devmode.conf /state/devmode.conf.overnight; fi
        fi
        kill \$(cat /run/flip-deadman.pid) 2>/dev/null || true; sleep 1
        [ ! -e /state/devmode ] || start-stop-daemon --start --background --make-pidfile --pidfile /run/flip-deadman.pid --exec /usr/local/sbin/flip-deadman
        [ -e $remote/autosuspend-was-set ] || rm -f /etc/flip/autosuspend
        rm -rf $remote"
    grep -E '^(PASS|FAIL|TODO)' "$out" || true
    echo "saved: ${out#$root/}; watchdog and suspend switch as they were"
    ;;
*) sed -n '2,11p' "$0" >&2; exit 2 ;;
esac

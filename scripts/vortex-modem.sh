#!/usr/bin/env bash
# One host-side command for the native/built-in or rapid-test LKM modem.
# Vendor binaries/calibration are staged into RAM by the existing guarded helper.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SERIAL=${ANDROID_SERIAL:-VORTEXV3-DIAG}
NODE=/sys/bus/platform/devices/10014000.modem
# umask 022: the phone's adbd runs its shell with umask 0000 (whatever it made was world-writable)
adb_sh() { adb -s "$SERIAL" shell "umask 022; $*"; }
case ${1:-} in
start)
 capacity=$(adb_sh 'cat /sys/class/power_supply/battery/capacity' | tr -dc '0-9')
 [ -n "$capacity" ] && [ "$capacity" -gt 25 ] || { echo 'Battery cutoff; recharge first' >&2; exit 1; }
 [ "$capacity" -gt 30 ] || echo "WARNING: battery ${capacity}%" >&2
 if adb_sh 'systemctl is-active --quiet ModemManager'; then
  echo 'Stop ModemManager first: its current initialization can crash this firmware.' >&2
  exit 1
 fi
 if ! adb_sh "test -w $NODE/control"; then
  # A driver that is there without a device refused what the bootloader left: a second copy would not do better.
  if adb_sh 'test -d /sys/module/vortex_ccci'; then
   echo 'The driver found no modem: the bootloader left none (a boot from charging does that). Start the phone normally.' >&2
   exit 1
  fi
  "$ROOT/scripts/vortex-ccci-module.sh" load
 fi
 state=$(adb_sh "cat $NODE/state" | tr -d '\r')
 case $state in
 md1:0)
  "$ROOT/scripts/vortex-ccci-stock/services.sh" up
  "$ROOT/scripts/vortex-ccci-stock/services.sh" start
  ;;
 md1:4) ;;
 *) echo "Modem state $state; reboot before attempting a new start" >&2; exit 1 ;;
 esac
 adb_sh "test \"\$(cat $NODE/state)\" = md1:4" || { echo 'Modem did not become READY' >&2; exit 1; }
 "$ROOT/scripts/vortex-ccci-module.sh" radio-check
 # registered, so the SIM is ready: ModemManager may have the port (78-vortex-modemmanager.rules)
 adb_sh 'mkdir -p /run/vortex-modem && touch /run/vortex-modem/ready && udevadm trigger --action=change --subsystem-match=wwan'
 ;;
status)
 adb_sh "uname -r; echo state=\$(cat $NODE/state 2>/dev/null || echo unbound); systemctl is-active ModemManager || true"
 ;;
stop)
 adb_sh 'systemctl stop ModemManager; rm -f /run/vortex-modem/ready'
 if adb_sh 'test -e /run/vortex-modem/owned'; then
  adb_sh 'systemctl stop vortex-modem.service'
  exit
 fi
 "$ROOT/scripts/vortex-ccci-stock/services.sh" down
 "$ROOT/scripts/vortex-ccci-module.sh" stop
 echo 'Reboot before the next modem start; firmware re-staging is not implemented.'
 ;;
*) echo 'Usage: scripts/vortex-modem.sh start|status|stop' >&2; exit 2 ;;
esac

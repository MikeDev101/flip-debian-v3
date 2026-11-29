#!/bin/bash
# SIM PIN / PUK screens (build/gui/sim_lock.c) under ARM/QEMU: real GUI objects, a simulated SIM behind a stand-in
# transport at the AT+FLIP level, and a status file published under a process named flip-rild (a sleeping stand-in).
set -euo pipefail
R=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d); rild= rild2=
trap 'for p in $rild $rild2; do kill "$p" 2>/dev/null || true; done; rm -rf "$work"' EXIT
"$R/tools/build-ui-fixture.sh" "$R/tests/ui_sim_lock_device.c" "$work/sim-lock-device" apps service sim_lock
python3 -I "$R/tools/ui-preview-fixtures.py" "$work" >/dev/null
backend() { exec python3 -I -c 'import ctypes,time; ctypes.CDLL(None).prctl(15, b"flip-rild", 0, 0, 0); time.sleep(900)'; }
backend & rild=$!
backend & rild2=$!                                  # the restarted adapter: a second live backend PID
for _ in $(seq 200); do [ "$(cat /proc/$rild/comm /proc/$rild2/comm 2>/dev/null)" = $'flip-rild\nflip-rild' ] && break; sleep .01; done
[ "$(cat /proc/$rild/comm /proc/$rild2/comm)" = $'flip-rild\nflip-rild' ] || { echo "backend stand-ins did not start" >&2; exit 1; }
export FLIPUI_MOCK="$work/mock" FLIP_CONTACTS="$work/contacts" FLIP_FILE_ROOT="$work/files" FLIP_FILE_MOUNTS="$work/mounts"
export FLIPUI_EVENTS="$work/events" FLIPUI_MODEM_STATUS="$work/radio.status" SIM_LOCK_RILD_PID="$rild" SIM_LOCK_RILD_PID2="$rild2" FLIP_SETTINGS_DIR="$work/settings"
mkdir -p "$work/settings"
FLIPUI_FAKEFB="$work/fb0" FLIPUI_FAKEFB1="$work/fb1" qemu-arm "$work/sim-lock-device"

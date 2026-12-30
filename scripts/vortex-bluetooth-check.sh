#!/usr/bin/env bash
# Non-audible handset checks. No pairing, transfer or network configuration.
set -euo pipefail
adb -s "${ANDROID_SERIAL:-VORTEXV3-DIAG}" shell sh -s <<'PHONE'
set -eu
modprobe bnep
modprobe rfcomm
modprobe snd-soc-bt-sco
modprobe bridge
# An isolated, unnumbered bridge exercises NAP prerequisites without peers.
ip link add vortex-pan-test type bridge
trap 'ip link del vortex-pan-test 2>/dev/null || true' EXIT
ip link del vortex-pan-test
trap - EXIT
echo "PASS: temporary PAN bridge created and removed"
python3 - <<'PY'
import socket
for name, kind, proto in [('RFCOMM', socket.SOCK_STREAM, 3), ('BNEP', socket.SOCK_RAW, 4)]:
    with socket.socket(socket.AF_BLUETOOTH, kind, proto):
        print('PASS:', name, 'socket opens')
PY
systemctl start bluealsa
bluealsa-cli status
aplay -L | grep -A1 '^bluealsa$'
busctl introspect org.bluez /org/bluez/hci0 org.bluez.NetworkServer1
# OBEX is a session-bus service. Exercise it as the GUI user, without an
# auto-accept agent or unrelated address-book/message-access plugins.
sudo -u flip-ui dbus-run-session -- sh -eu -c '
 log=$(mktemp)
 /usr/libexec/bluetooth/obexd --nodetach --plugin=bluetooth,opp,ftp >"$log" 2>&1 &
 pid=$!
 trap '\''kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; rm -f "$log"'\'' EXIT
 sleep 2
 kill -0 "$pid"
 busctl --user introspect org.bluez.obex /org/bluez/obex org.bluez.obex.Client1
 busctl --user introspect org.bluez.obex /org/bluez/obex org.bluez.obex.AgentManager1
'
PHONE

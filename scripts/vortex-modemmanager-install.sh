#!/usr/bin/env bash
# Install ModemManager and its narrow native-port rule before the new kernel is flashed.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
ADB=(adb -s "${ANDROID_SERIAL:-VORTEXV3-DIAG}")
"${ADB[@]}" shell 'export DEBIAN_FRONTEND=noninteractive; apt-get install -y --no-install-recommends modemmanager'
"${ADB[@]}" push "$ROOT/build/targets/vortex-v3/rootfs/overlay/etc/udev/rules.d/78-vortex-modemmanager.rules" /run/78-vortex-modemmanager.rules >/dev/null
"${ADB[@]}" shell 'set -eu
install -m 0644 /run/78-vortex-modemmanager.rules /etc/udev/rules.d/78-vortex-modemmanager.rules
rm -f /run/78-vortex-modemmanager.rules
udevadm control --reload
udevadm trigger --action=add --subsystem-match=wwan
udevadm settle
systemctl disable --now ModemManager
# Start explicitly after the AT initialization incompatibility is resolved.
dpkg-query -W modemmanager
systemctl is-enabled ModemManager || test "$(systemctl is-enabled ModemManager)" = disabled'

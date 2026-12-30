#!/usr/bin/env bash
# Install Vortex Bluetooth file-transfer tools and the ALSA audio backend.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
ADB=(adb -s "${ANDROID_SERIAL:-VORTEXV3-DIAG}")
"${ADB[@]}" shell 'set -eu
export DEBIAN_FRONTEND=noninteractive
apt-get install -y --no-install-recommends bluez-obexd obexftp bluez-alsa-utils libasound2-plugin-bluez mpg123
systemctl disable --now ModemManager
systemctl enable --now bluealsa
# The optional sink-to-local-speaker player is not used for headphone output.
systemctl disable --now bluealsa-aplay
systemctl reset-failed bluealsa-aplay'
"${ADB[@]}" push "$ROOT/build/targets/vortex-v3/rootfs/overlay/etc/bluetooth/main.conf" /run/vortex-main.conf >/dev/null
"${ADB[@]}" shell 'set -eu
mkdir -p /var/backups/vortex-bluetooth
cp -an /etc/bluetooth/main.conf /var/backups/vortex-bluetooth/main.conf.before
install -m 0644 /run/vortex-main.conf /etc/bluetooth/main.conf
rm /run/vortex-main.conf
dpkg-query -W bluez-obexd obexftp bluez-alsa-utils libasound2-plugin-bluez mpg123'

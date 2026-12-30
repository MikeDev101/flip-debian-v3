#!/usr/bin/env bash
set -euo pipefail

ROOT="$(realpath "${1:?Usage: configure-rtc.sh ROOTFS}")"

test -d "$ROOT/etc/systemd/system"
test -e "$ROOT/.vortex-emmc-root"

systemctl --root="$ROOT" disable \
	fake-hwclock-load.service \
	fake-hwclock-save.service \
	fake-hwclock-save.timer

systemctl --root="$ROOT" mask \
	fake-hwclock.service \
	fake-hwclock-load.service \
	fake-hwclock-save.service \
	fake-hwclock-save.timer

echo "Configured Vortex hardware RTC userspace policy"

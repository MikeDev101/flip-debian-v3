#!/bin/sh
# Run inside native recovery after the owner-approved HS400 candidate boot.
# Argument: SHA-256 of the candidate boot image's first 8 MiB. No block writes.
set -eu
expected=${1:?Expected candidate prefix SHA256 required}
case "$expected" in *[!0-9a-f]*|'') echo 'Invalid SHA256' >&2; exit 2;; esac
[ "${#expected}" = 64 ] || exit 2
grep -qw 'vortex.recovery=1' /proc/cmdline || { echo 'Recovery required'; exit 1; }
if grep -q '/dev/mmcblk' /proc/mounts; then echo 'Refusing test: eMMC/card mounted'; exit 1; fi
capacity=$(cat /sys/class/power_supply/battery/capacity)
[ "$capacity" -gt 30 ] || { echo 'Battery too low for experiment'; exit 25; }
cat /sys/kernel/debug/mmc0/ios
grep -q 'mmc HS400' /sys/kernel/debug/mmc0/ios || { echo 'HS400 not negotiated'; exit 1; }
boot=
for part in /sys/class/block/mmcblk0p*/uevent; do
    if grep -qx 'PARTNAME=boot_a' "$part"; then boot=/dev/$(basename "$(dirname "$part")"); fi
done
[ -b "$boot" ] && [ "$(blockdev --getro "$boot")" = 1 ] || { echo 'Boot device must be read-only'; exit 1; }
work=$(mktemp -d /tmp/hs400-read.XXXXXX)
trap 'rm -rf "$work"' EXIT HUP INT TERM
cp /sys/kernel/debug/mmc0/err_stats "$work/before"
for trial in 1 2 3 4; do
    dd if="$boot" of="$work/prefix" bs=1048576 count=8 iflag=direct
    got=$(sha256sum "$work/prefix"); got=${got%% *}
    [ "$got" = "$expected" ] || { echo "Read integrity failure, trial $trial"; exit 1; }
done
for trial in 1 2 3; do dd if="$boot" of=/dev/null bs=1048576 count=16 iflag=direct; done
cat /sys/kernel/debug/mmc0/err_stats > "$work/after"
if ! cmp -s "$work/before" "$work/after"; then
    echo 'New MMC errors during read test'; cat "$work/before" "$work/after"; exit 1
fi
cat "$work/after"
echo "HS400_READ_ONLY_ACCEPTANCE=PASS battery=$capacity"

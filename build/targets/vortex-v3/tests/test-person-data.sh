#!/bin/sh
# Run as root on a Debian phone with the flip-ui account. No live settings touched.
set -eu
script=${1:-/usr/local/sbin/flip-person-data}
test "$(id -u)" = 0
work=$(mktemp -d /run/flip-person-test.XXXXXX)
trap 'rm -rf "$work"' EXIT HUP INT TERM
mkdir -p "$work/etc" "$work/var/lib"
FLIP_PERSON_ROOT=$work "$script"
test "$(stat -c %a "$work/etc/flip")" = 3775
test "$(stat -c %U:%G "$work/etc/flip")" = root:flip-ui
printf '1\n' > "$work/etc/flip/theme"
printf 'system\n' > "$work/etc/flip/system-policy"
FLIP_PERSON_ROOT=$work "$script"
test "$(stat -c %U "$work/etc/flip/theme")" = flip-ui
test "$(stat -c %U "$work/etc/flip/system-policy")" = root
rm "$work/etc/flip/theme" "$work/etc/flip/system-policy"
rmdir "$work/etc/flip"
ln -s "$work/var/lib" "$work/etc/flip"
if FLIP_PERSON_ROOT=$work "$script"; then echo 'FAIL: accepted symlink' >&2; exit 1; fi
test -L "$work/etc/flip"
printf 'PASS: fresh directory, ownership, root policy preservation, repeated startup, symlink refusal\n'

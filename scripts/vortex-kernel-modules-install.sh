#!/usr/bin/env bash
# Install a matching modules tree with a complete rollback copy before a boot-only flash.
# Usage: vortex-kernel-modules-install.sh ARTIFACTS_DIRECTORY
set -euo pipefail
ART=$(realpath "${1:?usage: $0 ARTIFACTS_DIRECTORY}")
SERIAL=${ANDROID_SERIAL:-VORTEXV3-DIAG}
release=$(cat "$ART/kernel-out/include/config/kernel.release")
[[ $release =~ ^[a-zA-Z0-9.+_-]+$ ]] || exit 1
source=$ART/modules/$release
[ -f "$source/modules.builtin" ] || { echo 'Build matching modules first' >&2; exit 1; }
# umask 022: the phone's adbd runs its shell with umask 0000 (whatever it made was world-writable)
adb_sh() { adb -s "$SERIAL" shell "umask 022; $*"; }
capacity=$(adb_sh 'cat /sys/class/power_supply/battery/capacity' | tr -dc '0-9')
[ -n "$capacity" ] && [ "$capacity" -gt 25 ] || { echo 'Battery cutoff; installation refused' >&2; exit 1; }
[ "$capacity" -gt 30 ] || echo "WARNING: battery ${capacity}%" >&2
backup=/var/backups/vortex-kernel-modules-$(date -u +%Y%m%dT%H%M%SZ)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
# root's, not the builder's: extracted as root, tar keeps the owner it was given (seen on the phone: uid 1000, 0664)
tar -C "$ART/modules" --owner=0 --group=0 --numeric-owner --mode=u+rwX,go+rX,go-w -czf "$tmp/modules.tgz" "$release"
sha=$(sha256sum "$tmp/modules.tgz" | cut -d' ' -f1)
adb_sh "mkdir -p -m 0700 '$backup'"
adb -s "$SERIAL" push "$tmp/modules.tgz" "$backup/modules.tgz" >/dev/null
adb_sh "chmod 0600 '$backup/modules.tgz' && echo '$sha  $backup/modules.tgz' | sha256sum -c -"
cat > "$tmp/rollback.sh" <<EOF
#!/bin/sh
set -eu
mv '/lib/modules/$release' '$backup/replaced'
cp -a '$backup/original' '/lib/modules/$release'
depmod '$release'
EOF
adb -s "$SERIAL" push "$tmp/rollback.sh" "$backup/rollback.sh" >/dev/null
adb_sh "chmod 700 '$backup/rollback.sh'"
# The new tree replaces the old one whole; loaded modules stay resident until the planned reboot.
adb_sh "mkdir '$backup/new' && tar -xzf '$backup/modules.tgz' -C '$backup/new' && \
 mv '/lib/modules/$release' '$backup/original' && \
 mv '$backup/new/$release' '/lib/modules/$release' && depmod '$release'" || {
 adb_sh "test ! -d '$backup/original' || { test -d '/lib/modules/$release' && mv '/lib/modules/$release' '$backup/failed'; cp -a '$backup/original' '/lib/modules/$release'; depmod '$release'; }"
 exit 1
}
adb_sh "chmod 700 '$backup/rollback.sh'; sync"
echo "PASS: modules installed; rollback: $backup/rollback.sh"
echo 'Flash the matching boot image next; do not load new modules into the old kernel.'

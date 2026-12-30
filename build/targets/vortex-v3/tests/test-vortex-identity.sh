#!/bin/bash
# Host test of vortex-identity: the stock build read from an ext4 system (at an offset, as inside super), a system
# without one, none at all, and a value that is no build name. Needs mke2fs and debugfs. Touches no phone.
set -euo pipefail
cd "$(dirname "$0")"
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
export PATH=$PATH:/usr/sbin:/sbin
failed=0
check() { if [ "$2" = "$3" ]; then echo "ok   $1"; else echo "FAIL $1: got '$2', expected '$3'"; failed=1; fi; }
system() {   # $1: build.prop's text; the image starts 1 MiB into the file
	rm -rf "$work/tree" "$work/system" "$work/super"; mkdir -p "$work/tree/system"; printf "$1" >"$work/tree/system/build.prop"
	truncate -s 4M "$work/system"; mke2fs -q -t ext4 -O ^has_journal -d "$work/tree" "$work/system"
	truncate -s 1M "$work/super"; cat "$work/system" >>"$work/super"
}
run() { VORTEX_PROPS=$work/props VORTEX_SYSTEM="$1" sh ../rootfs/overlay/usr/local/sbin/vortex-identity; cat "$work/props"; }
fixed=$'ro.product.model=V3\nro.product.device=V3\nro.product.publicname=Vortex V3'
system 'ro.build.id=X\nro.build.display.id=Vortex_V3_V01_01012020\nro.build.type=user\n'
check "the stock build" "$(run "$work/super?offset=1048576")" "$fixed"$'\nro.build.display.id=Vortex_V3_V01_01012020'
check "readable by every program" "$(stat -c %a "$work/props")" 644
check "again: the same, no line twice" "$(run "$work/super?offset=1048576" | wc -l)" 4
check "no stock system: no build is claimed" "$(run "$work/absent")" "$fixed"
system 'ro.build.id=X\n'; check "a system that names no build" "$(run "$work/super?offset=1048576")" "$fixed"
system 'ro.build.display.id=$(reboot)\n'; check "not a build name" "$(run "$work/super?offset=1048576")" "$fixed"
check "nothing left behind" "$(ls "$work" | grep -c 'props\.' || true)" 0
exit $failed

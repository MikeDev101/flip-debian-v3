#!/bin/bash
# Host side of phone-services.sh: stage the private stock payload on the phone and bring the services up or down.
#
#   scripts/vortex-ccci-stock/services.sh up      stage and start nvram_daemon, fsd and rpcd (vortex_ccci loaded)
#   scripts/vortex-ccci-stock/services.sh start   arm fsd, then start the modem (scripts/vortex-ccci-module.sh start)
#   scripts/vortex-ccci-stock/services.sh logs    status feeder and the daemons' errors and file operations
#   scripts/vortex-ccci-stock/services.sh check   the partitions' checksums against those taken at "up", while running
#   scripts/vortex-ccci-stock/services.sh pack DIR  write the payload to DIR (private: never commit it), for the image
#                                                   (VORTEX_MODEM_SERVICES of build-rootfs.sh)
#   scripts/vortex-ccci-stock/services.sh install   put it on the phone for vortex-modem.service, without a flash
#   scripts/vortex-ccci-stock/services.sh down    stop them; checks the partitions' checksums are unchanged
#
# The payload (stock ccci_fsd, ccci_rpcd, nvram_daemon, their bionic libraries and the LD_PRELOAD shims of the 4.14
# bench) is private and never committed. It is read from artifacts/vortex-v3-volte/phone-4.14/pay, which the VoLTE
# bench built from the stock firmware dump. It is copied to /run on the phone only (gone at reboot).
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=$(cd "$HERE/../.." && pwd)
MAIN=$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir | xargs dirname)
SERIAL=${ANDROID_SERIAL:-VORTEXV3-DIAG}
PAY=${VORTEX_STOCK_PAY:-$MAIN/artifacts/vortex-v3-volte/phone-4.14/pay}
W=/run/vccci-stock
adb_sh() { adb -s "$SERIAL" shell "$@"; }

pack() {
	local need out=$1
	for need in v3-nvram-fstab/vendor/bin/ccci_fsd v3-nvram-fstab/vendor/bin/ccci_rpcd \
		v3-nvram-fstab/vendor/bin/nvram_daemon v3-ready-property.so mdlog1_config; do
		[ -e "$PAY/$need" ] || { echo "missing $PAY/$need" >&2; exit 1; }
	done
	mkdir -p "$out"
	tar -C "$PAY" --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner -cf - \
		v3-nvram-fstab v3-ready-property.so mdlog1_config | gzip -n >"$out/payload.tgz"
	aarch64-linux-gnu-gcc -O2 -Wall -Wextra -Werror -static -o "$out/property-sink" "$HERE/property-sink.c"
	(cd "$out" && sha256sum payload.tgz property-sink >SHA256SUMS)
}

stage() {
	local f tmp
	tmp=$(mktemp -d)
	trap 'rm -rf "$tmp"' RETURN
	pack "$tmp"
	adb_sh "mkdir -p $W && chmod 700 $W"
	for f in "$tmp/payload.tgz" "$tmp/property-sink" "$HERE/phone-services.sh"; do
		adb -s "$SERIAL" push "$f" "$W/" >/dev/null
	done
	adb_sh "chmod 700 $W/phone-services.sh $W/property-sink"
}

# Beside the old one, checked there, then swapped in: an interrupted copy never becomes the service's payload.
install_payload() {
	local f tmp D=/usr/local/lib/vortex-modem/stock
	tmp=$(mktemp -d)
	trap 'rm -rf "$tmp"' RETURN
	pack "$tmp"
	# adb's shell has umask 0: the folder above, whose scripts root runs, would be writable for everybody
	adb_sh "umask 022; rm -rf $D.new && mkdir -p -m 0700 $D.new"
	for f in payload.tgz property-sink SHA256SUMS; do adb -s "$SERIAL" push "$tmp/$f" "$D.new/" >/dev/null; done
	adb_sh "cd $D.new && sha256sum -c --quiet SHA256SUMS && chmod 0700 property-sink && chmod 0600 payload.tgz SHA256SUMS && \
		sync && rm -rf $D && mv $D.new $D && sync"
	echo 'installed; used from the next boot'
}

case ${1:-} in
pack) [ -n "${2:-}" ] || { echo "pack where?" >&2; exit 2; }; pack "$2" ;;
install) install_payload ;;
up) stage; adb_sh "bash $W/phone-services.sh up" ;;
start) adb_sh "bash $W/phone-services.sh arm" && "$ROOT/scripts/vortex-ccci-module.sh" start ;;
check) adb -s "$SERIAL" push "$HERE/phone-services.sh" "$W/" >/dev/null && adb_sh "bash $W/phone-services.sh check" ;;
down) adb_sh "bash $W/phone-services.sh down" ;;
logs)
	adb_sh "cat $W/feeder.log 2>/dev/null; for f in nvram_daemon ccci_fsd ccci_rpcd; do echo === \$f; \
		grep -v 'ld.so' $W/\$f.log 2>/dev/null | grep -Ei 'error|fail|fsd_op|ready|hs1|status|ioctl|exit|signal' | cut -c1-180 | tail -25; done"
	;;
*) sed -n '4,11p' "$0"; exit 2 ;;
esac

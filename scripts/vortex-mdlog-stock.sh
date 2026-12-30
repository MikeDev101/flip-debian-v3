#!/bin/bash
# Development: run stock emdlogger1 on the phone against the driver's CCB log devices, to read the modem's own trace.
#
#   scripts/vortex-mdlog-stock.sh start [MODE]   start it (MODE: emdlogger1's deep_start mode, default 2: to storage)
#   scripts/vortex-mdlog-stock.sh status          its output so far, and the files it wrote
#   scripts/vortex-mdlog-stock.sh fetch DIR       copy what it wrote to DIR on the PC
#   scripts/vortex-mdlog-stock.sh stop            end it and remove everything it made on the phone
#
# Needs the driver with md_log (scripts/vortex-ccci-module.sh mdlog on, then a restart): /dev/vortex-ccci-ccbctrl and
# -ccbdhl, stock's /dev/ccci_ccb_ctrl and /dev/ccci_ccb_dhl (eccci port_smem.c). emdlogger1 runs from the phone's own
# system partition (system_ext), read-only, in a root and mount namespace of its own built as vortex-ims builds its
# root (same partitions, same property shim), with ims-run. Its /data is a RAM file system of 64 MiB
# (/run/vortex-mdlog/data, mounted outside so that its files can be fetched), and md1img is given read-only through a
# loop device. Nothing is written to the flash and nothing stays after stop.
# What it writes holds the modem's traces, which can name the network and the SIM: it stays out of Git.
set -euo pipefail
cd "$(dirname "$0")/.."
ADB=${ADB:-adb}
ST=/run/vortex-mdlog

PHONE='
set -euo pipefail
ST=/run/vortex-mdlog
LIB=/usr/local/lib/vortex-ims
SUPER=/dev/mmcblk0p44
# as vortex-ims: vendor_a and system_a inside super
VENDOR_START=983040 VENDOR_SECTORS=411320 SYSTEM_START=$((714080256 / 512))
part() {
	local loop
	loop=$(losetup -r -f --show -o $(($2 * 512)) ${3:+--sizelimit $(($3 * 512))} "$SUPER")
	[ "$(dd if="$loop" bs=1 skip=1080 count=2 status=none | od -An -tx1 | tr -d " ")" = 53ef ] ||
		{ losetup -d "$loop"; echo "no ext4 file system at sector $2 of super" >&2; return 1; }
	mkdir -p "$1"
	mount -t ext4 -o ro,noload,nodev,nosuid "$loop" "$1"
	losetup -d "$loop"
}
node() {  # node ROOT/dev/NAME /dev/vortex-ccci-X
	[ -c "$2" ] || { echo "$2 missing: the driver needs md_log" >&2; exit 1; }
	mknod -m 666 "$1" c $((0x$(stat -c %t "$2"))) $((0x$(stat -c %T "$2")))
}
inside() {
	local root=$ST/root lib md1
	mount --make-rprivate /
	mount -t tmpfs -o mode=755,nosuid tmpfs "$root"
	part "$root/stock" "$SYSTEM_START"
	part "$root/vendor" "$VENDOR_START" "$VENDOR_SECTORS"
	mkdir -p "$root"/{apex/com.android.runtime,system/lib,system/bin,dev/block/by-name,proc,sys,data,tmp,bench,mnt}
	chmod 1777 "$root/tmp"
	mount --bind -o ro "$root/stock/system/apex/com.android.runtime" "$root/apex/com.android.runtime"
	for lib in "$root"/stock/system/lib/*.so; do ln -s "/stock/system/lib/${lib##*/}" "$root/system/lib/"; done
	ln -s /apex/com.android.runtime/bin/linker "$root/system/bin/linker"
	ln -s /stock/system/system_ext "$root/system/system_ext"
	ln -s /stock/system/etc "$root/system/etc"
	install -m 0644 "$LIB/libims-shim.so" "$root/system/lib/libims-shim.so"
	mount --bind "$ST/bench" "$root/bench"
	mount --bind "$ST/data" "$root/data"
	ln -s /data/sdcard "$root/mnt/sdcard"
	mount -t proc proc "$root/proc"
	mount --rbind /sys "$root/sys"
	mount -t tmpfs -o mode=755,nosuid tmpfs "$root/dev"
	mkdir -p -m 755 "$root/dev/socket" "$root/dev/block/by-name"
	for n in null zero urandom random; do touch "$root/dev/$n"; mount --bind "/dev/$n" "$root/dev/$n"; done
	node "$root/dev/ccci_ccb_ctrl" /dev/vortex-ccci-ccbctrl
	node "$root/dev/ccci_ccb_dhl" /dev/vortex-ccci-ccbdhl
	node "$root/dev/ccci_raw_dhl" /dev/vortex-ccci-rawdhl
	node "$root/dev/ccci_md_log_ctrl" /dev/vortex-ccci-mdlogctrl
	node "$root/dev/ttyC1" /dev/vortex-ccci-mdlog
	# md1img, read-only (the loop device goes with this namespace)
	md1=$(losetup -r -f --show "$(readlink -f /dev/disk/by-partlabel/md1img_a)")
	mknod -m 444 "$root/dev/block/by-name/md1img" b $((0x$(stat -c %t "$md1"))) $((0x$(stat -c %T "$md1")))
	losetup -d "$md1"
	IMS_SHIM=/system/lib/libims-shim.so IMS_LOG_MAX=$((4 << 20)) exec "$LIB/ims-run" "$root" /system/system_ext/bin/emdlogger1
}
prop() { printf %s "$2" >"$ST/bench/prop/$1"; }
case $1 in
start)
	[ "$(cat /sys/bus/platform/devices/10014000.modem/state)" = md1:4 ] || { echo "the modem is not running" >&2; exit 1; }
	[ "$(cat /sys/module/vortex_ccci/parameters/md_log)" = Y ] || { echo "the driver runs without md_log" >&2; exit 1; }
	! [ -e $ST/pid ] || { echo "already running" >&2; exit 1; }
	umask 022
	mkdir -p $ST/bench/prop $ST/data $ST/root
	mountpoint -q $ST/data || mount -t tmpfs -o size=64m,mode=0777 tmpfs $ST/data
	mkdir -p -m 777 $ST/data/mdlog $ST/data/debuglogger $ST/data/sdcard $ST/data/ramdump
	chmod 777 $ST/bench/prop
	prop ro.build.type user; prop ro.crypto.state unencrypted; prop sys.boot_completed 1; prop ro.vendor.md_prop_ver 1
	prop vendor.service.nvram_init Ready; prop ro.vendor.num_md_protocol 2
	export -f inside part node; export ST LIB SUPER SYSTEM_START VENDOR_START VENDOR_SECTORS
	setsid unshare -m bash -c inside </dev/null >$ST/bench/run.out 2>&1 &
	echo $! >$ST/pid
	sleep 3
	cat $ST/bench/run.out
	;;
stop)
	[ -e $ST/pid ] && { pkill -TERM -s "$(cat $ST/pid)" || true; sleep 2; pkill -KILL -s "$(cat $ST/pid)" || true; }
	sleep 1
	! mountpoint -q $ST/data || umount $ST/data
	rm -rf $ST
	echo stopped
	;;
status)
	[ -e $ST/pid ] && echo "running: $(pgrep -s "$(cat $ST/pid)" | wc -l) processes" || echo "not running"
	tail -n 40 $ST/bench/log 2>/dev/null || true
	find $ST/data -type f -exec ls -l {} + 2>/dev/null | head -40
	;;
esac
'

case "${1:-}" in
start)
	$ADB shell "bash -c '$PHONE' x start"
	mode=${2:-2}
	sleep 2
	# emdlogger1's control socket (stock: MTKLogger sends deep_start,MODE)
	$ADB shell "python3 -c 'import socket,sys; s=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM); s.connect(\"\\0com.mediatek.mdlogger.socket1\"); s.send(b\"deep_start,$mode\"); s.settimeout(10); print(s.recv(256))'" ||
		echo "could not reach emdlogger1's control socket"
	;;
status|stop) $ADB shell "bash -c '$PHONE' x $1" ;;
fetch)
	[ -n "${2:-}" ] || { echo "fetch DIR" >&2; exit 2; }
	mkdir -p "$2"
	$ADB exec-out "tar -C $ST -cf - data bench/log bench/run.out | cat" | tar -C "$2" -xf -
	;;
*) sed -n '2,7p' "$0" >&2; exit 2 ;;
esac

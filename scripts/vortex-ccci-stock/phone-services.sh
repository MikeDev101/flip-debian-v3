#!/bin/bash
# Runs on the phone (arm64 Debian, Kernel #156 + the vortex_ccci module). Temporary bring-up aid, owner's choice
# 2026-12-18: the stock ccci_fsd and ccci_rpcd serve the modem's calibration files from RAM copies until our own
# file service exists. vortex-modem.service runs it at boot; services.sh runs it from the computer.
#
#   phone-services.sh up     RAM copies, nvram_daemon, then fsd + rpcd on the vortex_ccci fs/rpc devices
#   phone-services.sh arm    send fsd the "handshake 1" status and wait until it has opened the fs device
#   phone-services.sh check  compare the partitions' checksums with those taken at "up", changing nothing
#   phone-services.sh down   stop them, unmount, delete the RAM copies
#
# Nothing here writes to a partition: each partition is read with dd into /run (tmpfs; its empty blocks take no memory) and its checksum is compared
# before and after. The stock programs run as root in a chroot under /run with no /dev/block. Their logs can hold
# SIM data: they stay on the phone in /run and are never committed.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
umask 077
W=/run/vccci-stock
D=$W/root
NODE=/sys/bus/platform/devices/10014000.modem
# number name mountpoint (ext4 partitions the daemons mount rw: rw only on the RAM copy)
EXT4_PARTS='5:nvcfg:nvcfg 6:nvdata:nvdata 9:protect1:protect_f 10:protect2:protect_s'
RAW_PARTS='2:para:misc 13:proinfo:proinfo 14:nvram:nvram'

part_dev() {
	local n=$1 name=$2
	grep -qx "PARTNAME=$name" "/sys/class/block/mmcblk0p$n/uevent" ||
		{ echo "mmcblk0p$n is not $name" >&2; exit 1; }
	echo "/dev/mmcblk0p$n"
}

checksums() {
	local spec
	for spec in $EXT4_PARTS $RAW_PARTS; do
		IFS=: read -r n name _ <<<"$spec"
		sha256sum "$(part_dev "$n" "$name")"
	done
}

md_event() {
	# struct md_status_event as a 32-bit reader sees it: timeval (2 x s32), md_id, event_type, reason[32] = 48 bytes.
	# One printf, so that the FIFO gets it in one write (the reader takes each read as one whole event).
	local type=$1 now b
	now=$(date +%s)
	b=$(printf '\\x%02x\\x%02x\\x%02x\\x%02x' $((now & 255)) $((now >> 8 & 255)) $((now >> 16 & 255)) $((now >> 24 & 255)))
	b+='\x00\x00\x00\x00''\x00\x00\x00\x00'
	b+=$(printf '\\x%02x' "$type")'\x00\x00\x00'
	b+='----'$(printf '\\x00%.0s' $(seq 28))
	printf "$b"
}

# The stock services wait on /dev/ccci_md1_sta for the modem's status (vendor ccci_util broadcast). vortex_ccci has
# no such device: this feeds the same events from the driver's state file into a FIFO.
# fsd opens the fs device only after "handshake 1". vortex_ccci drops fs packets while nobody has the device open,
# and the modem asks for its files within milliseconds of handshake 1, so "arm" sends that event before the modem
# is started (trigger file), and the driver's own md1:1/md1:3 send nothing more.
status_feeder() {
	local fifo=$1 last="" state
	exec 3<>"$fifo"
	while [ -e "$W/up" ]; do
		if [ -e "$W/hs1-now" ]; then
			rm -f "$W/hs1-now"
			md_event 9 >&3	# MD_STA_EV_HS1
			echo "$(date +%T) sent HS1 (armed)" >>"$W/feeder.log"
		fi
		state=$(cat "$NODE/state" 2>/dev/null || echo gone)
		if [ "$state" != "$last" ]; then
			case $state in
			md1:4) md_event 10 >&3 ;;	# MD_STA_EV_READY
			md1:5) md_event 11 >&3 ;;	# MD_STA_EV_EXCEPTION
			md1:0) [ -z "$last" ] || md_event 12 >&3 ;;	# MD_STA_EV_STOP
			esac
			echo "$(date +%T) status $last -> $state" >>"$W/feeder.log"
			last=$state
		fi
		# quick until the modem is up; then only its end is news, and the phone should sleep
		if [ "$last" = md1:4 ]; then sleep 5; else sleep 0.2; fi
	done
}

up() {
	[ -f "$W/payload.tgz" ] || { echo "payload not staged" >&2; exit 1; }
	[ ! -e "$W/up" ] || { echo "already up" >&2; exit 1; }
	[ -c /dev/vortex-ccci-fs ] && [ -c /dev/vortex-ccci-rpc ] || { echo "vortex_ccci is not loaded" >&2; exit 1; }
	[ "$(stat -f -c %T /run)" = tmpfs ]
	checksums >"$W/parts.before" &
	local sums=$!
	rm -rf "$W/x" && mkdir -p "$W/x" && tar -C "$W/x" -xzf "$W/payload.tgz"
	mv "$W/x/v3-nvram-fstab" "$D"
	mkdir -p "$D/sandbox" "$D/data/vendor/mdlpm" "$D/data/vendor_de/md" "$D/data/mdlog" "$D/dev/socket"
	cp "$W/x/mdlog1_config" "$D/data/mdlog/"
	cp "$W/x/v3-ready-property.so" "$D/bin/ready-property.so"
	rm -f "$W/hs1-now" "$W/feeder.log"
	local spec dev img
	for spec in $RAW_PARTS; do
		IFS=: read -r n name _ <<<"$spec"
		dev=$(part_dev "$n" "$name")
		dd if="$dev" of="$D/sandbox/$name.img" ibs=65536 obs=4096 conv=sparse status=none
		cmp -s "$dev" "$D/sandbox/$name.img"
	done
	for spec in $EXT4_PARTS; do
		IFS=: read -r n name mnt <<<"$spec"
		dev=$(part_dev "$n" "$name")
		img=$D/sandbox/$name.ext4
		dd if="$dev" of="$img" ibs=65536 obs=4096 conv=sparse status=none
		cmp -s "$dev" "$img"
		mkdir -p "$D/mnt/vendor/$mnt"
		mount -t ext4 -o loop,rw,nosuid,nodev "$img" "$D/mnt/vendor/$mnt"
	done
	wait "$sums"
	[ ! -e "$D/dev/block" ]
	mount -t proc proc "$D/proc"
	local n
	for n in null zero urandom; do touch "$D/dev/$n"; mount --bind "/dev/$n" "$D/dev/$n"; done
	touch "$D/dev/ccci_fs" "$D/dev/ccci_rpc" "$D/dev/ccci_md1_sta"
	mount --bind /dev/vortex-ccci-fs "$D/dev/ccci_fs"
	mount --bind /dev/vortex-ccci-rpc "$D/dev/ccci_rpc"
	mkfifo "$W/md1_sta"
	mount --bind "$W/md1_sta" "$D/dev/ccci_md1_sta"
	touch "$W/up"

	setsid "$W/property-sink" "$D/dev/socket/property_service" "$W/nvram-ready" </dev/null >/dev/null 2>&1 &
	echo $! >"$W/pids"
	for _ in 1 2 3 4 5 6 7 8 9 10; do [ -S "$D/dev/socket/property_service" ] && break; sleep 0.1; done
	# Its work is done at "Ready", which stock's ccci_mdinit starts the modem at too; it then sleeps 10 s, syncs, ends.
	LD_LIBRARY_PATH=/lib LD_PRELOAD=/bin/log-to-stderr.so:/bin/fstab-selector.so:/bin/nvram-geometry.so \
		timeout -k 2 30 chroot "$D" /vendor/bin/nvram_daemon >"$W/nvram_daemon.log" 2>&1 </dev/null &
	local nvram=$!
	for _ in $(seq 150); do
		! grep -qs Ready "$W/nvram-ready" && kill -0 "$nvram" 2>/dev/null || break
		sleep 0.1
	done
	grep -qs Ready "$W/nvram-ready" || { echo "nvram_daemon did not say that it is ready; see $W/nvram_daemon.log" >&2; exit 1; }
	echo "nvram_daemon: Ready"

	status_feeder "$W/md1_sta" </dev/null >/dev/null 2>&1 &
	echo $! >>"$W/pids"
	LD_LIBRARY_PATH=/lib LD_PRELOAD=/bin/log-to-stderr.so:/bin/ready-property.so:/bin/fsd-trace.so \
		setsid chroot "$D" /vendor/bin/ccci_fsd 0 >"$W/ccci_fsd.log" 2>&1 </dev/null &
	echo $! >>"$W/pids"
	LD_LIBRARY_PATH=/lib LD_PRELOAD=/bin/log-to-stderr.so:/bin/ready-property.so \
		setsid chroot "$D" /vendor/bin/ccci_rpcd 0 >"$W/ccci_rpcd.log" 2>&1 </dev/null &
	echo $! >>"$W/pids"
}

opened() {	# opened PROGRAM DEVICE
	local pid
	for pid in $(pgrep -f "/vendor/bin/$1"); do
		ls -l "/proc/$pid/fd" 2>/dev/null | grep -q "/dev/$2\$" && return 0
	done
	return 1
}
fs_open() { opened ccci_fsd ccci_fs; }

arm() {
	[ -e "$W/up" ] || { echo "services are not up" >&2; exit 1; }
	fs_open || touch "$W/hs1-now"
	for _ in $(seq 1 50); do
		if opened ccci_fsd ccci_fs && opened ccci_rpcd ccci_rpc; then echo "fsd and rpcd have their devices open"; return; fi
		sleep 0.1
	done
	echo "fsd or rpcd did not open its device; see $W/*.log" >&2
	exit 1
}

compare() {
	checksums >"$W/parts.after"
	if cmp -s "$W/parts.before" "$W/parts.after"; then echo "partitions unchanged"; else echo "PARTITION CHECKSUMS DIFFER" >&2; return 1; fi
}

check() {
	[ -f "$W/parts.before" ] || { echo "services are not up" >&2; exit 1; }
	compare
}

down() {
	rm -f "$W/up"
	local pid
	if [ -f "$W/pids" ]; then
		while read -r pid; do kill -9 "$pid" 2>/dev/null || true; done <"$W/pids"
	fi
	pkill -9 -f '/vendor/bin/(ccci_(fsd|rpcd)|nvram_daemon)' 2>/dev/null || true
	sleep 0.5
	if [ -d "$D" ]; then
		grep " $D/" /proc/mounts | awk '{print $2}' | sort -r | while read -r m; do umount "$m" || umount -l "$m"; done
	fi
	if [ -f "$W/parts.before" ]; then
		compare || true
	fi
	rm -rf "$D" "$W/x" "$W/md1_sta" "$W/hs1-now" "$W/pids" "$W/parts.before" "$W/parts.after" "$W/nvram-ready"
	echo "down (logs kept in $W until reboot)"
}

case ${1:-} in
up) up ;;
arm) arm ;;
check) check ;;
down) down ;;
*) sed -n '6,9p' "$0"; exit 2 ;;
esac

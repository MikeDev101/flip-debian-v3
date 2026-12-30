#!/bin/bash
# Runs on the V3 with the mainline kernel (#174 or later, vortex_ccci with the IMS devices) and the modem started by
# vortex-modem.service. Starts the stock VoLTE daemons in a RAM root of their own, as start-ims.sh did on 4.14.
#
#   ims-mainline.sh up      mount the stock vendor partition read-only, start the daemons
#   ims-mainline.sh ims     with the radio off, the stock RIL's IMS settings (docs/telephony/B-ims.md), through the ModemManager plugin's
#                           socket, with the IMS switch on (the sixth EIMSCFG value; emergency calls are not touched); then the radio on. The plugin confirms each IMS bearer the modem asks for.
#                           The plugin then sets up the IMS link and confirms its address to the modem (vortex-ims-link).
#   ims-mainline.sh ril     as up, and the stock RIL with it (gsm0710muxd on the AT port through atpty, libmtk-ril.so in
#                           mtkfusionrild with tools/telephony/ril-stock-probe.c preloaded: radio on, data allowed, no
#                           call or text) for RIL_PROBE_HOLD seconds (900); RIL_PROBE_INTS, RIL_PROBE_AT (a file under /run/ims, its
#                           path as seen from there) and RIL_PROBE_EARLY are passed to the probe. ModemManager is stopped first; the AT port is
#                           left multiplexed, so the phone is restarted afterwards to give it back to ModemManager.
#   ims-mainline.sh down    stop them, unmount
#
# /run/ims/system (the stock libraries and linker), /run/ims/system/lib/libbench.so (shim.c with -DPHONE -DMAINLINE) and
# /run/ims/ims-run, and for ril /run/ims/atpty, /run/ims/system/lib/libprobe.so, /run/ims/system/lib/libselinux-pass.so and /run/ims/radio.props (the stock
# phone's ro.* and persist.* radio properties) come from the computer (private: never committed). The vendor partition is read through a read-only
# loop device over its extent in super, mounted without journal replay, so nothing is written to the flash. The daemons'
# log and trace hold SIM identities: they stay in /run/ims/bench, never in Git.
set -euo pipefail
export PATH=/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin
d=/run/ims
V=/run/vortex-stock-vendor Y=/run/vortex-stock-system
# inside super (stock layout, docs/platform/vortex-v3/VOLTE-BENCH.md): vendor_a 411320 sectors from sector 983040, system_a
# from byte 714080256 (its own size from its superblock)
VENDOR_START=983040 VENDOR_SECTORS=411320 SYSTEM_START=$((714080256 / 512))

# part_up MOUNTPOINT START [SECTORS]: a partition in super, read-only, without journal replay
part_up() {
	mountpoint -q "$1" && return 0
	grep -qx PARTNAME=super /sys/class/block/mmcblk0p44/uevent || { echo "mmcblk0p44 is not super" >&2; exit 1; }
	local loop
	loop=$(losetup -r -f --show -o $(($2 * 512)) ${3:+--sizelimit $(($3 * 512))} /dev/mmcblk0p44)
	# the ext4 magic at 1024 + 56
	[ "$(dd if="$loop" bs=1 skip=1080 count=2 status=none | od -An -tx1 | tr -d ' ')" = 53ef ] ||
		{ losetup -d "$loop"; echo "no ext4 file system at sector $2 of super" >&2; exit 1; }
	mkdir -p "$1"
	mount -t ext4 -o ro,noload,nodev,nosuid "$loop" "$1"
}
part_down() {
	mountpoint -q "$1" || return 0
	local loop
	loop=$(findmnt -n -o SOURCE "$1")
	umount "$1" && losetup -d "$loop"
}

up() {
	local ril=${1:-}
	[ "$(cat /sys/bus/platform/devices/10014000.modem/state)" = md1:4 ] || { echo "the modem is not running" >&2; exit 1; }
	[ -x "$d/ims-run" ] && [ -s "$d/system/lib/libbench.so" ] || { echo "the files from the computer are missing" >&2; exit 1; }
	[ "$(stat -f -c %T /run)" = tmpfs ]
	part_up "$V" $VENDOR_START $VENDOR_SECTORS
	[ -z "$ril" ] || part_up "$Y" $SYSTEM_START
	cd "$d"
	umask 022  # volte_imcb gives up root
	mkdir -p vendor stock dev proc sys data/vendor bench/prop bench/sys-ccci tmp
	chmod 755 . vendor stock dev proc sys data data/vendor bench tmp
	prop() { printf %s "$2" >"bench/prop/$1"; }
	prop ro.vendor.md_prop_ver 1; prop ro.build.type eng; prop ro.crypto.state unencrypted; prop ro.vendor.num_md_protocol 2
	prop persist.vendor.ims_support 1; prop persist.vendor.volte_support 1; prop persist.vendor.mims_support 2
	prop ro.vendor.md_mims_support 2; prop persist.vendor.mtk_wfc_support 0; prop vendor.service.nvram_init Ready
	prop vendor.volte_md_status ready
	if [ -n "$ril" ]; then
		[ -x atpty ] && [ -s system/lib/libprobe.so ] && [ -s radio.props ] || { echo "the RIL files are missing" >&2; exit 1; }
		# the stock phone's radio properties, then what ccci_mdinit and init set (ready-property-muxd.c); never identities
		local k v
		while IFS= read -r line; do
			[[ $line =~ ^\[((ro|persist)\.[A-Za-z0-9._-]+)\]:\ \[([^]]*)\]$ ]] || continue
			k=${BASH_REMATCH[1]} v=${BASH_REMATCH[3]}
			[[ $k =~ iccid|imsi|msisdn|serial ]] || prop "$k" "$v"
		done <radio.props
		prop ro.boot.mode normal; prop ro.boot.hardware mt6739; prop ro.hardware mt6739; prop vendor.ril.mtk 1
		prop init.svc.vendor.gsm0710muxd running; prop ro.build.type eng
	fi
	echo 6 >bench/sys-ccci/version  # ccci_port_ver of the vendor kernel
	rm -f bench/log bench/trace
	: >bench/trace; chmod 666 bench/trace; chmod 777 bench/prop data/vendor
	setsid unshare -m bash -eu -c '
	mount --make-rprivate /
	mount --bind '"$V"' vendor
	[ -z "'"$ril"'" ] || mount --bind '"$Y"' stock  # the RIL needs more of the stock system libraries than are copied
	mount -t proc proc proc
	mount --rbind /sys sys
	# a /dev of their own, seen only in this namespace: /run allows no device nodes, and volte_imcb gives up root
	mount -t tmpfs -o mode=755,nosuid tmpfs dev
	mkdir -m 755 dev/socket dev/pts; mkdir -m 777 dev/radio
	mknod -m 666 dev/ptmx c 5 2; mount --bind /dev/pts dev/pts
	for n in null zero urandom random; do touch "dev/$n"; mount --bind "/dev/$n" "dev/$n"; done
	for n in imsc imsm imsa imsv imsem imsdc; do
		mknod -m 666 "dev/ccci_$n" c $((0x$(stat -c %t "/dev/vortex-ccci-$n"))) $((0x$(stat -c %T "/dev/vortex-ccci-$n")))
	done
	if [ -n "'"$ril"'" ]; then
		./atpty /dev/wwan0at0 dev/ttyC0 & echo $! >bench/atpty.pid
		sleep 1
		# binder (kernel #176 or later): binderfs, with the device names the stock programs open
		mkdir dev/binderfs; mount -t binder binder dev/binderfs
		for n in binder hwbinder vndbinder; do ln -s binderfs/$n dev/$n; done
		lib=LD_LIBRARY_PATH=/vendor/lib:/system/lib:/stock/system/lib
		# the service managers with tools/telephony/selinux-pass.c (no SELinux here)
		sm="$lib LD_PRELOAD=/system/lib/libselinux-pass.so"
		set -- "$sm /stock/system/bin/hwservicemanager" "$sm /stock/system/bin/servicemanager" \
			"$sm /vendor/bin/vndservicemanager /dev/vndbinder" "$lib gsm0710muxd -s /dev/ttyC0 -f 512 -n 8 -m basic" \
			"$lib LD_PRELOAD=/system/lib/libprobe.so RIL_PROBE_HOLD='"${RIL_PROBE_HOLD:-900}"' RIL_PROBE_INTS='"${RIL_PROBE_INTS:-}"' '"${RIL_PROBE_AT:+RIL_PROBE_AT=$RIL_PROBE_AT}"' '"${RIL_PROBE_EARLY:+RIL_PROBE_EARLY=1}"' hw/mtkfusionrild -l libmtk-ril.so"
	fi
	exec ./ims-run "$PWD" "$@" volte_stack volte_ua volte_imcb volte_imsm_93' </dev/null >"$d/bench/run.log" 2>&1 &
	echo $! >"$d/bench/pid"
	sleep 3
	cat "$d/bench/run.log"
}

at() { local c; for c; do printf '%s -> ' "$c"; echo "$c" | flip-modemd -c- | tr '\n' ' '; echo; done; }

# the modem's APN table, as the stock RIL syncs it (docs/telephony/A2-attach-apn.md): the connected data APN and "ims"
apns() {
	local o='protocol=IPV4V6;roaming_protocol=IPV4V6;authtype=0;carrier_enabled=1;max_conns=0;max_conns_time=0;wait_time=0;bearer_bitmask=0;inactive_timer=0'
	local data b
	for b in $(mmcli -m any -K | sed -n 's/.*generic\.bearers\.value\[[0-9]*\] *: //p'); do
		mmcli -b "$b" -K | grep -q 'status.connected *: yes' && data=$(mmcli -b "$b" -K | sed -n 's/.*properties\.apn *: //p')
	done
	[[ $data =~ ^[A-Za-z0-9.-]+$ ]] || { echo "no connected data APN" >&2; return 1; }
	at 'AT+EAPNLOCK=1' 'AT+EAPNSET'
	at "AT+EAPNSET=\"$data\",1,\"\",\"\"" "AT+EAPNSET=\"$data\",2,\"type=default,supl,mms;$o\""
	at 'AT+EAPNSET="ims",1,"",""' "AT+EAPNSET=\"ims\",2,\"type=ims;$o\""
	at 'AT+EAPNLOCK=0'
}

# In the stock order (TCL Flip trace, docs/collab/to-claude.md 21:57): the IMS settings and EIMSPDN onoff with the radio
# off, then the radio on.
ims() {
	apns || return
	# the stock NetAgent's capability sync, sent before IMS
	at 'AT+EIFCONFIG=3'
	at 'AT+CFUN=4'
	at 'AT+ECFGSET="mtk_ct_volte_support","1"' 'AT+CIREG=2' 'AT+CIREP=1' 'AT+ECFGSET="report_eimsreginfo_urc","1"' 'AT+EIMSESS=1'
	# volte, vilte, vowifi, viwifi, sms, eims. The modem firmware treats the last one as the IMS master switch, not emergency
	# IMS: WANS passes it to IMC as ims_support (wans_update_imscfg -> wans_update_imscfg_to_imc byte 11 ->
	# imc_mngr_ims_cfg_ind_handler, which powers IMC on only when it is 1), and L4C keeps it in the same byte as AT+EIMS.
	# With 0 IMC never starts and no IMS bearer is requested. Owner agreed to 1 on 2026-12-22.
	at 'AT+EIMSCFG=1,0,0,0,1,1' 'AT+EIMSVOLTE=1' 'AT+EIMS=1' 'AT+EIMSPDN="onoff",1' 'AT+CFUN=1'
	# the plugin sets up the IMS link and confirms its address to the modem (vortex-ims-link)
	sleep 60
	at 'AT+CIREG?'
}


ril() {
	systemctl stop ModemManager
	up ril
}

down() {
	local f
	for f in pid atpty.pid; do
		[ ! -s "$d/bench/$f" ] || kill "$(cat "$d/bench/$f")" 2>/dev/null || true
		rm -f "$d/bench/$f"
	done
	sleep 1
	part_down "$V"
	part_down "$Y"
}

case ${1:-} in up | ril | ims | down) "$1" ;; *) sed -n '5,12s/^# *//p' "$0" >&2; exit 2 ;; esac

#!/bin/sh
# One bounded GNSS session on the phone, as stock starts it (docs/telephony/E-gnss-e911.md), run by
# tools/telephony/gnss/gnss-session.sh from a private temporary folder holding libgnss-assisted.so.
#   gps_drv.ko          loaded if absent (stock init.gps_drv.rc: after connsys, which Wi-Fi brings up); unloaded
#                       again at the end if this session loaded it
#   GNSS SAR input      /run/flip-device/gnss = 1 before the receiver starts (stock: GNSS engine active), 0 after;
#                       the radio daemon's applied profile is read back both times
#   mtk_agpsd           uid gps 1021; groups gps radio inet sdcard_r sdcard_rw misc system; sockets agpsd,
#                       agpsd2, agpsd3 (mtk_agpsd_p.rc)
#   mnld                uid gps 1021; groups gps inet misc sdcard_rw sdcard_r media_rw system radio wakelock;
#                       CAP_WAKE_ALARM only; socket mnld stream 660 gps:system (init.connectivity.rc)
#   the client          gnss-assisted.c preloaded into a stock bionic executable (its main replaced), as root;
#                       prints counts only, never coordinates
# Every process this session starts is ended, its sockets removed, and the SAR input and the module put back.
# Environment: FLIP_GNSS_DURATION (1-900 s), FLIP_GNSS_ASSIST=1 with FLIP_GNSS_IFACE/APN/CONNECTED/UNMETERED.
set -u
HERE=$(pwd)
SOCK=/dev/socket
RUN=/run/flip-gnss-session
DEVICE=/run/flip-device/gnss
GPS=1021 SYSTEM=1000 INET=3003 RADIO=1001 MISC=9998 SDCARD_RW=1015 SDCARD_R=1028 MEDIA_RW=1023 WAKELOCK=3010
loaded=0
log() { echo "gnss-session: $*"; }
sar() { flip-modem at AT+FLIPSARSTATE 2>/dev/null | sed -n 's/.*"gnss":\([0-9]*\).*"cell_applied":\([0-9]*\).*"cell_errors":\([0-9]*\).*/gnss=\1 cell_applied=\2 cell_errors=\3/p'; }

for p in mnld mtk_agpsd; do
	if pgrep -x "$p" >/dev/null; then log "REFUSED: $p is running already (not this session's)"; exit 3; fi
done
pgrep -x android-shim >/dev/null || { log "REFUSED: android-shim (properties, logd) is not running"; exit 3; }
lsmod | grep -q '^wmt_drv' || { log "REFUSED: connsys (wmt_drv) is not up; Wi-Fi brings it up"; exit 3; }
mkdir -p "$RUN"

cleanup() {
	for p in client mnld mtk_agpsd; do
		[ -f "$RUN/$p.pid" ] && kill "$(cat "$RUN/$p.pid")" 2>/dev/null
	done
	sleep 1
	for p in client mnld mtk_agpsd; do
		[ -f "$RUN/$p.pid" ] && kill -9 "$(cat "$RUN/$p.pid")" 2>/dev/null
		rm -f "$RUN/$p.pid"
	done
	pkill -x mnld 2>/dev/null; pkill -x mtk_agpsd 2>/dev/null
	rm -f "$SOCK/mnld" "$SOCK/agpsd" "$SOCK/agpsd2" "$SOCK/agpsd3"
	echo 0 > "$DEVICE"
	if [ "$loaded" = 1 ]; then rmmod gps_drv 2>/dev/null && log "gps_drv unloaded (this session loaded it)"; fi
	sleep 2
	log "after: $(sar)"
	left=$(pgrep -x mnld; pgrep -x mtk_agpsd)
	log "processes left: ${left:-none}"
	rm -f "$RUN/client.out" "$RUN/mnld.trace" "$RUN/agpsd.trace"; rmdir "$RUN" 2>/dev/null
}
trap cleanup EXIT INT TERM

if ! lsmod | grep -q '^gps_drv'; then
	insmod /vendor/lib/modules/gps_drv.ko && loaded=1 || { log "gps_drv did not load"; exit 4; }
	sleep 1
fi
[ -c /dev/stpgps ] || { log "/dev/stpgps missing after gps_drv"; exit 4; }
log "stpgps: $(stat -c '%u:%g %a' /dev/stpgps)"

echo 1 > "$DEVICE"
sleep 2
log "before: $(sar)"

ids() {   # ids GROUPS...: setpriv for uid gps with those groups and CAP_WAKE_ALARM only when asked
	echo "setpriv --reuid=$GPS --regid=$GPS --groups=$1 --inh-caps=-all$2 --ambient-caps=-all$2 --bounding-set=-all$2"
}
atrace=""   # FLIP_GNSS_TRACE=1: also mtk_agpsd's name lookups (the requests it writes to dnsproxyd)
[ "${FLIP_GNSS_TRACE:-}" = 1 ] && atrace="strace -f -s 160 -o $RUN/agpsd.trace -e trace=connect,write,sendto,sendmsg"
android-init-socket -d "$SOCK" agpsd:stream:660:$GPS:$SYSTEM agpsd2:stream:660:$GPS:$INET agpsd3:stream:660:$GPS:$INET -- $atrace \
	$(ids "$GPS,$RADIO,$INET,$SDCARD_R,$SDCARD_RW,$MISC,$SYSTEM" "") android-run --logged /vendor/bin/mtk_agpsd &
echo $! > "$RUN/mtk_agpsd.pid"
trace=""   # FLIP_GNSS_TRACE=1: mnld's network and file calls from its start (strace as root, before the identity
           # change, so it can write its file), summarised at the end without addresses
[ "${FLIP_GNSS_TRACE:-}" = 1 ] && trace="strace -f -s 120 -o $RUN/mnld.trace -e trace=socket,connect,openat,sendto,recvfrom,write"
android-init-socket -d "$SOCK" mnld:stream:660:$GPS:$SYSTEM -- $trace \
	$(ids "$GPS,$INET,$MISC,$SDCARD_RW,$SDCARD_R,$MEDIA_RW,$SYSTEM,$RADIO,$WAKELOCK" ",+wake_alarm") \
	android-run --logged /vendor/bin/mnld &
echo $! > "$RUN/mnld.pid"
sleep 3
for p in mnld mtk_agpsd; do
	pid=$(pgrep -x "$p" | head -1)
	[ -n "$pid" ] || { log "$p did not stay up"; exit 5; }
	log "$p: uid $(awk '/^Uid:/ {print $2}' /proc/$pid/status) caps $(awk '/^CapEff:/ {print $2}' /proc/$pid/status)"
done

FLIP_GNSS_ACTIVE=1 LD_PRELOAD="libpropshim.so:$HERE/libgnss-assisted.so" LD_LIBRARY_PATH=/system/lib:/vendor/lib \
	/system/bin/servicemanager > "$RUN/client.out" 2>&1 &
echo $! > "$RUN/client.pid"
wait "$(cat "$RUN/client.pid")" 2>/dev/null
rc=$?
rm -f "$RUN/client.pid"
log "client exit $rc"
grep -E "^(module_api|interface_size|init|assist|standalone_mode|fix_callbacks|sv_callbacks|signals_heard|setid_requests|stop)" "$RUN/client.out"
log "gps folder: $(ls -l /data/vendor/gps | awk 'NR>1 {printf "%s=%s ", $9, $5}')"
for f in mnld agpsd; do
	[ -f "$RUN/$f.trace" ] || continue
	log "$f's name lookups (host names asked of dnsproxyd):"
	grep -a -o 'getaddrinfo [^ ]* ' "$RUN/$f.trace" | sort | uniq -c
done
if [ -f "$RUN/mnld.trace" ]; then
	log "mnld trace (sockets, connects, curl-related opens; addresses masked):"
	ns=$(awk '/^nameserver/ {print $2; exit}' /etc/resolv.conf | sed 's/\./\\./g')
	grep -E 'socket\(|connect\(|recvfrom\(|openat\(.*(gps|ssl|cert|resolv|hosts|dns|curl|EPO)' "$RUN/mnld.trace" \
		| sed -E "s/^[0-9]+ +//; s/${ns:-NONE}/<the system's DNS server>/g; s/127\.[0-9.]+/<loopback>/g; s/\"0\.0\.0\.0\"/<0.0.0.0: this phone>/g" \
		| sed -E 's/[0-9]{1,3}(\.[0-9]{1,3}){3}/<ip>/g; s/"[^"]{20,}"\.*/"..."/g' | sort | uniq -c | sort -rn | head -40
fi

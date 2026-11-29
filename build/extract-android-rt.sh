#!/bin/bash
# Build build/android-rt: the Android (bionic) runtime and the stock vendor pieces our services start or load
# (radio, IMS, Wi-Fi/BT, audio, camera, thermal, battery, GNSS), extracted from one stock super image. Proprietary,
# not committed to git.
#   apex/com.android.runtime/{bin/linker,lib/bionic/*}   bionic linker + libc
#   system/lib/*         NEEDED closure of the vendor binaries
#   vendor/bin/          wmt_loader wmt_launcher wlan_assistant ccci_mdinit ccci_fsd ccci_rpcd gsm0710muxd ...
#   vendor/lib/*         vendor libraries in the NEEDED closure (libnvram, libccci_util...)
#   vendor/firmware/     connsys firmware + WMT_SOC.cfg
#   vendor/lib/modules/  wmt_drv, wmt_chrdev_wifi, wlan_drv_gen2, bt_drv, ...
#   + extract-radio-rt.py, extract-stock-{audio,thermal,camera}.py run against the same super
#
#   extract-android-rt.sh [SUPER [LOGO]]   SUPER defaults to ../dump/super.img, the base build (UPEJ; the other
#                                     families come from tools/platform/multi-model/sources.tsv); its partitions are
#                                     located from its own LP metadata. LOGO, the
#                                     same phone's logo partition (power-off charging pictures), defaults to logo.img
#                                     next to SUPER.
# FLIP_ANDROID_RT names the runtime to replace (default build/android-rt). Everything is extracted into a stage next
# to it and checked (tools/platform/android-rt/android-rt-check.py); the runtime is replaced only by a complete
# stage, in one rename. Any failure leaves the previous runtime exactly as it was.
set -euo pipefail
# Every host tool the extraction uses, before anything is read or written (docs/FLASHING.md, Host prerequisites).
missing=""
for tool in python3 debugfs readelf ffmpeg awk grep sort tr wc du mktemp realpath; do
	command -v "$tool" >/dev/null 2>&1 || missing="$missing $tool"
done
[ -z "$missing" ] || { echo "extract-android-rt: missing host tools:$missing (docs/FLASHING.md, Host prerequisites); nothing changed" >&2; exit 1; }
OUT=$(realpath -m "${FLIP_ANDROID_RT:-$(dirname "$0")/android-rt}")
case "$OUT" in *[[:space:]]*) echo "extract-android-rt: $OUT: debugfs requests cannot take a path with spaces" >&2; exit 1;; esac
cd "$(dirname "$0")"
CHECK=../tools/platform/android-rt/android-rt-check.py
SUPER=$(realpath -m "${1:-../dump/super.img}")
[ -f "$SUPER" ] && [ -r "$SUPER" ] || { echo "extract-android-rt: cannot read $SUPER; $OUT left as it was" >&2; exit 1; }
LOGO=$(realpath -m "${2:-$(dirname "$SUPER")/logo.img}")
[ -f "$LOGO" ] && [ -r "$LOGO" ] || { echo "extract-android-rt: cannot read $LOGO; $OUT left as it was" >&2; exit 1; }
W=$(mktemp -d)
mkdir -p "$(dirname "$OUT")"
S=$(mktemp -d "$(dirname "$OUT")/.$(basename "$OUT").new.XXXXXX")
# The publish step may leave the previous runtime at $S.old; it is removed only once $OUT is in place again.
trap 'rm -rf "$W" "$S"; if [ -e "$OUT" ]; then rm -rf "$S.old"; fi' EXIT
# Logical partitions are found from the image's own LP metadata (layouts differ per unit and OTA history; the
# UPEJ factory image keeps vendor in three extents). lpsuper refuses a corrupt, truncated or unknown layout.
python3 -I ../tools/lpsuper.py info "$SUPER"
for p in vendor system product; do
	python3 -I ../tools/lpsuper.py extract "$SUPER" "$p" "$W/$p.img"
done

mkdir -p "$S"/{apex,system/lib,system/bin,vendor/bin,vendor/lib}   # firmware/, lib/modules/ are created by rdump
debugfs -R "rdump /system/apex/com.android.runtime $S/apex" $W/system.img 2>/dev/null
debugfs -R "dump /system/priv-app/FPWea/FPWea.apk $W/FPWea.apk" $W/system.img 2>/dev/null
python3 ../tools/extract-alert-tones.py "$W/FPWea.apk" "$S"/media/alerts
python3 ../tools/extract-ui-tones.py "$W/product.img" "$S"/media/ui
python3 ../tools/extract-ui-tones.py "$W/product.img" "$S"/media/notifications notifications   # message tones
python3 -I ../tools/extract-charger-images.py "$LOGO" "$S"/media/charger                       # flip-charger
python3 -I ../tools/extract-regulatory.py "$W/system.img" "$S"/media/regulatory                # E-Label (*#07#)
for b in wmt_loader wmt_launcher wlan_assistant fuelgauged fuelgauged_nvram nvram_daemon ccci_mdinit ccci_fsd ccci_rpcd gsm0710muxd muxreport volte_md_status volte_imsm_93 volte_stack volte_ua volte_imcb thermal_manager thermalloadalgod mnld mtk_agpsd mcDriverDaemon; do
	debugfs -R "dump /bin/$b $S/vendor/bin/$b" $W/vendor.img 2>/dev/null
	[ -s "$S/vendor/bin/$b" ] || { echo "MISSING stock executable: $b" >&2; exit 1; }
done
chmod 0755 "$S"/vendor/bin/*
debugfs -R "rdump /firmware $S/vendor" $W/vendor.img 2>/dev/null
debugfs -R "rdump /lib/modules $S/vendor/lib" $W/vendor.img 2>/dev/null
# Trustonic TEE: the secure drivers mcDriverDaemon loads at start and serves to the kernel (flip-tee).
mkdir -p "$S"/vendor/app
debugfs -R "rdump /app/mcRegistry $S/vendor/app" $W/vendor.img 2>/dev/null
# These implementations are loaded with dlopen. Seed their NEEDED closure too.
# hw/gps.default.so: the stock GNSS HAL the GNSS client loads (README Location; it was only ever copied by hand).
dynamic_libraries=(libfgauge_gm30.so libmtcloader.so libthermalalgo.so libbt-vendor.so hw/gps.default.so)
mkdir -p "$S"/vendor/lib/hw
for l in "${dynamic_libraries[@]}"; do
	debugfs -R "dump /lib/$l $S/vendor/lib/$l" $W/vendor.img 2>/dev/null
done
[ -s "$S"/vendor/lib/libbt-vendor.so ] || { echo 'MISSING stock Bluetooth vendor library' >&2; exit 1; }
[ -s "$S"/vendor/lib/hw/gps.default.so ] || { echo 'MISSING stock GNSS HAL' >&2; exit 1; }
mkdir -p "$S"/vendor/etc
debugfs -R "dump /etc/fstab.mt6739 $S/vendor/etc/fstab.mt6739" $W/vendor.img 2>/dev/null
debugfs -R "rdump /etc/.tp $S/vendor/etc" $W/vendor.img 2>/dev/null
# The native RIL reads these itself, including operator-specific emergency
# numbers and SOS APNs. Keep every stock variant, rather than only our test SIM.
for f in ecc_list.xml ecc_list_preference.xml ecc_list_OP01.xml ecc_list_OP02.xml \
         ecc_list_OP09.xml ecc_list_OP12.xml ecc_list_OP17.xml ecc_list_OP18.xml \
         ecc_list_OP20.xml ecc_list_OP236.xml vendor-apns-conf.xml; do
	debugfs -R "dump /etc/$f $S/vendor/etc/$f" $W/vendor.img 2>/dev/null
	[ -s "$S/vendor/etc/$f" ] || { echo "MISSING stock emergency data: $f" >&2; exit 1; }
done
# GNSS engine + A-GNSS (E911 control-plane positioning, docs/telephony/E-gnss-e911.md). NEEDED closure below adds
# libmnl, libDR, libsensorndkbridge, sensors HIDL, libcurl/libssl, libnetd_client, libandroid_net. mtk_agpsd's
# dlopen candidates (libviagpsrpc, libapmonitor_vendor) do not exist on stock either.
debugfs -R "dump /etc/MNL_Config.xml $S/vendor/etc/MNL_Config.xml" $W/vendor.img 2>/dev/null
debugfs -R "rdump /etc/gnss $S/vendor/etc" $W/vendor.img 2>/dev/null
for f in MNL_Config.xml gnss/agps_profiles_conf2.xml; do
	[ -s "$S/vendor/etc/$f" ] || { echo "MISSING stock GNSS config: $f" >&2; exit 1; }
done

need() { readelf -d "$1" 2>/dev/null | awk '/NEEDED/{gsub(/[\[\]]/,"",$5); print $5}'; }
todo=$(for b in "$S"/vendor/bin/* "${dynamic_libraries[@]/#/$S/vendor/lib/}"; do need "$b"; done | sort -u); seen=" "
while [ -n "$todo" ]; do
	next=""
	for l in $todo; do
		case "$seen" in *" $l "*) continue ;; esac
		seen="$seen$l "
		[ -e "$S/apex/com.android.runtime/lib/bionic/$l" ] && continue
		# vendor libraries first (libnvram, libccci_util, ...), then system
		dst="$S"/vendor/lib/$l
		debugfs -R "dump /lib/$l $dst" $W/vendor.img 2>/dev/null
		if [ ! -s "$dst" ]; then
			rm -f "$dst"; dst="$S"/system/lib/$l
			debugfs -R "dump /system/lib/$l $dst" $W/system.img 2>/dev/null
		fi
		[ -s "$dst" ] || { echo "MISSING stock library: $l" >&2; exit 1; }
		next="$next $(need "$dst")"
	done
	todo=$(echo $next | tr ' ' '\n' | sort -u)
done
[ -s "$S"/vendor/lib/libbluetooth_mtk.so ] || { echo 'MISSING stock Bluetooth controller support' >&2; exit 1; }
# relative links so they work both in place and when copied under /opt/android
ln -sfn ../../apex/com.android.runtime/bin/linker "$S"/system/bin/linker
for l in libc.so libdl.so libm.so libdl_android.so; do
	ln -sfn ../../apex/com.android.runtime/lib/bionic/$l "$S"/system/lib/$l
done
# stock build properties for libpropshim (read-only defaults; runtime values go
# to /run/android-props via android-shim). Later files override earlier ones.
{
	debugfs -R "cat /system/build.prop" $W/system.img 2>/dev/null
	debugfs -R "cat /system/product/etc/build.prop" $W/system.img 2>/dev/null
    # Product is a separate logical partition; debugfs cannot follow the
    # /system/product symlink into it. Preserve its hardware battery policy.
    debugfs -R "cat /build.prop" $W/product.img 2>/dev/null | \
        awk '/^ro\.vendor\.battery\.(dischargeVol|chargeVol)=/'
	debugfs -R "cat /build.prop" $W/vendor.img 2>/dev/null
	debugfs -R "cat /default.prop" $W/vendor.img 2>/dev/null
	debugfs -R "cat /odm/etc/build.prop" $W/vendor.img 2>/dev/null
} | grep -E '^[a-zA-Z0-9_.-]+=' | grep -v '^import' |
	# Model identity and per-family keys come from /usr/share/flip/models/<family>.props at boot (flip-model);
	# the shared file must not claim the model of whichever super it was extracted from.
	grep -v -E -f <(grep -v '^#' rootfs-overlay/usr/share/flip/models/shared-exclude.txt) > "$S"/android-props.defaults
echo "$(wc -l < "$S"/android-props.defaults) default properties"
# The rest of the stock pieces, from the same partitions, into the same stage.
export FLIP_ANDROID_RT="$S" FLIP_STOCK_VENDOR="$W/vendor.img" FLIP_STOCK_SYSTEM="$W/system.img"
python3 -I extract-radio-rt.py
python3 -I ../tools/extract-stock-audio.py
python3 -I ../tools/extract-stock-thermal.py
python3 -I ../tools/extract-stock-camera.py
# Every other Flip 2 family's own stock data (properties, the vendor files that differ, the emergency list union),
# from each family's stock super (tools/platform/multi-model/sources.tsv; FLIP_MODEL_DUMPS), checked against the
# tracked overlays.sha256. SUPER must be the base build (ours); a missing input stops the build.
python3 -I ../tools/platform/multi-model/model-data.py "$S" --base "$SUPER" --props rootfs-overlay/usr/share/flip/models
python3 -I "$CHECK" --publish "$S" "$OUT"
du -sh "$OUT"

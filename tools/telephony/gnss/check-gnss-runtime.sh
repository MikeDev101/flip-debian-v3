#!/bin/sh
# Verify that an extracted runtime (build/android-rt, or /opt/android on the phone) holds the stock GNSS engine
# and A-GNSS daemon with everything they load: binaries, configuration, and the whole NEEDED closure.
#   tools/telephony/gnss/check-gnss-runtime.sh [RUNTIME_DIR]      exit status = number of problems; 99 = could not check
# Read-only. Nothing is started: this is the install/extract gate, not a GNSS test.
RT=${1:-$(dirname "$0")/../../../build/android-rt}
# The closure is read with readelf (FLIP_READELF overrides). Without it nothing can be inspected, and that is a
# failure of the check, never an empty closure with no problems (a phone image has no readelf: run this on the
# build host against the extracted runtime; on the phone the evidence is the file hash manifest).
READELF=${FLIP_READELF:-readelf}
command -v "$READELF" >/dev/null 2>&1 || { echo "CANNOT CHECK: $READELF is not available here; library closure not inspected"; exit 99; }
bad=0
fail() { echo "MISSING $*"; bad=$((bad + 1)); }
for b in mnld mtk_agpsd; do [ -x "$RT/vendor/bin/$b" ] || fail "vendor/bin/$b"; done
for f in MNL_Config.xml gnss/agps_profiles_conf2.xml; do [ -s "$RT/vendor/etc/$f" ] || fail "vendor/etc/$f"; done
find_lib() {
	[ "$1" = ld-android.so ] && [ -e "$RT/apex/com.android.runtime/bin/linker" ] && { echo "$RT/apex/com.android.runtime/bin/linker"; return 0; }   # provided by the linker itself
	for d in vendor/lib system/lib apex/com.android.runtime/lib/bionic apex/com.android.vndk.current/lib; do [ -e "$RT/$d/$1" ] && { echo "$RT/$d/$1"; return 0; }; done
	return 1
}
need() { "$READELF" -d "$1" 2>/dev/null | awk '/NEEDED/{gsub(/[\[\]]/,"",$5); print $5}'; }
todo=$(for b in mnld mtk_agpsd; do [ -e "$RT/vendor/bin/$b" ] && need "$RT/vendor/bin/$b"; done | sort -u); seen=" "; count=0
while [ -n "$todo" ]; do
	next=""
	for l in $todo; do
		case "$seen" in *" $l "*) continue ;; esac
		seen="$seen$l "
		p=$(find_lib "$l") || { fail "library $l"; continue; }
		count=$((count + 1)); next="$next $(need "$p")"
	done
	todo=$(echo $next | tr ' ' '\n' | sort -u)
done
# Both daemons are dynamically linked: resolving no library at all means the inspection itself did not work.
[ "$count" -gt 0 ] || { echo "CANNOT CHECK: no NEEDED entries could be read from the GNSS daemons"; exit 99; }
echo "GNSS runtime: $count libraries resolved, $bad problem(s)"
exit "$bad"

#!/bin/sh
# check-gnss-runtime.sh against small ELF fixtures built here (no firmware needed). Host only.
#   tools/telephony/gnss/test-check-gnss-runtime.sh
here=$(cd "$(dirname "$0")" && pwd)
d=$(mktemp -d); trap 'rm -rf "$d"' EXIT
checks=0; failed=0
ok() { checks=$((checks + 1)); }
bad() { checks=$((checks + 1)); failed=$((failed + 1)); echo "FAILED: $*"; }
rt=$d/rt; mkdir -p "$rt/vendor/bin" "$rt/vendor/lib" "$rt/system/lib" "$rt/vendor/etc/gnss" "$d/src"
CC=${CC:-cc}
echo 'int dr(void){return 1;}' > "$d/src/dr.c"
echo 'int dr(void); int mnl(void){return dr();}' > "$d/src/mnl.c"
echo 'int mnl(void); int main(void){return mnl();}' > "$d/src/main.c"
$CC -shared -fPIC -nostdlib -Wl,-soname,libDR.so -o "$rt/system/lib/libDR.so" "$d/src/dr.c" || exit 2
$CC -shared -fPIC -nostdlib -Wl,-soname,libmnl.so -o "$rt/vendor/lib/libmnl.so" "$d/src/mnl.c" -L"$rt/system/lib" -lDR || exit 2
for b in mnld mtk_agpsd; do
	$CC -nostdlib -Wl,-e,main -o "$rt/vendor/bin/$b" "$d/src/main.c" -L"$rt/vendor/lib" -lmnl -Wl,-rpath-link,"$rt/system/lib" || exit 2
done
echo x > "$rt/vendor/etc/MNL_Config.xml"; echo x > "$rt/vendor/etc/gnss/agps_profiles_conf2.xml"
run() { out=$("$@" sh "$here/check-gnss-runtime.sh" "$rt" 2>&1); rc=$?; }

run env; [ "$rc" = 0 ] && [ "$out" = "GNSS runtime: 2 libraries resolved, 0 problem(s)" ] && ok || bad "complete runtime: rc $rc: $out"
# A missing inspection tool is a failure of the check, not an empty, clean closure (found on the handset).
run env FLIP_READELF=no-such-readelf
[ "$rc" = 99 ] && ok || bad "missing readelf gave exit status $rc"
case "$out" in *"CANNOT CHECK: no-such-readelf is not available"*) ok ;; *) bad "missing readelf not named: $out" ;; esac
case "$out" in *"0 problem"*|*"libraries resolved"*) bad "missing readelf still printed a result: $out" ;; *) ok ;; esac
# A tool that runs but reads nothing (wrong architecture support, broken binary): also not a pass.
printf '#!/bin/sh\nexit 0\n' > "$d/silent-readelf"; chmod +x "$d/silent-readelf"
run env FLIP_READELF="$d/silent-readelf"; [ "$rc" = 99 ] && ok || bad "a readelf that prints nothing gave exit status $rc: $out"
# Real problems are still counted and named.
mv "$rt/system/lib/libDR.so" "$d/"; rm "$rt/vendor/etc/MNL_Config.xml"
run env; [ "$rc" = 2 ] && ok || bad "two problems gave exit status $rc: $out"
case "$out" in *"MISSING vendor/etc/MNL_Config.xml"*"MISSING library libDR.so"*) ok ;; *) bad "problems not named: $out" ;; esac
mv "$d/libDR.so" "$rt/system/lib/"; echo x > "$rt/vendor/etc/MNL_Config.xml"; rm "$rt/vendor/bin/mtk_agpsd"
run env; [ "$rc" = 1 ] && ok || bad "missing daemon gave exit status $rc: $out"
echo "$((checks - failed))/$checks checks passed"
[ "$failed" = 0 ]

#!/bin/sh
# flip-nitz --apply against a scratch root (zone link only; the clock is not touched: time within threshold is not tested here)
set -eu
d=$(mktemp -d); trap 'rm -rf "$d"' EXIT; mkdir "$d/etc"
out=$(./flip-nitz --root "$d" --mcc 311 "26/11/16,20:04:05-24,0")      # --root: never read the host's own zone
[ "$out" = "time=1794859445 zone=America/Chicago clock=kept tz=kept rtc=-" ] || { echo "dry-run: $out"; exit 1; }
out=$(./flip-nitz --apply --root "$d" --mcc 425)
[ "$out" = "time=- zone=Asia/Jerusalem clock=kept tz=set rtc=-" ] || { echo "apply: $out"; exit 1; }
[ "$(readlink "$d/etc/localtime")" = /usr/share/zoneinfo/Asia/Jerusalem ] || { echo "zone link"; exit 1; }
[ "$(cat "$d/etc/timezone")" = Asia/Jerusalem ] || { echo "zone name file"; exit 1; }
out=$(./flip-nitz --apply --root "$d" --mcc 425); [ "$out" = "time=- zone=Asia/Jerusalem clock=kept tz=kept rtc=-" ] || { echo "repeat: $out"; exit 1; }
# Handset case 2026-11-16: the signal arrives before the serving country. Dry runs (the clock is never touched here).
ln -sfn /usr/share/zoneinfo/America/New_York "$d/etc/localtime"
out=$(./flip-nitz --root "$d" "26/11/16,20:04:05-20,0")
[ "$out" = "time=1794859445 zone=- clock=kept tz=kept rtc=-" ] || { echo "unknown country: $out"; exit 1; }
out=$(./flip-nitz --root "$d" --mcc 311 --age-ms 5000 "26/11/16,20:04:05-20,0")           # replay once the country is known
[ "$out" = "time=1794859450 zone=America/New_York clock=kept tz=kept rtc=-" ] || { echo "replay: $out"; exit 1; }
ln -sfn /usr/share/zoneinfo/America/Detroit "$d/etc/localtime"
out=$(./flip-nitz --root "$d" --mcc 311 "26/11/16,20:04:05-20,0"); [ "${out#* }" = "zone=America/Detroit clock=kept tz=kept rtc=-" ] || { echo "bias: $out"; exit 1; }
ln -sfn /usr/share/zoneinfo/America/Eirunepe "$d/etc/localtime"                             # a phone already mis-set is repaired
out=$(./flip-nitz --root "$d" --mcc 311 "26/11/16,20:04:05-20,0"); [ "${out#* }" = "zone=America/New_York clock=kept tz=kept rtc=-" ] || { echo "repair: $out"; exit 1; }
out=$(./flip-nitz --root "$d" --mcc 1 "26/11/16,20:04:05-20,0"); case "$out" in *zone=America/Eirunepe*) ;; *) echo "test network keeps a fitting zone: $out"; exit 1;; esac
# Hardware clock. A fixture root never reaches the system clock or /dev/rtc0; a named device that is not an RTC
# fails visibly (exit 1, rtc=failed) while the zone is still set; untrusted input never reaches the device at all.
ln -sfn /usr/share/zoneinfo/Etc/UTC "$d/etc/localtime"; status=0
out=$(./flip-nitz --apply --root "$d" --rtc /dev/null --mcc 311 "26/11/16,20:04:05-20,0" 2>"$d/err") || status=$?
[ "$status" = 1 ] && [ "$out" = "time=1794859445 zone=America/New_York clock=kept tz=set rtc=failed" ] || { echo "rtc failure: $status $out"; exit 1; }
grep -q '^flip-nitz: /dev/null: ' "$d/err" || { echo "rtc error not reported"; exit 1; }
[ "$(readlink "$d/etc/localtime")" = /usr/share/zoneinfo/America/New_York ] || { echo "zone lost when the rtc failed"; exit 1; }
grep -q '^[0-9]* clock=kept$' "$d/run/flip/nitz-outcome" || { echo "outcome not recorded"; exit 1; }   # what the clock did
mkdir -p "$d/o/etc"; ./flip-nitz --apply --root "$d/o" --mcc 425 >/dev/null                            # country only: no time,
[ ! -e "$d/o/run/flip/nitz-outcome" ] || { echo "outcome recorded without a time"; exit 1; }             # nothing to say
out=$(./flip-nitz --apply --root "$d" --rtc "$d/must-not-be-opened" --mcc 425)                       # country only: no time
[ "$out" = "time=- zone=Asia/Jerusalem clock=kept tz=set rtc=-" ] || { echo "rtc country-only: $out"; exit 1; }
out=$(./flip-nitz --apply --root "$d" --rtc "$d/must-not-be-opened" --mcc 425 "26/11/16,20:04:05+00,0")  # bogus UTC signal
[ "${out##* }" = "rtc=-" ] || { echo "rtc bogus: $out"; exit 1; }
out=$(./flip-nitz --root "$d" --rtc "$d/must-not-be-opened" --mcc 311 "26/11/16,20:04:05-20,0")      # dry run
[ "${out##* }" = "rtc=-" ] || { echo "rtc dry run: $out"; exit 1; }
./flip-nitz --apply --root "$d" --rtc /dev/null --age-ms 86400001 "26/11/16,20:04:05-20,0" 2>/dev/null && exit 1   # stale (over a day)
out=$(./flip-nitz --apply --root "$d" --mcc 311 "26/11/16,20:04:05-20,0")                             # default RTC not used under --root
[ "${out##* }" = "rtc=-" ] || { echo "rtc under --root: $out"; exit 1; }
./flip-nitz --root "$d" 2>/dev/null && exit 1; ./flip-nitz --root "$d" --mcc 1 2>/dev/null && exit 1
./flip-nitz --mcc 999 2>/dev/null && exit 1; ./flip-nitz "garbage" 2>/dev/null && exit 1
# The link can already be right after an interrupted update; repair its missing/stale metadata.
rm "$d/etc/timezone"
out=$(./flip-nitz --apply --root "$d" --mcc 425)
[ "$(cat "$d/etc/timezone")" = Asia/Jerusalem ] || { echo "missing zone metadata not repaired"; exit 1; }
echo stale > "$d/etc/timezone"
out=$(./flip-nitz --apply --root "$d" --mcc 425)
[ "$(cat "$d/etc/timezone")" = Asia/Jerusalem ] || { echo "stale zone metadata not repaired"; exit 1; }
# Publishing the descriptive file can fail even with an already correct link.
rm "$d/etc/timezone";mkdir "$d/etc/timezone"
if out=$(./flip-nitz --apply --root "$d" --mcc 425 2>"$d/metadata-error");then echo "zone metadata failure was ignored";exit 1;fi
case "$out" in *tz=failed*) ;; *) echo "zone metadata error absent: $out";exit 1;;esac
rmdir "$d/etc/timezone"
# A failed zone publish is a failure, not a successful "kept" result.
mkdir "$d/missing-etc"
if out=$(./flip-nitz --apply --root "$d/missing-etc" --mcc 425 2>"$d/zone-error"); then echo "zone write failure was ignored"; exit 1; fi
case "$out" in *tz=failed*) ;; *) echo "zone error missing from result: $out"; exit 1;; esac
grep -q 'time zone:' "$d/zone-error"
# Settings > Date & time. Fresh fixture root; the clock and /dev/rtc0 are never touched under --root.
s=$(mktemp -d); mkdir -p "$s/etc/flip"; ln -s /usr/share/zoneinfo/America/New_York "$s/etc/localtime"
sig="26/11/16,20:04:05-20,0"
# Automatic time zone off: the zone is decided but not applied; the signal is kept with its arrival time.
echo 0 > "$s/etc/flip/auto_time_zone"
out=$(./flip-nitz --apply --root "$s" --boot-ms 100000 --age-ms 5000 --mcc 425) || { echo "switches/record: exit $?"; exit 1; }
[ "$out" = "time=- zone=Asia/Jerusalem clock=kept tz=off rtc=-" ] || { echo "auto zone off: $out"; exit 1; }
[ "$(readlink "$s/etc/localtime")" = /usr/share/zoneinfo/America/New_York ] || { echo "zone applied while off"; exit 1; }
[ "$(cat "$s/run/flip/nitz-last")" = "95000 425 -" ] || { echo "country not kept: $(cat "$s/run/flip/nitz-last")"; exit 1; }
# Automatic date & time off: neither clock is touched; the RTC named here would fail if opened (control below).
echo 0 > "$s/etc/flip/auto_time"
out=$(./flip-nitz --apply --root "$s" --rtc /dev/null --boot-ms 100000 --mcc 311 "$sig")
[ "$out" = "time=1794859445 zone=America/New_York clock=off tz=off rtc=-" ] || { echo "auto time off: $out"; exit 1; }
[ "$(cat "$s/run/flip/nitz-last")" = "100000 311 $sig" ] || { echo "signal not kept"; exit 1; }
# Turned on again: the kept signal is applied at once, with its real age (60 s later on the boot clock).
echo 1 > "$s/etc/flip/auto_time_zone"; ln -sfn /usr/share/zoneinfo/Etc/UTC "$s/etc/localtime"
out=$(./flip-nitz --apply --replay --root "$s" --boot-ms 160000)
[ "$out" = "time=1794859505 zone=America/New_York clock=off tz=set rtc=-" ] || { echo "replay zone: $out"; exit 1; }
[ "$(readlink "$s/etc/localtime")" = /usr/share/zoneinfo/America/New_York ] || { echo "replay did not apply the zone"; exit 1; }
echo 1 > "$s/etc/flip/auto_time"; status=0
out=$(./flip-nitz --apply --replay --root "$s" --rtc /dev/null --boot-ms 160000 2>/dev/null) || status=$?
[ "$status" = 1 ] && [ "$out" = "time=1794859505 zone=America/New_York clock=kept tz=kept rtc=failed" ] || { echo "replay time (control: RTC used when on): $status $out"; exit 1; }
[ "$(cat "$s/run/flip/nitz-last")" = "100000 311 $sig" ] || { echo "replay rewrote the record"; exit 1; }
# Two hours later (network time comes only at registration): still the time, as stock (24 h, not 1 h; handset 2026-11-18).
status=0; out=$(./flip-nitz --apply --replay --root "$s" --rtc /dev/null --boot-ms 7300000 2>/dev/null) || status=$?
[ "$status" = 1 ] && [ "$out" = "time=1794866645 zone=America/New_York clock=kept tz=kept rtc=failed" ] || { echo "replay after two hours: $status $out"; exit 1; }
out=$(./flip-nitz --apply --replay --root "$s" --rtc "$s/must-not-be-opened" --boot-ms 86500001)   # over a day: country only
[ "$out" = "time=- zone=- clock=kept tz=kept rtc=-" ] || { echo "stale replay: $out"; exit 1; }
rm "$s/run/flip/nitz-last"
out=$(./flip-nitz --apply --replay --root "$s"); [ "$out" = "time=- zone=- clock=kept tz=kept rtc=-" ] || { echo "replay, nothing kept: $out"; exit 1; }
./flip-nitz --replay --root "$s" 2>/dev/null && { echo "replay without --apply accepted"; exit 1; }
./flip-nitz --apply --replay --mcc 311 --root "$s" 2>/dev/null && { echo "replay with a signal accepted"; exit 1; }
./flip-nitz --apply --boot-ms 5 --mcc 425 2>/dev/null && { echo "--boot-ms outside a fixture accepted"; exit 1; }
# Manual zone: refused while automatic; only real tz database files; atomic like the network path.
./flip-nitz --root "$s" --set-zone Asia/Tokyo 2>"$s/err" && { echo "zone set while automatic"; exit 1; }
grep -q 'automatic time zone is on' "$s/err" || { echo "refusal not said"; exit 1; }
echo 0 > "$s/etc/flip/auto_time_zone"
out=$(./flip-nitz --root "$s" --set-zone Asia/Tokyo); [ "$out" = "time=- zone=Asia/Tokyo clock=kept tz=set rtc=-" ] || { echo "set zone: $out"; exit 1; }
[ "$(readlink "$s/etc/localtime")" = /usr/share/zoneinfo/Asia/Tokyo ] && [ "$(cat "$s/etc/timezone")" = Asia/Tokyo ] || { echo "zone files"; exit 1; }
out=$(./flip-nitz --root "$s" --set-zone Asia/Tokyo); [ "${out#*tz=}" = "kept rtc=-" ] || { echo "same zone: $out"; exit 1; }
for bad in America leapseconds ../../etc/passwd Nowhere/City "" /etc/passwd "Asia/Tokyo extra"; do
	./flip-nitz --root "$s" --set-zone "$bad" 2>/dev/null && { echo "bad zone accepted: $bad"; exit 1; }
done
[ "$(readlink "$s/etc/localtime")" = /usr/share/zoneinfo/Asia/Tokyo ] || { echo "bad zone changed the link"; exit 1; }
# Manual date and time: refused while automatic; invalid days refused; local time in the zone in use.
./flip-nitz --root "$s" --set-time "2026-11-18 09:30:00" 2>"$s/err" && { echo "time set while automatic"; exit 1; }
grep -q 'automatic date & time is on' "$s/err" || { echo "refusal not said"; exit 1; }
echo 0 > "$s/etc/flip/auto_time"; ln -sfn /usr/share/zoneinfo/America/New_York "$s/etc/localtime"
out=$(./flip-nitz --root "$s" --set-time "2026-11-18 09:30:00")
[ "$out" = "time=1795012200 zone=- clock=kept tz=kept rtc=-" ] || { echo "set time: $out"; exit 1; }      # 14:30 UTC
out=$(./flip-nitz --root "$s" --set-time "2026-07-01 09:30:00"); [ "${out%% *}" = "time=1782912600" ] || { echo "DST: $out"; exit 1; }
out=$(./flip-nitz --root "$s" --set-time "2026-03-08 02:30:00"); [ "${out%% *}" = "time=1772955000" ] || { echo "skipped hour: $out"; exit 1; }  # 03:30 EDT
TZ=Asia/Tokyo ./flip-nitz --root "$s" --set-time "2026-11-18 09:30:00" | grep -q '^time=1795012200 ' || { echo "caller TZ leaked"; exit 1; }
for bad in "2026-02-29 10:00:00" "2026-02-30 10:00:00" "2026-04-31 10:00:00" "2038-01-19 03:14:08" "2006-12-31 23:59:59" "2026-11-18 25:00:00" "now"; do
	./flip-nitz --root "$s" --set-time "$bad" 2>/dev/null && { echo "invalid date accepted: $bad"; exit 1; }
done
./flip-nitz --apply --root "$s" --set-time "2026-11-18 09:30:00" 2>/dev/null && { echo "set-time with --apply accepted"; exit 1; }
./flip-nitz --root "$s" --set-time "2026-11-18 09:30:00" --set-zone Asia/Tokyo 2>/dev/null && { echo "two sets accepted"; exit 1; }
# A failed RTC write is a failure, said, and nothing else is set (a file is not an RTC: the read is refused).
status=0; out=$(./flip-nitz --root "$s" --rtc /dev/null --set-time "2026-11-18 09:30:00" 2>"$s/err") || status=$?
[ "$status" = 1 ] && [ "$out" = "time=1795012200 zone=- clock=kept tz=kept rtc=failed" ] || { echo "rtc failure: $status $out"; exit 1; }
grep -q '^flip-nitz: /dev/null: ' "$s/err" || { echo "rtc failure not said"; exit 1; }
rm -rf "$s"
echo "tool ok"

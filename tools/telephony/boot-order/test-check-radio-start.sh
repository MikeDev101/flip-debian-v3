#!/bin/sh
# check-radio-start.sh against a simulated phone (stub status tool, property and event files). Host only.
#   tools/telephony/boot-order/test-check-radio-start.sh
here=$(cd "$(dirname "$0")" && pwd)
d=$(mktemp -d); trap 'rm -rf "$d"' EXIT
checks=0; failed=0
ok() { checks=$((checks + 1)); }
bad() { checks=$((checks + 1)); failed=$((failed + 1)); echo "FAILED: $*"; }
expect() { case "$out" in *"$1"*) ok ;; *) bad "missing [$1] in: $(printf '%s' "$out" | grep -i "${2:-.}" | head -3)" ;; esac; }
refuse() { case "$out" in *"$1"*) bad "unexpected [$1]" ;; *) ok ;; esac; }
cat > "$d/at" <<'STUB'
#!/bin/sh
case "$1" in
'AT+FLIPECC=911') printf '{"number":"911","radio_count":%s}\nOK\n' "${STUB_ECC:-6}" ;;
AT+FLIPCBSTATE) echo '{"generation":3,"applied":3}' ;;
'AT+CEREG?') printf '+CEREG: 3,1,"5103","013DE502",7\nOK\n' ;;
'AT+CIREG?') printf '+CIREG: 1,1\nOK\n' ;;
*) echo OK ;;
esac
STUB
chmod +x "$d/at"
printf 'vendor.sms.md.ready=1\n' > "$d/props"
mkdir -p "$d/proc/101" "$d/proc/102" "$d/proc/self"; echo flip-rild > "$d/proc/101/comm"; echo sh > "$d/proc/102/comm"
run() { out=$(FLIP_PROC="$d/proc" FLIP_AT="$d/at" FLIP_ANDROID_PROPS="$d/props" FLIP_MODEM_EVENTS="$d/events" sh "$here/check-radio-start.sh" "$@" 2>&1); rc=$?; }

# 1. No raw registration lines in the log: say so; never report a measured zero.
printf '1794859400 +FLIPRADIO: stock backend ready\n1794859401 +FLIPDEVICE: slot=4 value=1 error=0\n' > "$d/events"
run
expect 'registrations                not observed' registrations
refuse '0 LTE registration'
# 2. Indications: +CEREG: <stat>[,"tac","ci",act]. Searching (2), home (1), lost (0), searching, home again = 2 episodes.
printf '%s\n' '1 +CEREG: 2' '2 +CEREG: 1,"5103","013DE502",7' '3 +CEREG: 1,"5103","013DE503",7' '4 +CEREG: 0' '5 +CEREG: 2' '6 +CEREG: 5,"5103","013DE502",7' > "$d/events"
run; expect '2 LTE registration episode(s) in 6 raw +CEREG line(s)' registrations
# 3. Query replies: +CEREG: <n>,<stat>[,...]: the mode digit is not the state (n=1 must not count, n=3,stat=1 must).
printf '%s\n' '1 +CEREG: 1,2' '2 +CEREG: 3,1,"5103","013DE502",7' '3 +CEREG: 3,1,"5103","013DE502",7' > "$d/events"
run; expect '1 LTE registration episode(s) in 3 raw +CEREG line(s)' registrations
printf '%s\n' '1 +CEREG: 1,0' '2 +CEREG: 1,2' '3 +CEREG: 5,0' > "$d/events"          # n=1 or n=5 with state 0/2: none
run; expect '0 LTE registration episode(s) in 3 raw +CEREG line(s)' registrations
# 4. Mixed shapes in one boot, one clean registration.
printf '%s\n' '1 +CEREG: 2' '2 +CEREG: 3,2' '3 +CEREG: 1,"5103","013DE502",7' '4 +CEREG: 3,1,"5103","013DE502",7' > "$d/events"
run; expect '1 LTE registration episode(s) in 4 raw +CEREG line(s)' registrations
# 5. Unreadable log.
rm -f "$d/events"; run; expect 'registrations                not observed: event log not readable' registrations
: > "$d/events"

# 6. Emergency list: not judged without an expectation, whatever the carrier's count is.
for n in 4 5 6 9; do STUB_ECC=$n; export STUB_ECC; run; expect "INFO  emergency-list               radio_count=$n (not judged" emergency; refuse 'FAIL  emergency-list'; done
STUB_ECC=6; run --expect-emergency 6; expect 'PASS  emergency-list               radio_count=6 as expected' emergency; base=$rc
[ "$rc" = 0 ] && ok || bad "exit status $rc with every check passing: $(printf '%s' "$out" | grep FAIL)"
STUB_ECC=4; run --expect-emergency 6; expect 'FAIL  emergency-list               radio_count=4, expected 6' emergency; [ "$rc" = $((base + 1)) ] && ok || bad "exit status $rc, want $((base + 1))"
STUB_ECC=4; run; [ "$rc" = "$base" ] && ok || bad "an unjudged count changed the exit status ($rc vs $base)"
STUB_ECC=4; out=$(FLIP_PROC="$d/proc" FLIP_EXPECT_ECC_COUNT=4 FLIP_AT="$d/at" FLIP_ANDROID_PROPS="$d/props" FLIP_MODEM_EVENTS="$d/events" sh "$here/check-radio-start.sh" 2>&1); expect 'PASS  emergency-list               radio_count=4 as expected' emergency
STUB_ECC=0; run; expect 'FAIL  emergency-list               radio_count=0' emergency
STUB_ECC=6; run --expect-emergency six; [ "$rc" = 64 ] && ok || bad "non-numeric expectation accepted (rc $rc)"
run --bogus; [ "$rc" = 64 ] && ok || bad "unknown option accepted (rc $rc)"
unset STUB_ECC
# 7. Processes are read from /proc itself: found, not found, similar names, and no reliance on pgrep.
run; expect 'PASS  backend' backend; expect 'bootstrap-frontend           not running' bootstrap
echo flip-modemd > "$d/proc/102/comm"; run; expect 'bootstrap-frontend           flip-modemd is running' bootstrap
echo flip-rild-old > "$d/proc/101/comm"; run; expect 'FAIL  backend' backend
out=$(FLIP_PROC="$d/absent" FLIP_AT="$d/at" FLIP_ANDROID_PROPS="$d/props" FLIP_MODEM_EVENTS="$d/events" sh "$here/check-radio-start.sh" 2>&1); expect 'FAIL  backend' backend
echo "$((checks - failed))/$checks checks passed"
[ "$failed" = 0 ]

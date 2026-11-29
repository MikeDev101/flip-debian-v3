#!/bin/sh
# Read-only acceptance check for the radio start-up (run ON THE PHONE after a cold boot, as root).
# Sends only status queries; never dials, never changes modem state. Subscriber identities are not printed.
#
#   check-radio-start.sh [--expect-emergency N]
#       one line per check, PASS/FAIL/INFO; exit status = number of FAILs.
#       --expect-emergency N (or FLIP_EXPECT_ECC_COUNT=N): the emergency list must hold exactly N numbers. That
#       figure belongs to one SIM/operator (6 for the US Mobile/Verizon card used in development); without it
#       the count is only reported, because another carrier's correct list can be shorter or longer.
#
# What it proves (docs/telephony/P-ril-takeover-order.md, Q-ril-first-boot-order.md):
#   the stock RIL saw the SIM's one-time signals (card type -> full emergency list; SMS ready -> alert channels),
#   registration and IMS are up, and how many times the phone registered during this boot.
set -u
AT=${FLIP_AT:-flip-modem at}
PROPS=${FLIP_ANDROID_PROPS:-/run/android-props}
EVENTS=${FLIP_MODEM_EVENTS:-/run/flip-modem.events}
expect_ecc=${FLIP_EXPECT_ECC_COUNT:-}
while [ $# -gt 0 ]; do
	case "$1" in
	--expect-emergency) [ $# -ge 2 ] || { echo "usage: $0 [--expect-emergency N]" >&2; exit 64; }; expect_ecc=$2; shift 2 ;;
	*) echo "usage: $0 [--expect-emergency N]" >&2; exit 64 ;;
	esac
done
case "$expect_ecc" in ''|*[!0-9]*) [ -z "$expect_ecc" ] || { echo "expected emergency count must be a number" >&2; exit 64; } ;; esac
fails=0
say() { printf '%-5s %-28s %s\n' "$1" "$2" "$3"; [ "$1" = FAIL ] && fails=$((fails + 1)); return 0; }
at() { $AT "$1" 2>/dev/null | tr -d '\r'; }
prop() { sed -n "s/^$1=//p" "$PROPS" 2>/dev/null | tail -1; }

# Is a process with this exact name running? Read from /proc directly: a missing pgrep must never read as
# "not running". FLIP_PROC points at a fixture directory in the tests.
PROC=${FLIP_PROC:-/proc}
running() {
	for comm in "$PROC"/[0-9]*/comm; do
		[ -r "$comm" ] || continue
		read -r name < "$comm" 2>/dev/null || continue
		[ "$name" = "$1" ] && return 0
	done
	return 1
}
[ -r "$PROC/self/comm" ] || [ -n "${FLIP_PROC:-}" ] || { echo "CANNOT CHECK: $PROC is not readable"; exit 99; }
running flip-rild && say PASS backend "stock RIL adapter running" || say FAIL backend "flip-rild is not running"
running flip-modemd && say INFO bootstrap-frontend "flip-modemd is running (bootstrap order or fallback)" \
	|| say INFO bootstrap-frontend "not running"
[ -e /etc/flip/radio-ril-first ] && say INFO order "stock-first switch present" || say INFO order "bootstrap order (no switch file)"

ready=$(prop vendor.sms.md.ready)
[ "$ready" = 1 ] && say PASS sms-ready "vendor.sms.md.ready=1 (RIL heard +EIND: 1)" \
	|| say FAIL sms-ready "vendor.sms.md.ready=${ready:-unset}: SMS-domain requests stay parked"

ecc=$(at 'AT+FLIPECC=911')
count=$(printf '%s' "$ecc" | sed -n 's/.*"radio_count":\([0-9]*\).*/\1/p' | head -1)
if [ -z "${count:-}" ]; then say FAIL emergency-list "no answer to the status query"
elif [ "$count" -eq 0 ]; then say FAIL emergency-list "radio_count=0: the RIL holds no emergency numbers"
elif [ -z "$expect_ecc" ]; then say INFO emergency-list "radio_count=$count (not judged: pass --expect-emergency N for this SIM's known figure)"
elif [ "$count" -eq "$expect_ecc" ]; then say PASS emergency-list "radio_count=$count as expected for this SIM"
else say FAIL emergency-list "radio_count=$count, expected $expect_ecc for this SIM (fewer usually means the RIL never saw the card type)"; fi

cb=$(at 'AT+FLIPCBSTATE' | head -1)
generation=$(printf '%s' "$cb" | sed -n 's/.*"generation":\([0-9]*\).*/\1/p')
applied=$(printf '%s' "$cb" | sed -n 's/.*"applied":\([0-9]*\).*/\1/p')
if [ -n "$generation" ] && [ "$generation" = "$applied" ]; then say PASS alert-channels "applied generation $applied"
else say FAIL alert-channels "generation=${generation:-?} applied=${applied:-?}"; fi
enabled=$(at 'AT+ECSCBCFG?' | sed -n 's/^+ECSCBCFG: *//p' | head -1 | cut -c1-70)
say INFO alert-channels-modem "${enabled:-no answer}"

reg=$(at 'AT+CEREG?' | sed -n 's/^+CEREG: *[0-9]*,\([0-9]*\).*/\1/p' | head -1)
case "${reg:-}" in 1|5) say PASS lte-registration "state $reg" ;; *) say FAIL lte-registration "state ${reg:-unknown} (1 home, 5 roaming)" ;; esac
ims=$(at 'AT+CIREG?' | sed -n 's/^+CIREG: *[0-9]*,\([0-9]*\).*/\1/p' | head -1)
[ "${ims:-}" = 1 ] && say PASS ims-registration "registered" || say FAIL ims-registration "state ${ims:-unknown}"
say INFO rat "$(at 'AT+ERAT?' | sed -n 's/^+ERAT: *//p' | head -1)"
say INFO selection-mode "$(at 'AT+COPS?' | sed -n 's/^+COPS: *\([0-9]*\).*/mode \1 (0 automatic)/p' | head -1)"
say INFO radio-function "$(at 'AT+EFUN?' | sed -n 's/^+EFUN: *//p' | head -1)"
pins=$(at 'AT+CPIN?' | sed -n 's/^+CPIN: *//p' | head -1)
say INFO sim "${pins:-no answer}"

if [ -r "$EVENTS" ]; then
	# Registration episodes this boot, from raw +CEREG lines only. Two shapes carry the state in different fields:
	#   indication  +CEREG: <stat>[,"<tac>","<ci>",<act>...]      (second field, if any, is a quoted string)
	#   query reply +CEREG: <n>,<stat>[,"<tac>",...]              (second field is a bare number)
	# An episode is a change into state 1 (home) or 5 (roaming). With no such lines nothing was observed, and
	# that is what is reported: never "0 registrations".
	result=$(awk '
		match($0, /\+CEREG: *[0-9]+(,[^,]*)?/) {
			s = substr($0, RSTART, RLENGTH); sub(/^\+CEREG: */, "", s); n = split(s, f, ",")
			stat = (n >= 2 && f[2] ~ /^ *[0-9]+ *$/) ? f[2] + 0 : f[1] + 0
			lines++; now = (stat == 1 || stat == 5); if (now && !was) episodes++; was = now
		}
		END { print lines + 0, episodes + 0 }' "$EVENTS")
	lines=${result% *}; episodes=${result#* }
	if [ "$lines" -eq 0 ]; then say INFO registrations "not observed: the event log holds no raw +CEREG lines (the adapter does not log them)"
	else say INFO registrations "$episodes LTE registration episode(s) in $lines raw +CEREG line(s) this boot (stock-first order should give 1)"; fi
	say INFO backend-starts "$(grep -c 'stock backend ready' "$EVENTS")"
else
	say INFO registrations "not observed: event log not readable"
fi
up=$(cut -d. -f1 /proc/uptime)
say INFO uptime "${up}s"
echo "$fails check(s) failed"
exit "$fails"

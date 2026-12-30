#!/usr/bin/env bash
# Host test of vortex-ims-link with made-up commands in a temporary folder: what it does to the link, the guard and the
# modem for the reports the modem sends, and what it refuses. Addresses are documentation ones (RFC 3849, 5737).
# Not covered: the kernel's router advertisement and the modem itself (needs the phone).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
script=$here/../rootfs/overlay/usr/local/lib/vortex-modem/vortex-ims-link
work=$(mktemp -d); trap 'rm -rf "${work:?}"' EXIT
fails=0
check() { if [ "$2" = "$3" ]; then echo "ok    $1"; else echo "FAIL  $1: got '$2', expected '$3'"; fails=$((fails + 1)); fi; }

setup() {	# setup [global]: the global address appears when the link-local one is added (router advertisement)
	rm -rf "$work/r" "$work/bin"; mkdir -p "$work/r/sys/class/net/wwan0-1" "$work/r/sys/class/net/wwan0" "$work/bin" \
		"$work/r/proc/sys/net/ipv6/conf/wwan0-1"
	echo 1 >"$work/r/proc/sys/net/ipv6/conf/wwan0-1/disable_ipv6"	# as mobile data leaves the link it used
	: >"$work/ip.log"; : >"$work/at.log"
	cat >"$work/bin/ip" <<-E
	#!/bin/sh
	echo "\$*" >>"$work/ip.log"
	case "\$*" in
	"-6 addr replace fe80::"*) [ "${1:-}" = global ] && : >"$work/global" ;;
	"-6 -o addr show dev wwan0-1 scope global") [ -e "$work/global" ] && echo "5: wwan0-1    inet6 2001:db8:1::2/64 scope global dynamic" ;;
	esac
	exit 0
	E
	cat >"$work/bin/flip-modemd" <<-E
	#!/bin/sh
	cat >>"$work/at.log"; echo OK
	E
	cat >"$work/bin/sleep" <<-'E'
	#!/bin/sh
	E
	chmod +x "$work/bin"/*; rm -f "$work/global"
}
run() {	# the script's own PATH replaced by the made-up commands first
	rc=0
	VORTEX_ROOT=$work/r VORTEX_IMS_RA_WAIT_S=3 PATH="$work/bin:/usr/bin:/bin" \
		bash <(sed 's#^export PATH=.*#:#' "$script") "$@" >"$work/out" 2>&1 || rc=$?
}
ll="FE:80:00:00:00:00:00:00:00:00:00:00:00:00:00:01"
echo "--- IPv6 only (address type 2)"
setup global; run up 201 2 ", $ll"
check "succeeds" "$rc" 0
check "IPv6 switched back on" "$(cat "$work/r/proc/sys/net/ipv6/conf/wwan0-1/disable_ipv6")" 0
check "link up, link-local added" "$(grep -cE '^(link set wwan0-1 up|-6 addr replace fe80::1/64 dev wwan0-1)$' "$work/ip.log")" 2
check "guard lifted on that link only" "$(grep -cE '^-[46] rule del pref 1 iif wwan0-1 ipproto (tcp|udp) dport 1-32767 blackhole$' "$work/ip.log")" 4
check "the modem told, in its byte form" "$(cat "$work/at.log")" 'AT+EIF=201, "ipupdate", 2, "20:01:0D:B8:00:01:00:00:00:00:00:00:00:00:00:02"'
check "no IPv4 address" "$(grep -c '^addr replace' "$work/ip.log" || true)" 0
check "no address in its log" "$(grep -cE '2001|fe80|192\.0' "$work/out" || true)" 0
check "remembered" "$(cat "$work/r/run/vortex-modem/ims-link")" "201 wwan0-1"

echo "--- down"
run down 300
check "another interface: nothing" "$(grep -c . "$work/ip.log")" 7
run down 201
check "its own: addresses flushed, link down, guard back" "$(tail -n 6 "$work/ip.log" | tr '\n' ';')" \
	"addr flush dev wwan0-1;link set wwan0-1 down;-4 rule add pref 1 iif wwan0-1 ipproto tcp dport 1-32767 blackhole;-4 rule add pref 1 iif wwan0-1 ipproto udp dport 1-32767 blackhole;-6 rule add pref 1 iif wwan0-1 ipproto tcp dport 1-32767 blackhole;-6 rule add pref 1 iif wwan0-1 ipproto udp dport 1-32767 blackhole;"
check "forgotten" "$([ -e "$work/r/run/vortex-modem/ims-link" ] && echo there || echo gone)" gone

echo "--- IPv4 and IPv6 (address type 3, as the network gave it on the phone)"
setup global; run up 301 3 ", 192.0.2.9, $ll, 1"
check "succeeds" "$rc" 0
check "IPv4 address too" "$(grep -c '^addr replace 192.0.2.9/32 dev wwan0-1$' "$work/ip.log")" 1
check "the modem told" "$(grep -c ipupdate "$work/at.log")" 1

echo "--- refused"
setup; run up 201 2 ""
check "no link-local in the report" "$rc" 1
check "nothing touched" "$(grep -c . "$work/ip.log" || true)" 0
setup; run up 201 3 ", $ll"
check "type 3 without IPv4" "$rc" 1
setup; run up 202 2 ", $ll"
check "a link that does not exist" "$rc" 1
setup; run up 201 2 ", FE:80:\$(touch $work/ran):00"
check "never run as shell" "$([ -e "$work/ran" ] && echo ran || echo "$rc")" 1
setup; run up 201 2 ", $ll"
check "no router advertisement: fails" "$rc" 1
check "the modem not told" "$(grep -c . "$work/at.log" || true)" 0
check "says why" "$(grep -c 'no global IPv6 address' "$work/out")" 1
setup global; rm -r "$work/r/proc/sys/net/ipv6/conf/wwan0-1"; run up 201 2 ", $ll"
check "IPv6 cannot be switched on: fails" "$rc" 1
check "says why" "$(grep -c 'IPv6 not switched on' "$work/out")" 1
check "link left alone" "$(grep -c 'link set' "$work/ip.log" || true)" 0
setup; run bogus
check "usage" "$rc" 2

[ "$fails" = 0 ] && echo "all passed" || { echo "$fails FAILED"; exit 1; }

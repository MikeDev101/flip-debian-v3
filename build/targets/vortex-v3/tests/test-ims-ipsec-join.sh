#!/usr/bin/env bash
# Host test of ipsec-join.c (SIP's IPsec policies put inside Wi-Fi calling's tunnel) against the kernel's own XFRM, in a
# network namespace of its own (unshare -rn; documentation addresses only): SIP policies made before the watch starts
# and after, in each direction; a policy outside the tunnel's addresses, one with two templates and a tunnel-mode one
# left as they are; a SIP policy made before the tunnel's own, joined when it appears; the join in place (the policy's
# own selector deletes it, no copy left); when the tunnel's policies go, the SIP ones get their own template back; a new
# tunnel, or one changed in place, takes them over.
# Not covered: volte_stack's real policies and packets through the tunnel (on the phone).
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=$(mktemp -d); trap 'rm -rf "${work:?}"' EXIT
cat >"$work/main.c" <<'E'
#include "ipsec-join.h"
int main(void) { ipsec_join(); return 1; }
E
cc -O2 -Wall -Wextra -Werror -I"$here/../ims" -o "$work/join" "$work/main.c" "$here/../ims/ipsec-join.c"
unshare -rn bash -s "$work" <<'E'
set -uo pipefail
work=$1 fails=0
check() { if [ "$2" = "$3" ]; then echo "ok    $1"; else echo "FAIL  $1: got '$2', expected '$3'"; fails=$((fails + 1)); fi; }
# tmpls SELECTOR DIR: the number of templates of that policy, and the mode of the last one
tmpls() { ip xfrm policy get $1 dir "$2" 2>/dev/null | awk '/tmpl/{n++} /mode/{m=$NF} END{print n+0, m}'; }
sip() {	# sip add|delete PORT_HERE PORT_THERE [LOCAL]: SIP's policies of one flow, as volte_stack makes them
	local local=${4:-2001:db8:1::10} far=2001:db8:2::1 r
	ip xfrm policy "$1" src $local dst $far proto udp sport "$2" dport "$3" dir out priority 1000 \
		${5:-tmpl proto esp reqid 2 mode transport}
	for r in in fwd; do
		ip xfrm policy "$1" src $far dst $local proto udp sport "$3" dport "$2" dir $r priority 1000 \
			tmpl proto esp reqid 0 mode transport
	done
}
sip_del() {
	local local=${3:-2001:db8:1::10} far=2001:db8:2::1 r
	ip xfrm policy delete src $local dst $far proto udp sport "$1" dport "$2" dir out
	for r in in fwd; do ip xfrm policy delete src $far dst $local proto udp sport "$2" dport "$1" dir $r; done
}
tunnel() {	# tunnel [GATEWAY [add|update]]: the tunnel's policies, as charon makes them
	local gw=${1:-198.51.100.1} verb=${2:-add} r
	ip xfrm policy "$verb" src 2001:db8:1::/64 dst ::/0 dir out priority 1795 \
		tmpl src 192.0.2.1 dst "$gw" proto esp reqid 1 mode tunnel
	for r in in fwd; do
		ip xfrm policy "$verb" src ::/0 dst 2001:db8:1::/64 dir $r priority 1795 \
			tmpl src "$gw" dst 192.0.2.1 proto esp reqid 1 mode tunnel
	done
}
tunnel_del() {
	ip xfrm policy delete src 2001:db8:1::/64 dst ::/0 dir out
	for r in in fwd; do ip xfrm policy delete src ::/0 dst 2001:db8:1::/64 dir $r; done
}
gateway() { ip xfrm policy get $1 dir "$2" 2>/dev/null | grep -c "$3"; }
out_sel() { echo "src ${3:-2001:db8:1::10} dst 2001:db8:2::1 proto udp sport $1 dport $2"; }
in_sel() { echo "src 2001:db8:2::1 dst ${3:-2001:db8:1::10} proto udp sport $2 dport $1"; }

# made before the tunnel and the watch
sip add 5060 5062
tunnel
sip add 5070 5072
"$work/join" >"$work/log" 2>&1 & pid=$!
sleep 0.5
check "made before the watch: out" "$(tmpls "$(out_sel 5070 5072)" out)" "2 tunnel"
check "made before the watch: in" "$(tmpls "$(in_sel 5070 5072)" in)" "2 tunnel"
check "made before the watch: fwd" "$(tmpls "$(in_sel 5070 5072)" fwd)" "2 tunnel"
check "made before the tunnel's: out" "$(tmpls "$(out_sel 5060 5062)" out)" "2 tunnel"
sip add 5080 5082
sip add 5090 5092 2001:db8:9::10                  # outside the tunnel's addresses
sip add 5100 5102 2001:db8:1::10 "tmpl proto esp reqid 2 mode transport tmpl src 192.0.2.1 dst 198.51.100.1 proto esp reqid 1 mode tunnel"
sleep 0.5
check "made while watched: out" "$(tmpls "$(out_sel 5080 5082)" out)" "2 tunnel"
check "made while watched: in" "$(tmpls "$(in_sel 5080 5082)" in)" "2 tunnel"
check "outside the tunnel: left" "$(tmpls "$(out_sel 5090 5092 2001:db8:9::10)" out)" "1 transport"
check "two templates already: left" "$(tmpls "$(out_sel 5100 5102)" out)" "2 tunnel"
check "the tunnel's own: left" "$(ip xfrm policy get src 2001:db8:1::/64 dst ::/0 dir out | grep -c tmpl)" "1"
check "joined in place: one policy per flow and direction" "$(ip xfrm policy | grep -c 'sport 5080 dport 5082')" "1"
sip_del 5080 5082
check "deleted by its own selector" "$(ip xfrm policy | grep -c 'sport 5080\|dport 5080')" "0"
# the tunnel again (a new attach): a SIP policy made between is joined when it appears
ip xfrm policy deleteall dir out; ip xfrm policy deleteall dir in; ip xfrm policy deleteall dir fwd
sleep 0.2
sip add 5110 5112
sleep 0.3
check "no tunnel: left" "$(tmpls "$(out_sel 5110 5112)" out)" "1 transport"
tunnel
sleep 0.5
check "the tunnel's after: joined" "$(tmpls "$(out_sel 5110 5112)" out)" "2 tunnel"
check "the tunnel's after: in" "$(tmpls "$(in_sel 5110 5112)" in)" "2 tunnel"
# the tunnel gone (a move to the mobile network, Wi-Fi lost): SIP's own template back, in each direction
tunnel_del
sleep 0.5
check "the tunnel gone: out back to its own" "$(tmpls "$(out_sel 5110 5112)" out)" "1 transport"
check "the tunnel gone: in back to its own" "$(tmpls "$(in_sel 5110 5112)" in)" "1 transport"
check "the tunnel gone: fwd back to its own" "$(tmpls "$(in_sel 5110 5112)" fwd)" "1 transport"
check "the tunnel gone: still one policy per flow" "$(ip xfrm policy | grep -c 'sport 5110 dport 5112')" "1"
# a new tunnel to another gateway takes them over; one changed in place is followed
tunnel 203.0.113.1
sleep 0.5
check "a new tunnel: joined" "$(tmpls "$(out_sel 5110 5112)" out)" "2 tunnel"
check "a new tunnel: its gateway" "$(gateway "$(out_sel 5110 5112)" out 203.0.113.1)" "1"
tunnel 203.0.113.9 update
sleep 0.5
check "the tunnel changed: followed (out)" "$(gateway "$(out_sel 5110 5112)" out 203.0.113.9)" "1"
check "the tunnel changed: followed (in)" "$(gateway "$(in_sel 5110 5112)" in 203.0.113.9)" "1"
check "the tunnel changed: two templates" "$(tmpls "$(in_sel 5110 5112)" in)" "2 tunnel"
kill $pid
check "log: no addresses" "$(grep -c -E '2001|192\.0|198\.51|203\.0' "$work/log")" "0"
check "log: no refusals" "$(grep -c refused "$work/log")" "0"
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
E

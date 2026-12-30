#!/bin/bash
# /etc/nftables.conf with real packets, no root needed: a device on ap0 and one on the network side, each in a network
# namespace of its own, and the phone's rules between them. Needs nft, tcpdump, curl, and user namespaces.
set -eu
RULES=$(cd "$(dirname "$0")/../rootfs/overlay/etc" && pwd)/nftables.conf
[ "${1:-}" = inside ] || exec unshare -Urnmp --fork --kill-child --propagation private bash "$0" inside
mount -t proc proc /proc; mount -t tmpfs run /run; mkdir /run/netns
ip link set lo up
for side in device internet; do ip netns add $side; ip -n $side link set lo up; done
ip link add ap0 type veth peer name eth0 netns device
ip link add wwan0-1 type veth peer name eth0 netns internet
ip addr add 192.168.43.1/24 dev ap0; ip link set ap0 up
ip addr add 10.9.0.1/24 dev wwan0-1; ip link set wwan0-1 up mtu 1400
ip -n device addr add 192.168.43.20/24 dev eth0; ip -n device link set eth0 up; ip -n device route add default via 192.168.43.1
ip -n internet addr add 10.9.0.2/24 dev eth0; ip -n internet link set eth0 up
ip -n internet route add 192.168.43.0/24 via 10.9.0.1
echo 1 >/proc/sys/net/ipv4/ip_forward
serve() { python3 -m http.server --directory /run "$1" >/dev/null 2>&1 & }
serve 22; serve 53
for side in device internet; do ip netns exec $side python3 -m http.server --directory /run 80 >/dev/null 2>&1 & done
sleep 1.5
failed=0
expect() {      # expect yes|no WHAT COMMAND...
	want=$1 what=$2 got=no; shift 2
	timeout 3 "$@" >/dev/null 2>&1 && got=yes
	if [ $got = "$want" ]; then echo "ok    $what: $got"; else echo "FAIL  $what: $got, wanted $want"; failed=1; fi
}
device() { echo ip netns exec device; }
internet() { echo ip netns exec internet; }
expect yes "without the rules a device reaches SSH (the test can fail)" $(device) curl -s http://192.168.43.1:22/
nft -f "$RULES"; nft -f "$RULES"        # loaded twice: a reload replaces, never doubles
[ "$(nft list ruleset | grep -c '^table')" = 1 ] || { echo "FAIL  one table"; failed=1; }
expect yes "device to the internet" $(device) curl -s http://10.9.0.2/
expect no  "device to the phone's SSH" $(device) curl -s http://192.168.43.1:22/
expect no  "device to SSH by the phone's other address" $(device) curl -s http://10.9.0.1:22/
expect yes "device to the phone's DNS" $(device) curl -s http://192.168.43.1:53/
expect yes "device pings the phone" $(device) ping -c1 -W1 192.168.43.1
expect yes "the phone's other interfaces as before" $(internet) curl -s http://10.9.0.1:22/
expect no  "the internet to a device" $(internet) curl -s http://192.168.43.20/
expect yes "the phone to a device" curl -s http://192.168.43.20/
$(internet) tcpdump -Z root -lnni eth0 -c1 'tcp[tcpflags] == tcp-syn' >/run/syn 2>/dev/null & capture=$!
sleep 1; $(device) curl -s http://10.9.0.2/ >/dev/null; sleep 0.5; kill $capture 2>/dev/null || true
if grep -q 'mss 1360' /run/syn; then echo "ok    segments fit the mobile network's 1400 bytes"; else echo "FAIL  segment size: $(cat /run/syn)"; failed=1; fi
nft flush table inet vortex_share; ip link del wwan0-1
exit $failed

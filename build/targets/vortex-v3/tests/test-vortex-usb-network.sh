#!/bin/bash
# flip-usb's network part with Debian's own NetworkManager, dnsmasq and nft, and real packets: the computer is a network
# namespace at the other end of usb0, the internet another one. The gadget program and systemd are stood in for. Needs docker.
set -eu
TARGET=$(cd "$(dirname "$0")/.." && pwd)
IMAGE=${VORTEX_TEST_IMAGE:-vortex-v3-rootfs-test:20261201T000000Z}
[ "${1:-}" = inside ] || exec docker run --rm --privileged -v "$TARGET:/target:ro" "$IMAGE" bash /target/tests/test-vortex-usb-network.sh inside
O=/target/rootfs/overlay
apt-get install -y -qq network-manager dnsmasq-base nftables iproute2 iputils-ping curl busybox python3 dbus >/dev/null 2>&1
cp $O/etc/NetworkManager/conf.d/20-vortex-usb.conf /etc/NetworkManager/conf.d/
mkdir -p /etc/NetworkManager/dnsmasq-shared.d /run/dbus /run/netns /run/state/udc /stub
printf '[main]\nplugins=keyfile\n[device-other]\nmatch-device=except:interface-name:usb0\nmanaged=0\n' > /etc/NetworkManager/conf.d/99-test.conf
cat > /stub/systemctl <<'S'
#!/bin/bash
# start or stop of the DHCP unit: its own command line
[ "$2" = vortex-usb-dhcp.service ] || exit 1
[ ! -e /run/dhcp.pid ] || { kill "$(cat /run/dhcp.pid)" 2>/dev/null; rm /run/dhcp.pid; }
[ "$1" = start ] || exit 0
setsid $(sed -n 's/^ExecStart=//p' /target/rootfs/overlay/etc/systemd/system/vortex-usb-dhcp.service) >/run/dhcp.log 2>&1 9>&- &
echo $! > /run/dhcp.pid
S
# the gadget program: usb0 is there while a switch asks for it, and every change is a new cable
cat > /stub/gadget <<'S'
#!/bin/bash
ip link del usb0 2>/dev/null; : > /run/vortex-usb/new
if [ -e /run/vortex-usb/networking ] || [ -e /run/vortex-usb/tethering ]; then
	ip link add usb0 type veth peer name eth0 netns computer; ip -n computer link set eth0 up; echo network > /run/vortex-usb/new
fi
mv /run/vortex-usb/new /run/vortex-usb/carried
S
chmod +x /stub/*
sed "s#^export PATH=#export PATH=/stub:#" $O/usr/local/sbin/flip-usb > /stub/flip-usb; chmod +x /stub/flip-usb
export VORTEX_USB_RELOAD=/stub/gadget VORTEX_USB_STATE=/run/state/udc; mkdir -p /run/state/udc/x; echo configured > /run/state/udc/x/state
for side in computer internet; do ip netns add $side; ip -n $side link set lo up; done
ip link add up0 type veth peer name eth0 netns internet
ip addr add 10.9.0.1/24 dev up0; ip link set up0 up; ip -n internet addr add 10.9.0.2/24 dev eth0; ip -n internet link set eth0 up
ip route replace default via 10.9.0.2
python3 -m http.server --directory /stub 22 >/dev/null 2>&1 &
ip netns exec internet python3 -m http.server --directory /stub 80 >/dev/null 2>&1 &
mount -o remount,ro /sys		# no udev here: NetworkManager then does not wait for it
dbus-daemon --system --fork; NetworkManager; sleep 3
failed=0
check() { if [ "$2" = "$3" ]; then echo "ok    $1: $2"; else echo "FAIL  $1: $2 (wanted $3)"; failed=1; fi; }
reach() { ip netns exec computer curl -s -m 3 -o /dev/null "http://$1/" && echo yes || echo no; }
switch() { /stub/flip-usb set "$@" && echo done; }
lease() {      # the computer asks for an address, as its system does
	printf '#!/bin/sh\n[ "$1" = bound ] || exit 0\nip addr add $ip/24 dev $interface\necho "address=$ip router=${router:-none} dns=${dns:-none}" > /run/lease\n[ -z "$router" ] || ip route add default via $router\n' > /run/script
	chmod +x /run/script; rm -f /run/lease
	ip netns exec computer busybox udhcpc -i eth0 -n -q -t 10 -T 1 -s /run/script >/dev/null 2>&1
	sed 's/address=172.16.42.[0-9]*/address=172.16.42.x/' /run/lease 2>/dev/null
}
check "no firewall table: tethering refused" "$(switch tethering on)" failed
nft -f $O/etc/nftables.conf
check "networking on" "$(switch networking on)" "done"
check "networking: the computer's address, no router, no DNS" "$(lease)" "address=172.16.42.x router=none dns=none"
check "networking: SSH's port" "$(reach 172.16.42.1:22)" yes
check "networking: the internet through the phone" "$(reach 10.9.0.2)" no
check "tethering on too" "$(switch tethering on)" "done"
check "both: address" "$(lease)" "address=172.16.42.x router=172.16.42.1 dns=172.16.42.1"
check "both: SSH's port" "$(reach 172.16.42.1:22)" yes
check "both: the internet" "$(reach 10.9.0.2)" yes
check "networking off" "$(switch networking off)" "done"
check "tethering: address" "$(lease)" "address=172.16.42.x router=172.16.42.1 dns=172.16.42.1"
check "tethering: SSH's port" "$(reach 172.16.42.1:22)" no
check "tethering: SSH by the phone's other address" "$(reach 10.9.0.1:22)" no
check "tethering: the internet" "$(reach 10.9.0.2)" yes
check "status" "$(/stub/flip-usb status | tr '\t\n' '= ')" "file-transfer=off networking=off tethering=on connected=1 "
check "back to networking" "$(switch networking on; switch tethering off)" "$(printf 'done\ndone')"
check "networking again: address" "$(lease)" "address=172.16.42.x router=none dns=none"
check "all off" "$(switch networking off)" "done"
check "off: nothing left" "$(ls /run/NetworkManager/system-connections | grep -c vortex-usb) $(busybox pidof dnsmasq | wc -w) $(nft list set inet vortex_share reachable | grep -c usb0)" "0 0 0"
[ $failed = 0 ] || { nmcli dev; nmcli con; cat /run/dhcp.log; }
exit $failed

#!/bin/bash
# flip-bt-tether with Debian's own NetworkManager, dnsmasq and nft, and real packets: a made-up BlueZ takes the bridge as a
# network access point, and the paired device is a network namespace on a link that joins it as BlueZ's bnep0 does.
# Needs docker. Not covered: the real bluetoothd, the radio, the end of the devices' connections (needs BNEP).
set -eu
TARGET=$(cd "$(dirname "$0")/.." && pwd)
IMAGE=${VORTEX_TEST_IMAGE:-debian:trixie}
[ "${1:-}" = inside ] || exec docker run --rm --privileged -v "$TARGET:/target:ro" "$IMAGE" bash /target/tests/test-vortex-bt-tether.sh inside
O=/target/rootfs/overlay
{ apt-get update -qq; apt-get install -y -qq network-manager dnsmasq-base nftables iproute2 curl busybox python3-dbus python3-gi dbus; } >/dev/null 2>&1
cp $O/etc/NetworkManager/conf.d/*.conf /etc/NetworkManager/conf.d/
mkdir -p /run/dbus /run/netns /stub
printf '[main]\nplugins=keyfile\n[device-other]\nmatch-device=except:interface-name:btnap0\nmanaged=0\n' > /etc/NetworkManager/conf.d/99-test.conf
cat > /stub/bluez.py <<'P'
import dbus, dbus.service, sys
from dbus.mainloop.glib import DBusGMainLoop
from gi.repository import GLib
DBusGMainLoop(set_as_default=True)
bus = dbus.SystemBus(); name = dbus.service.BusName("org.bluez", bus)
ADAPTER = {"org.bluez.Adapter1": {"Address": "02:00:00:00:00:01", "Name": "phone", "Powered": True}, "org.bluez.NetworkServer1": {}}
def said(text): open("/run/bluez", "a").write(text + "\n")
class Root(dbus.service.Object):
    @dbus.service.method("org.freedesktop.DBus.ObjectManager", out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self): return {"/org/bluez/hci0": {k: dbus.Dictionary(v, signature="sv") for k, v in ADAPTER.items()}}
class Adapter(dbus.service.Object):
    @dbus.service.method("org.bluez.NetworkServer1", in_signature="ss")
    def Register(self, uuid, bridge): said("register %s %s" % (uuid, bridge))
    @dbus.service.method("org.bluez.NetworkServer1", in_signature="s")
    def Unregister(self, uuid): said("unregister " + uuid)
    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ss", out_signature="v")
    def Get(self, interface, name): return ADAPTER[interface][name]
root, adapter = Root(bus, "/"), Adapter(bus, "/org/bluez/hci0")
GLib.MainLoop().run()
P
cat > /etc/dbus-1/system.d/bluez-test.conf <<'C'
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-BUS Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig><policy context="default"><allow own="org.bluez"/><allow send_destination="org.bluez"/></policy></busconfig>
C
for side in device internet; do ip netns add $side; ip -n $side link set lo up; done
ip link add up0 type veth peer name eth0 netns internet
ip addr add 10.9.0.1/24 dev up0; ip link set up0 up; ip -n internet addr add 10.9.0.2/24 dev eth0; ip -n internet link set eth0 up
ip route replace default via 10.9.0.2
python3 -m http.server --directory /stub 22 >/dev/null 2>&1 &
ip netns exec internet python3 -m http.server --directory /stub 80 >/dev/null 2>&1 &
mount -o remount,ro /sys		# no udev here: NetworkManager then does not wait for it
nft -f $O/etc/nftables.conf
dbus-daemon --system --fork; NetworkManager; sleep 2
failed=0
check() { if [ "$2" = "$3" ]; then echo "ok    $1: $2"; else echo "FAIL  $1: $2 (wanted $3)"; failed=1; fi; }
reach() { ip netns exec device curl -s -m 3 -o /dev/null "http://$1/" && echo yes || echo no; }
tether() { python3 -I $O/usr/local/sbin/flip-bt-tether set "$1" 2>/dev/null && echo done || echo failed; }
left() { echo "$(ls /sys/class/net | grep -c btnap0) $(ls /run/NetworkManager/system-connections 2>/dev/null | grep -c tether) $(busybox pidof dnsmasq | wc -w)"; }
check "no BlueZ: refused" "$(tether on)" failed
check "refused: nothing left" "$(left)" "0 0 0"
python3 /stub/bluez.py & bluez=$!; sleep 2
check "on" "$(tether on)" "done"
check "BlueZ has the bridge" "$(cat /run/bluez)" "register nap btnap0"
check "the bridge has the phone's Bluetooth address (Android sends to no other)" "$(cat /sys/class/net/btnap0/address)" 02:00:00:00:00:01
check "on once more" "$(tether on)" "done"
ip link add bnep0 type veth peer name eth0 netns device; ip link set bnep0 master btnap0 up; ip -n device link set eth0 up
printf '#!/bin/sh\n[ "$1" = bound ] || exit 0\nip addr add $ip/24 dev $interface\nip route add default via $router\necho "$ip $router $dns" > /run/lease\n' > /run/script
chmod +x /run/script; ip netns exec device busybox udhcpc -i eth0 -n -q -t 10 -T 1 -s /run/script >/dev/null 2>&1 || true
check "the device's address, router and DNS" "$(sed 's/^192.168.43.[0-9]* /x /' /run/lease)" "x 192.168.43.1 192.168.43.1"
check "the internet" "$(reach 10.9.0.2)" yes
check "SSH's port" "$(reach 192.168.43.1:22)" no
check "SSH by the phone's other address" "$(reach 10.9.0.1:22)" no
check "off" "$(tether off)" "done"
check "BlueZ gave it up" "$(tail -n1 /run/bluez)" "unregister nap"
check "off: nothing left" "$(left)" "0 0 0"
check "off once more" "$(tether off)" "done"
check "on again" "$(tether on)" "done"
kill $bluez; sleep 3
check "BlueZ ended: nothing left but the profile" "$(ls /sys/class/net | grep -c btnap0)" 0
[ $failed = 0 ] || { nmcli dev; nmcli con; cat /run/bluez; }
exit $failed

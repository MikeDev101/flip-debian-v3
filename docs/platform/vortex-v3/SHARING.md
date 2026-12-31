# Sharing the phone's internet: hotspot, USB and Bluetooth tethering

State 2026-12-21: installed on the phone; on, off and Wi-Fi coming back work. Verified by
the owner: two devices, web pages, off when idle, airplane mode. Accepted for now; the rest of the list below is open.

## The shared part
A connection that shares the internet is a NetworkManager profile with `ipv4.method=shared` and `ipv6.method=disabled`.
NetworkManager then gives the devices addresses and DNS (`dnsmasq`), forwards and masquerades to whatever the default
route is. It needs the packages `nftables` and `dnsmasq-base`.

- `/etc/nftables.conf` (`nftables.service`, loaded before the network): what the devices may reach. An interface is
  named once, in the set `shared` (`ap0`, `usb0`, `btnap0`); it need not exist. Allowed: DHCP, DNS, ping, the internet. Refused:
  everything else on the phone, SSH included, and devices of one shared interface reaching the other's. The set `reachable` lifts that for the phone itself: `usb0` while
  Settings > Network > Hotspot & tethering > USB networking is on ([USB.md](USB.md)). The phone
  forwards nothing else. TCP segments are cut to the outgoing interface's MTU.
- `/etc/NetworkManager/dnsmasq-shared.d/10-vortex.conf`: tells Android devices that the connection is metered.
- `vortex_nm.shared_ip()`: the address sections of such a profile, on a network no interface of the phone overlaps
  (192.168.43.0/24 first). `vortex_nm.load_profile()` keeps a profile in `/run` only.

## The hotspot
`flip-hotspot` keeps the TCL phones' verbs and output (`tools/platform/hotspot/flip_hotspot.py`, whose settings code it
uses), so Settings > Network > Hotspot & tethering is unchanged. `flip-hotspot.service` runs `serve` while it is on and `teardown` after it,
also after a kill. `serve` waits for `wpa_supplicant`'s events and looks once a minute whether the access point and
mobile data are there.

- One radio: `A` to `/dev/wmtWifi` adds `ap0`, `1` removes it. `wlan0` is unmanaged meanwhile. Not `nmcli device disconnect`:
  NetworkManager takes that for the person's wish and never joins that network by itself again. The radio is switched off
  first: an unmanaged `wlan0` keeps its network's DNS servers, which the devices then get (both seen on the phone).
- Wi-Fi turned on, or airplane mode, ends the hotspot first (`hotspot-owner`).
- Wi-Fi that was off is marked in `/etc/flip/hotspot-wifi-was-off`; `flip-hotspot-recover.service` ends that at boot.
- The driver needs `wireless/0003-hotspot-rsn-as-offered.patch`: a device compares the security element of the beacon
  with the one in the handshake's third message and leaves when they differ.

## Tests
    python3 -I build/targets/vortex-v3/tests/test-flip-hotspot.py
    build/targets/vortex-v3/tests/test-vortex-share.sh

## Not done
- The carrier is not asked whether the plan includes a hotspot (stock asks AT&T-family servers), and a carrier's
  separate tethering APN is not used. IPv4 only. No limit on the number of devices.
- `iw dev ap0 station dump` is empty (the driver does not implement it); the devices come from `wpa_supplicant`.

## Full check on the phone
On from Settings, two devices, web pages on both, SSH from a device
refused, name change with a device connected, off, Wi-Fi back by itself; idle off with its notice; airplane mode; Wi-Fi
on while the hotspot is on; `kill -9` of `serve`; an hour of use with battery and temperature; Bluetooth audio meanwhile.

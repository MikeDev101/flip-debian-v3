# Inbound firewall

`/usr/local/sbin/flip-firewall` (started at boot by `/etc/init.d/flip-firewall`, rcS before networking and ssh),
IPv4 and IPv6, with iptables-legacy (this kernel has no nf_tables). Its chains are `flip_in` and `flip_wifi_in`,
one jump from INPUT; nothing else of the tables is touched.

| Inbound from | Policy | Why |
|---|---|---|
| USB link (`rndis*`/`usb*`), loopback | everything | the development link; physical access |
| any other interface, TCP 22 | dropped | ssh is for the USB link only (sshd also refuses root and passwords there: docs/SECURITY.md) |
| station Wi-Fi (`wlan*`) | default deny: ICMP/ICMPv6, DHCP/DHCPv6 answers, replies to the phone's own traffic | a shared or hostile Wi-Fi network reaches no listening program |
| cellular (`ccmni*`) | as stock Android (netd has no inbound default deny) | the IMS stack must receive new SIP/IPsec traffic from the network (incoming calls and texts) |
| hotspot (`ap0`) | flip-hotspot's own chain while the hotspot is on (DHCP, DNS, ICMP only) | tools/platform/hotspot |

ICMP and DHCP are matched before the connection-state rule: IPv6 neighbour discovery is not tracked.

## Evidence
- The real iptables-legacy (a throwaway network namespace on the host) loads the rules; a second start leaves one
  jump; stop removes only its own chains. Host model: tests/test_flip_firewall.py (4).
- On the phone: from a host on the same Wi-Fi, TCP 22 was open before and is blocked after; ping answers; HTTP and
  name lookups over Wi-Fi work; after a reboot the firewall is on before networking, Wi-Fi gets its address by
  DHCP and IMS registers; journey `far_end_delete` (a far-end call and text arrive over IMS) passes.
- Checked by the silent regression: `tools/acceptance/regress/checks/42-access.silent` item `firewall`.

Not covered: cellular stays open apart from ssh, as stock; a carrier that exposes the phone's IPv6 address reaches
whatever listens on ccmni (only the IMS stack's SIP port).

# Mobile data as the phone's internet

Cellular data is the phone's internet whenever Wi-Fi has no address, modelled on stock's DcTracker with the values
from this firmware's carrier config (`tools/telephony/carrierconfig`). The design and its tests:
[tools/telephony/mobile-data](../../tools/telephony/mobile-data/README.md). The supervisor `flip-mobiled` (C;
inotify, timerfd and signalfd, no polling) decides when the `default` context should be up and runs one-shot
`flip-data` steps; `data_connection.py` brings contexts up and down.

**State:** verified on the phone up to the network's answer. The test line's network refuses the internet APN (ESM
cause #33, "requested service option not subscribed", for VZWINTERNET, while IMS and MMS on the same attach work), so
open internet over cellular is not proven end to end. The request is stock's for this SIM: the stock APN database's
entry matched by the SIM's group id (type default,supl, APN VZWINTERNET, IPv4v6), attach on VZWIMS; stock spelling and
IPv6 were ruled out on the phone, and Verizon PCO FF00 reads 0. The same code brings data up on another tester's
Verizon-network line.

## The rules

| Rule | Stock | This port |
|---|---|---|
| When the default context is up | Data enabled, registered, not roaming unless allowed; torn down about 30 s after Wi-Fi validates (linger) | **Wanted** = Mobile data on, airplane off, SIM registered, not roaming unless Roaming is on, and Wi-Fi has no address. Down 30 s after Wi-Fi has an address; down at once when the switch goes off, on airplane mode, on SIM loss, or when roaming is not allowed. With no service the context is neither requested nor dropped |
| Routing | Wi-Fi preferred, cellular fallback | per-context table and `oif` rule (MMS unchanged), plus a main-table default route through the internet context at metric 600 (Wi-Fi 0); the context's name servers only while it is the active route; routes name the context's own address as source |
| Roaming | Off by default (`data_roaming`) | `AT+ECNCFG=1,0,,0`; a Roaming switch change runs `flip-data settings` at once; roaming protocol from the APN (`roaming_protocol`) |
| MMS with data off | the MMS context is requested independently of the user's switch | the same |
| Retry after failure | `carrier_data_call_retry_config_strings`; `default_randomization=2000` is a key, not the first delay, so stock waits 5, 10, 20, 40, 80, 160, 320, 640, 1280, 1800 s (+0-2 s, then +0-5 s) and then stops (`RetryManager` "Reached maximum retry count"); 20 s between APNs, 3 s "faster"; 10 s after a disconnect | the same schedule from the carrier bundle on one timerfd (CLOCK_BOOTTIME); the count resets on a change of radio adapter, SIM, registration class, carrier selection or switch |
| Permanent failures | `carrier_data_call_permanent_failure_strings` (Verizon's leaves cause 33 out, so stock retries it on the schedule) | a "block" answer waits for one of the changes above |
| Suggested retry time | the modem's value in the setup result wins; INT_MAX = never retry | honoured: `DataCallFailure` keeps the modem cause, the suggested retry (INT_MAX never, -1 none) and the RIL error as separate fields; malformed or contradictory fields schedule nothing; peer error text is never echoed |
| Dropped context | URC 1010 list change → inactive → retry | `flip-data reconcile` on URC 1010 removes the state file; the supervisor retries after the bundle's delay |
| Data stall | at least 10 packets sent and none received over the alarm period (6 min; 1 min while recovering or with the screen on) → 1) re-read the data call list 2) tear down and set up 3) re-register 4) radio restart | steps 1 and 2 on the same thresholds; steps 3 and 4 not implemented |
| MTU | from the setup result, else the APN's `mtu`, else 1500 (IPv6 at least 1280) | applied when 1280-9000 |
| Tethering | `dun` APN when the carrier requires it (`tether_dun`) | while the hotspot is on it owns the context and the supervisor does nothing |
| Metering | `carrier_metered_apn_types_strings` default `default, mms, dun, supl` | not done |

No background bulk traffic uses cellular, and nothing keeps the context busy with the screen off.

## One connection per APN

With the internet context up, a separate MMS activation of the same APN is refused inside the modem
(`AT+EAPNACT CAUSE: FFFF`, RIL error 65535; seen on an AT&T MVNO with one APN for default and MMS). Stock never sends
it: `DcTracker.checkForCompatibleDataConnection` (this firmware's telephony-common; MediaTek's override only skips 5G
SSC mode 3) serves a request from an active `DataConnection` whose APN setting `canHandleType(type)` (`(mApnTypeBitmask
& type) == type` on a carrier-enabled setting), and for `dun` from one whose setting equals a tethering APN.
`data_connection.up` does the same from the role state files (each records the connection's APN types and a digest of
its setting), and `down` counts references: a role that shares a connection releases only its own part (the internet
role: its main route and name servers), and `AT+FLIPDATAOFF` goes out with the last role. A different APN for the role
(Verizon VZWAPP vs VZWINTERNET) still gets its own connection.

## Who owns the cellular links

The vendor IMS stack owns CCMNI IPv6 state even when the AP's data-call list is empty, so a link is never flushed or
lowered because of that list: releasing a context removes only its own CID routes and policy, and keeps the link's
addresses. (Typed-profile activation and blanket router-advertisement suppression failed sustained tests and stay off;
[data-profile-abi](data-profile-abi.md).)

## Cellular router advertisements

Without stock's settings every ccmniN has accept_ra=1 and accept_ra_rt_table=0, so the IMS PDN's router advertisement
puts `default via fe80::1 dev ccmni0 proto ra metric 1024` into the main table, where any IPv6 socket can use it. Stock,
read from this firmware:
- `system.img:/system/bin/netd` is the only stock binary that writes these keys (no vendor binary or `.rc` names them).
  `InterfaceController::initializeAll` (call sequence at `0x434a0`-`0x435f0`, Thumb) writes, through
  `setOnAllInterfaces("/proc/sys/net/ipv6/conf", ...)` on every interface and on `default`: `accept_ra` "2",
  `accept_ra_rt_table` `StringPrintf("%d", -1000)` (`movw/movt 0xfffffc18` into the setter at `0x43628`), optimistic DAD
  "1", `base_reachable_time_ms` 15000, `use_oif_addrs_only` "1", then ICMP redirects off. -1000 is
  `RouteController::ROUTE_TABLE_OFFSET_FROM_INDEX`.
- Kernel (`net/ipv6/addrconf.c`, `addrconf_rt_table`): a negative value puts the link's RA default, prefix and route
  information routes in table ifindex + 1000. MediaTek's VzW router-solicitation refresh (`rt6_get_dflt_router_expires`,
  with `/proc/sys/net/optr`=12) looks the RA default up in that same table.
- netd reaches a network's table only through its rules; a socket bound to the link uses `oif LINK lookup LINK`. The
  IMS SIP stack binds: `volte_stack` sets `SO_BINDTODEVICE` (option 25) to the UA's interface name when it has one, else
  `SO_MARK` (36) with the network id (code at `0x20fb8`, options 0x200000 and 0x400000 of its socket-option wrapper at
  `0x37ea0`/`0x37f44`).
- The modem driver registers ccmni0..N once (`ccmni_init` from the CCCI port init; `ccmni_exit` has no caller), so the
  links and their settings survive modem resets.

`flip-cellular-ipv6` applies the same three values and the `oif` rule (pref 21000 + ifindex, after the AP contexts'
20000 + ifindex) on the cellular links only; `default` is left alone because Wi-Fi, USB and the hotspot route through
main. It runs at boot (flip-android, before any vendor service), before every IMS daemon start (flip-ims) and per AP
context (data_connection, which fails the context if it cannot be applied). The internet context installs its own IPv6
route also when the modem reports only a link-local IPv6 address (the global one then comes by SLAAC, its source
restricted to the link by `use_oif_addrs_only`). The stock init.rc network settings (fwmark reflect and accept,
redirects, socket buffers, IPsec acquire) are applied from `/etc/sysctl.d/60-android-network.conf`; without the fwmark
settings the IMS stack's accepted SIP connections carry no mark. Verified on the phone: no cellular IPv6 default in
main; IMS calls and hang-ups unchanged.

## Verified on the phone

With the MMS APN standing in for the refused internet APN (the walled garden answers HTTP): Wi-Fi off → connected in
2 s, the lease on its ccmni link, the main-table default route at metric 600, the bearer's resolver, a name looked up
and the carrier's MMS host answering over the main route; `flip-data up mms` served by the same connection, and giving
the MMS role back leaves the internet up; Mobile data off → released in 3 s and the name servers taken back; on →
connected again in 2 s; airplane mode → released, and back by itself; Wi-Fi back → traffic on wlan0 within a second and
the context released 31 s later. A plain default request on the test line is refused at once (status 33, retry
2147483647: never), with no retry loop.

Not proven: the open internet and the internet APN itself, URC 1010 drops and real stalls, roaming, CLAT (an IPv6-only
APN gives no IPv4 internet), metering.

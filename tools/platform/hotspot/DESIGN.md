# Wi-Fi hotspot (tethering): stock evidence, carrier rules, design

## 1. Can this phone do it? Yes: the stock driver has a real access-point mode

Every claim below was read from the stock images offline (debugfs, aapt, apktool, objdump); nothing was run.

### 1.1 The driver chain (how stock makes `ap0`)

| Step | Evidence |
|---|---|
| The Wi-Fi HAL asks for AP firmware mode by writing the string `AP` to `/dev/wmtWifi` | `stock/vendor/vendor.img:/lib/libwifi-hal.so`: `wifi_get_fw_path` (0xb590) indexes a table at 0xd5cc = `"STA"`, `"AP"`, `"P2P"` (index = `DriverTool::kFirmwareMode{Sta,Ap,P2p}`); `wifi_change_fw_path` (0xb5a8) opens `/dev/wmtWifi` (rodata string) and writes the string with its NUL |
| The character device turns `A` into "set p2p mode (enable 1, mode 1)" on `wlan0` | `wmt_chrdev_wifi.ko` (`build/android-rt/vendor/lib/modules`, byte-identical to `stock/vendor/x/modules`), `WIFI_write`: `cmp r6,#0x41` at 0x960 → 0x9f0; powers Wi-Fi on first if needed (`mtk_wcn_wmt_func_on(3)` at 0xd38); finds `wlan0` with up to 9 × 300 ms retries (0xdd4–0xe0c, strings "Fail to get %s net device, sleep 300ms" / "Get %s net device timeout"); calls `pf_set_p2p_mode(dev, 1, 1)` (0x10cc–0x10dc) and records `wlan_mode = 1` (0x11b8, "Set wlan mode %d --> %d"). `S`/`P` give `(dev, 1, 0)` → mode 2 (station + P2P, 0x1080–0x10c4) after first switching AP off (`(dev, 0, 0)`, "Turn off p2p/ap mode", 0xf4c) |
| The WLAN driver registers the AP interface as `ap%d` with interface type AP | `wlan_drv_gen2.ko`: `set_p2p_mode_handler` → `p2pNetUnregister`, `kalIoctl(wlanoidSetP2pMode)`, `p2pNetRegister` (0x36f8c–0x37174); `p2pSetMode` (0x5d110): mode 0 → name `"p2p%d"`, any other mode → `"ap%d"` and running mode 1; `glRegisterP2P` (0x55290–0x552c0) sets `NL80211_IFTYPE_AP` (3) unless mode 0 (`P2P_CLIENT`, 8) and allocates the netdev |
| The AP is driven through standard cfg80211/nl80211 | `wlan_drv_gen2.ko` exports `mtk_p2p_cfg80211_start_ap`, `_stop_ap`, `_change_beacon`, `_add_key`, `_del_station`, `_get_station`, `_mgmt_tx` … plus `kalP2PSetMaxClients` / `kalP2PReachMaxClients` and a vendor ACS command (`mtk_cfg80211_vendor_acs`) |
| Interface name and generation | `stock/vendor/vendor.img:/build.prop` line 114 `ro.vendor.wifi.sap.interface=ap0`, 115 `wifi.concurrent.interface=ap0`, 155 `ro.vendor.wlan.gen=gen2` |
| hostapd is AOSP's, nl80211, generated config | `/bin/hw/hostapd` + `/etc/init/hostapd.android.rc` (HIDL IHostapd 1.0–1.2, `disabled oneshot`, user wifi). Its config template (file offset 0x1de66): `interface=%s / driver=nl80211 / ctrl_interface=/data/vendor/wifi/hostapd/ctrl / ssid2=%s / <channel> / ieee80211n=%d / ieee80211ac=%d / <hw_mode> / … / ignore_broadcast_ssid=%d / wowlan_triggers=any / <security>`; security strings at 0x2bbf1 `wpa=2 rsn_pairwise=CCMP wpa_passphrase=%s` (WPA2), 0x2bc1b (WPA2/WPA3 transition) and 0x358f3 (WPA3 only); ACS form 0x2d0de `channel=0 acs_exclude_dfs=%d freqlist=%s`; `hw_mode=g` 0x18be9 |

**Concurrency.** The character device also has a concurrent mode: `C` sets `isconcurrent` ("Enable concurrent
mode", 0x970–0x1124) and the next `S`/`P`/`A` then asks for mode 3 (`pf_set_p2p_mode(dev, 1, 3)`, 0xec0), which
`p2pSetMode` also names `ap%d`, i.e. station `wlan0` and `ap0` together. **Stock never uses it**: nothing writes `C`
(the HAL only writes `STA`/`AP`/`P2P`), the TCL Wi-Fi resources say `def_servicewifiresources_softap_wifi_exclusive
= true`, `SoftApManager.isWifionBeforeTethering` reads `tf_wifi_saved_state`, and Settings switches Wi-Fi off before
starting the hotspot (§1.3). So: **station Wi-Fi and hotspot are exclusive on this phone, as on stock.** Mode 3
stays a later option (single radio: the AP would have to share the station's channel); it is not designed here.

### 1.2 Radio limits

| Item | Stock value | Source |
|---|---|---|
| Band | 2.4 GHz only | `WifiResOverlay` `config_wifi5ghzSupport=false`; TctSettings `TetherConfigureDialogActivity.is5GhzBandSupported()` returns the constant 0 (smali line 485) so the band chooser is hidden; driver 5 GHz is NVRAM-gated ("NVRAM 5G Enable(%d)…") |
| 802.11ac | off | `ServiceWifiResources` `config_wifi_softap_ieee80211ac_supported=false` |
| WPA3 (SAE) | not offered | `WifiResOverlay` `config_wifi_softap_sae_supported=false`; Settings security list `wifi_tether_security` = WPA2-Personal, None |
| Channel | automatic (ACS) | `WifiResOverlay` `config_wifi_softap_acs_supported=true`, offloaded to the driver's vendor ACS command; the gflip setup dialog has no channel item (its views: `ssid`, `hide_my_phone`, `show_security`, `password`, `show_password`, `show_max_users`, `wifi_tether_network_ap_band` hidden); `mobile_hotspot_channel_entries` is used only by the T-Mobile `TetherConfigureTmoActivity` |
| Max devices | 1–10, default 10 | `mobile_hotspot_max_users` 1..10; `def_servicewifiresources_softap_max_client_num=10`; carrier `wifi.hotspot_maximum_client_count` default 0 = no carrier cap (`tools/telephony/carrierconfig/stock/defaults.json:637`) |

### 1.3 Stock settings and behaviour (TctSettings, gflip layout)

- Entry: Settings › Tethering & Mobile hotspot (`tether_prefs_gflip.xml`: USB tethering, Bluetooth tethering,
  Mobile hotspot → `WifiTetherSettings`). The page (`wifi_tether_settings_gflip.xml`) is a switch, a status line and
  CONNECTED / BLOCKED DEVICES; Options: Set up Mobile hotspot, Manage connections (only while on), Timeout, Help.
- Set up (`TetherConfigureDialogActivity`): name, "Hide my phone", security (WPA2-Personal / None, with the
  warning `wifi_ap_security_none_note_message` for None), password with "show password", maximum connections.
  Validation: name not empty and ≤ 32 bytes of UTF-8; password `WifiUtils.isHotspotPasswordValid` (ASCII, 8–63);
  **the Save softkey is blanked while the input is not valid**; saving while on shows
  `wifi_hotspot_save_changed_message` ("…will disconnect any devices currently connected").
- Defaults (`service-wifi.jar` `WifiApConfigStore.getTctDefaultSoftApConfiguration`): name =
  `ro.product.publicname` (`TCL FLIP 2`, product build.prop) + `_` + 4 random characters of `[0-9a-zA-Z]`;
  password 8 random characters; max clients 10; inactivity timeout 5 min (`def_servicewifiresources_softap_
  inactivity_time_out`, stored in `Settings.Global wifi_hotspot_inactivity_timeout_min`).
- Timeout (`TimeOutActivity.mTimeoutMins`): 5, 10, 20, 30, 60 min, Never (AT&T builds 5, 10, Never); sets
  `SoftApConfiguration.setShutdownTimeoutMillis` and auto-shutdown; the framework turns the hotspot off after that
  long **with no device connected** (AOSP `SoftApManager`; framework default 600000 ms).
- Turning on (`WifiTetherSettings.startTether`): refused with a toast while Data Saver is on; ignored in airplane
  mode; if Wi-Fi is on: `setWifiEnabled(false)` and `tf_wifi_saved_state=1`; then
  `ConnectivityManager.startTethering(TETHERING_WIFI, showProvisioningUi=true)`. When the hotspot goes off,
  `TetherChangeReceiver` turns Wi-Fi back on if `tf_wifi_saved_state` was 1. `TctTetherService` first checks a ready
  SIM (`showNoSimCardDialog`), mobile data on (`showNoDataDialog`, "Turn on \"Data connection\" before activating
  Mobile Hotspot") and, on T-Mobile builds, asks to turn Wi-Fi off (`show18384dialog`).
- Device list shows the name (or "unknown"), Block/Unblock (`hotspot_block_cmd` in the driver), "CONNECTED DEVICES
  (%1$d/%2$d)".

### 1.4 Tethering framework (what carries the traffic)

| Item | Stock | Source |
|---|---|---|
| Upstream | automatic: the default network; with "DUN required", a DUN network | tethering module `config_tether_upstream_automatic=true`; `UpstreamNetworkMonitor.getCurrentPreferredUpstream` / `findFirstDunNetwork` |
| DUN required | `TelephonyManager.isTetheringApnRequired()` = `DcTracker.hasMatchedTetherApnSetting()` = `fetchDunApns()` not empty | `TetheringConfiguration.checkDunRequired`; `build/logs/smali/telephony-common/.../DcTracker.smali` lines 10790 and 13994 |
| `fetchDunApns` | `Settings.Global tether_dun_apn` if set, else every carrier-enabled APN of the subscription with `canHandleType(TYPE_DUN=8)`, kept only if it `canSupportNetworkType` the current RAT | same file |
| APN types | an empty type string and `*` both mean every type (0xff), DUN included; `canHandleType` = enabled and `(bitmask & type) == type` | `framework/.../ApnSetting.smali` (`getApnTypesBitmaskFromString`, `APN_TYPE_STRING_MAP`, `hasApnType`) |
| `config_tether_apndata` | framework-res has AT&T `ATT Hotspot,hotspot,…,DUN` entries per AT&T MCC/MNC, but R's `fetchDunApns` never reads it (only the setting and the APN database) | `framework-res.apk` `array/config_tether_apndata` (mcc310-mnc30, -70, -90, -170, -280, -380, -410, -560, -680, 311-180) |
| Provisioning (AOSP EntitlementManager) | inactive: needs a two-entry `config_mobile_hotspot_provision_app`, which is empty in the tethering module and framework-res; `require_entitlement_checks_bool` (default true, `defaults.json:519`) only matters once an app is configured | `EntitlementManager.isTetherProvisioningRequired` |
| DHCP / DNS | DHCP by NetworkStack (`config_tether_enable_legacy_dhcp_server=false`); netd starts `dnsmasq --keep-in-foreground --no-resolv --no-poll --dhcp-authoritative --dhcp-option-force=43,ANDROID_METERED …` as the DNS forwarder (legacy range `--dhcp-range=%s,%s,1h`) | `system/bin/netd` strings |
| NAT / firewall | `tetherctrl_FORWARD`: `-i up -o down --state ESTABLISHED,RELATED`, `-i down -o up --state INVALID -j DROP`, `-i down -o up` accept; `tetherctrl_nat_POSTROUTING -o up -j MASQUERADE`; `tetherctrl_mangle_FORWARD -p tcp --tcp-flags SYN SYN -j TCPMSS --clamp-mss-to-pmtu`; `ip_forward` and IPv6 forwarding on | `system/bin/netd` strings |
| IPv6 | shared, no NAT: the kernel has no IPv6 NAT (`kbuild/.config:1063 # CONFIG_IP6_NF_NAT is not set`, same as `stock/config-stock`) | |
| IPv6-only upstream | 464xlat: `clatd` on the upstream, tethered IPv4 goes through it | `/system/bin/clatd` present |
| SAR | Wi-Fi rows for "hotspot" (status 3) are the station rows; the cellular hotspot bit 0x02 is not enabled by `sar_mode=21` | `docs/telephony/F-sar.md` |

### 1.5 Entitlement (who may tether) — TCL code, not AOSP

`TctTetheringUtils.isNeedEntitlementCheck`: AT&T, Tracfone and Dish builds always; the open-market build — this
phone, `Build.DEVICE = Gflip6_NA_OM` (`ro.product.vendor.device`) — **for AT&T-family SIMs**: the operator name
(`tct_carrier_name_string`, else `carrier_name_string`) is AT&T, Tracfone-ATT, Cricket-Wireless, Cricket or FirstNet,
or the SIM's MCC/MNC is one of `CarrierConfigUtils.ATT_MCC_MNC` (310030 310070 310090 310150 310170 310280 310380
310410 310560 310680 310950 311180 312670 313100–313140 334050 334090). The check (`system/app/serviceEntitlement`,
`HttpUtils.http_get`): plain `GET http://entitlement.mobile.att.net/mhs1` (`http://ases-pr.mobilecore.lla.com/mhs1`
when the SIM operator is 313790), connect and read timeouts 15 s; **HTTP 200 passes, anything else refuses**
("Your plan does not support mobile tethering."), no answer is "temporary network problem… retry later";
`reEntitlemetInterval` = 86 400 000 ms (re-checked every 24 h while on). Verizon's MHS provisioning
(`isNeedMHSProvisionCheck`) applies only to VZW and Tracfone builds, not this one.

## 2. Carrier rules for all carriers (decision table)

Computed by `test_flip_hotspot.py::test_every_network_in_the_shipped_database`: `flip-carrier`'s own selection for
a synthetic SIM of **every one of the 1579 networks** in `build/rootfs-overlay/usr/share/flip/carriers.json`, then
the stock rule on LTE (it is re-decided at every start on the current RAT).

| Case (stock rule) | What the hotspot does | Networks (LTE) | Examples |
|---|---|---|---|
| No APN can handle DUN | tether over the phone's own internet context (`default`) | 1363 | Verizon 311480, O2 UK 23410, Telekom 26201 |
| The default APN itself handles DUN (`dun`, `*` or empty type), or a DUN row has the same APN name | same context ("DUN required", but stock reuses the same connection) | 116 | Orange FR 20801, Bell 302610, Vodafone GR 20205 |
| A separate DUN-only APN that supports the current RAT | a second context on that APN (`dun`), NAT over it | 100 | T-Mobile US 310260 `pcweb.tmobile.com`, AT&T 310410 `hotspot`, Rogers 302720 `ltedata.apn`, Telstra 50501 `telstra.internet`, Cricket 310150 `mht`, Liberty PR 313790 `hotspot` |
| The SIM matched MVNO rows | only the MVNO's rows count (an MNO's DUN row is not the MVNO's) | – | test `test_disabled_wrong_network_and_mvno_rows` |
| A DUN row limited to other RATs, or disabled | ignored on this RAT | – | same test |
| AT&T-family SIM on this build | entitlement GET over the default context before anything else changes; 24 h re-check | 20 MCC/MNCs | 310410, 310150, 313100… |
| Upstream gives no IPv4 address | **refused (`ipv6-only`) until CLAT exists** (stock: clatd) | 28 networks whose upstream APN is `IPV6` (18 of them DUN APNs) | T-Mobile DUN `pcweb.tmobile.com`, Rogers DUN, Bell `pda.bell.ca`, Orange `orange` |
| `Settings.Global tether_dun_apn` | not modelled (no stock UI sets it) | – | – |

Upstream protocol of the chosen context (LTE): default IP 870, IPV4V6 599, IPV6 10; dun IP 28, IPV4V6 54, IPV6 18.
The decision is made from the bearer's actual addresses at start, not from the APN's protocol field.

Findings in shared data/tools (not fixed here, they belong to their owners):
1. **TCL's carrier-config overlay is missing from our carrier config.** `vendor/overlay/TctCarrierConfig-Overlay.apk`
   is a static RRO (priority 510) on `com.android.carrierconfig`, which is MtkCarrierConfig's package; it replaces
   `res/xml/vendor.xml` and `product.xml` (it carries `tct_carrier_name_string` for Cricket-Wireless, Tracfone-ATT/
   -TMO/-VZW, FirstNet…). `tools/telephony/carrierconfig/stock/xml/vendor.xml` is the base, un-overlaid file
   (0 `tct_carrier_name_string`). Every carrier-config consumer is affected, not only the hotspot. The AT&T rule above
   still works without it because the MCC/MNC list covers the AT&T family.
2. `carriers.json` holds two bitmask formats: stock rows (`source: stock`) as integers (`merge-apn-db.py` converts
   `"1|2|…"` lists), AOSP rows as `"13|14"` lists; `"7"` means 1xRTT in one and GPRS|EDGE|UMTS in the other. The
   prototype reads each by its source (`supports_network`); anything else reading these fields must too.
3. `flip-carrier`'s `pick()` ignores the RAT: on 311750 it picks `CdmaNai` (1xRTT only) as the default APN, so the
   hotspot plan correctly finds `home.netamerica.com` for LTE but the phone's own default would be wrong there.

## 3. Design

### 3.1 Shape (lean, event-driven)

Nothing runs while the hotspot is off. While it is on: `hostapd` and `dnsmasq` (the stock pair) and one native
supervisor, `flip-hotspotd` (tools/platform/hotspot-native), their parent, which sleeps in epoll on
hostapd's control socket, a signalfd, inotify on the upstream context's state file and one timerfd armed at the next
deadline (auto-off, no upstream, entitlement re-check), and runs this tool's one-shot `stage` steps for every change
to the machine. No polling. The Settings page asks `flip-hotspot status` every 5 s only
while it is in front (as Settings does for its facts).

```
Settings › Network › Hotspot ── flip-hotspot start|stop|set|status ──┐
                                                                      │ forks once per start
             flip-hotspotd (native; holds /run/flip-hotspot/supervisor.lock while the hotspot exists;
             runs `flip-hotspot stage prepare|services|activate|upstream|recheck|reconfigure|teardown`)
               ├─ flip-data up default|dun     (cellular context; entitlement over default)
               ├─ flip-wifi down               (station off; remembered, given back on stop)
               ├─ flip-wifi up; "AP" > /dev/wmtWifi → ap0 (stock HAL sequence)
               ├─ ip addr 192.168.x.1/24 dev ap0
               ├─ hostapd  /run/flip-hotspot/hostapd.conf     (0600, tmpfs)
               ├─ dnsmasq  DHCP + DNS forwarder, upstream servers bound to the cellular interface
               └─ iptables-legacy-restore (own chains) + ip rule iif ap0 lookup <cellular table> + ip_forward=1
```

### 3.2 Bring-up order and why

1. Refusals that change nothing: no SIM (`no-sim`), no carrier selection.
2. Cellular first, so a failure never costs the user their Wi-Fi: `default` (when entitlement applies or there is
   no DUN APN), then `dun` if the plan needs it. Each is journalled "ours" or "kept" before it is brought up; a
   context that was already up (MMS) is never released by the hotspot.
3. Entitlement (AT&T family) over the default context: 200 or refuse.
4. The upstream must have an IPv4 address (`ipv6-only` otherwise, until CLAT).
5. Station Wi-Fi off if it was on (journalled), radio to AP mode, address, hostapd (ready = control socket says
   `state=ENABLED`), dnsmasq, then forwarding. The hotspot is "on" only after the last step.

### 3.3 Routing, NAT, firewall

This OS confines cellular routes to sockets bound to the interface (`data_connection.py:159` table 30000+ifindex,
`:188` rule `oif <ccmni> lookup <table>`); the main table has no cellular default route. So forwarded hotspot traffic
needs its own rule: `ip -4 rule add pref 19990 iif ap0 lookup <table>`; replies come back through the connected
`ap0` route. DNS: `dnsmasq` `server=<dns>@<ccmni>` (SO_BINDTODEVICE). NAT/firewall: the kernel has **no nf_tables**
(`kbuild/.config:907`), so rules are loaded with `iptables-legacy-restore --noflush` into chains of our own
(`flip_hs_fwd`, `flip_hs_in`, `flip_hs_nat`, `flip_hs_mss`) jumped to from `FORWARD`, `INPUT -i ap0`,
`POSTROUTING`, `mangle FORWARD`, mirroring netd's rules (§1.4). Hotspot devices may reach the phone itself only for
DHCP, DNS and ICMP (an SSH or debug service on the phone stays unreachable from the hotspot). Teardown removes every
jump (repeated until none is left, so duplicates from older crashes go too), flushes, then deletes the chains, and
deletes the `ip rule` by preference; `ip_forward` goes back to the journalled value.

Subnet: `192.168.43.0/24` (Android's Wi-Fi tether address), else the first of `.44`–`.50` that does not overlap the
upstream. Channel: 1, 6 or 11, the least occupied by signal-weighted neighbours from the station's last scan (legal
in every regulatory domain); `country_code` from the SIM's MCC (stock `MccTable`, `tools/telephony/nitz/mcc_iso.h`).
Stock uses the driver's ACS offload; Debian's hostapd may not have QCA vendor ACS, so the choice is made here
(acceptance step A3 compares).

### 3.4 Configuration (persistent)

`/etc/flip/hotspot.json` (0600, written with the shared durable writer `tools/platform/atomic-file/flip_atomic.py`):
`ssid`, `security` (`wpa2`|`open`), `password` (kept when switching to open, so switching back restores it),
`max_devices` (1–10), `auto_off` (5, 10, 20, 30, 60, 0 = never). Created on first use with the stock defaults
(`TCL FLIP 2_xxxx`, 8-character password, WPA2, 10, 5 min). A file that is not a valid configuration (only possible
by hand: every write is atomic) is replaced by new defaults. Name and password reach the tool on stdin only.
Changing a setting while on restarts hostapd with the new configuration (stock disconnects every device; the page
asks first when devices are connected).

### 3.5 Auto-off, failures, recovery

- Auto-off: the deadline is armed when the hotspot comes on with no device and whenever the last device leaves; a
  connecting device cancels it; at the deadline the hotspot stops (reason `idle`). Never = no deadline.
- hostapd or dnsmasq dying, `AP-DISABLED` or `CTRL-EVENT-TERMINATING`: everything is taken down (reason `failed`).
- Entitlement re-check every 24 h; refusal or no answer stops it.
- Upstream change (new context or interface): rules and DNS servers are rebuilt and dnsmasq re-reads them
  (SIGHUP); the same context again changes nothing. Upstream lost: rules removed, the access point stays, and after
  300 s without an upstream the hotspot turns off (reason `no-internet`): stock TCL `SoftApManager` schedules
  `mSoftApNoInternetTimeoutMessage` 300000 ms after a connectivity change with no network ("Disable softap after
  300000", dialog `mobile_hotspot_disabled_for_no_internet_message`) and cancels it when a network returns. A
  rule that cannot be loaded leaves forwarding removed and ends the hotspot (`failed`). Source: `flip-hotspotd`
  watches `/run/flip-data-<role>.json`; when the modem's context list changes (URC 1010) flip-rild runs
  `flip-data reconcile`, which removes the file of a dropped context and rewrites the file of one whose addresses
  or interface changed (only then: readers wake on every write).
- Charging does not change any of this on this phone: stock registers its `BATTERY_CHANGED` receiver only when
  `def_servicewifiresources_softap_keep_on_when_charging` is true, and the product overlay
  `ServiceWifiResources-overlay.apk` sets it false.
- Crash, SIGKILL, power loss: hostapd and dnsmasq die with `flip-hotspotd` (`PR_SET_PDEATHSIG`); before every
  change the journal (`/run/flip-hotspot/journal`) records what undoing it needs; it is only ever replaced whole
  (the shared atomic writer). Each one-shot step runs in its own process group, recorded as
  `step-<group>.sid` (the supervisor's session) by the step's process before it can start anything, and dropped
  when the step ends by itself. `flip-hotspot recover` (at boot, before every start, by stop, and by a start whose
  supervisor died without a word) first ends what is left of any recorded group (TERM, 3 s, KILL; only members
  verified in the recorded session, never its own group), so no command of a dead owner changes the machine behind
  it; then undoes every kind of thing whatever the journal
  says: kills hostapd/dnsmasq by pidfile (checked against `/proc/<pid>/comm`), removes the chains, jumps and rule,
  flushes `ap0` and powers the radio off if `ap0` exists or the journal says the radio was ours, releases contexts
  journalled as "ours", restores `ip_forward` and station Wi-Fi from the journal. What it could not give back (a
  release flip-data refused, an `ip_forward` restore that failed, the radio, or everything while a recorded group
  would not end) stays in the journal and recover answers `busy`: a start is refused (`busy`) rather than replace
  that journal, and the next recover retries exactly that. Station Wi-Fi is asked back once, never by a retry.
  Stock keeps its tethering state in system_server's memory (Tethering/IpServer, SoftApManager; what stock does
  when that owner dies is not traced here); this owner is a separate process, so what its death leaves is
  recorded and replayed instead. Power loss clears `/run` and all
  kernel state at once; Wi-Fi rejoins at boot through the existing `autostart-wifi` flag: the hotspot's own
  `flip-wifi up/down/reconnect` (`FLIP_HOTSPOT_INTERNAL=1`) leave the saved choice alone (stock
  `tf_wifi_saved_state`). The `flip-hotspot` init script recovers only when `/run/flip-hotspot` exists (it cannot
  after a boot).

### 3.6 Station Wi-Fi interplay (stock: exclusive)

Hotspot on: station Wi-Fi off, remembered; hotspot off (any reason): station Wi-Fi back if it was on. The user
turning Wi-Fi on while the hotspot is on stops the hotspot first (stock: exclusive): `flip-wifi up`, `reconnect`,
`connect` and `join` run `flip-hotspot stop` first while the hotspot is on or starting (`hotspot-owner`: a live
`flip-hotspotd` in `supervisor.pid`, or `start.lock` held), before taking their own lock; `scan` is refused while it
holds the radio. The hotspot's own calls carry `FLIP_HOTSPOT_INTERNAL=1`: never redirected, and the saved Wi-Fi
choice stays as it was. `flip-settings-info` reports Wi-Fi off and `hotspot_on 1` while it runs.

Airplane mode (stock `ActiveModeWarden`: "Airplane mode toggled, shutdown all modes", which stops the soft AP; it is
not restored when airplane mode ends): `flip-flight on` turns the hotspot off before it releases data and turns RF
off; `flip-hotspot start` is refused (`airplane`) while the saved choice is on, and the page shows the switch
disabled with "Airplane mode" (stock TctSettings ignores the switch then).

### 3.7 Cost against the budgets (AGENTS.md)

| Budget | Effect | Status |
|---|---|---|
| Idle RAM ≤ 160 MiB, wakeups < 5/s screen-off | none while off (no process) | by design |
| While on | hostapd + dnsmasq (Debian armhf, typically 1–3 MB RSS each) + `flip-hotspotd` (C; host x86-64: RssAnon 148 kB, 0 wakeups idle; the Python supervisor it replaced) | **not measured on the phone** |
| Wakeups while on | `flip-hotspotd`: 0 between events (host-measured); hostapd: its own eloop timers (station inactivity polls, default 300 s per station); dnsmasq: lease expiry only | host-measured / estimate |
| Disk | Debian `hostapd`, `dnsmasq-base`, `iptables` (legacy binaries) are in `build/configure-rootfs.sh` EXTRA_PKGS; installed size to be read with apt when the image is next built (and on the phone with the live install) | **open** |
| Battery | AP keeps the radio on; stock tells users to keep the phone plugged in (`mobile_hotspot_help_message_summary`) | to measure |

### 3.8 What is deliberately different from stock (and why)

- Control characters are refused in the name (shown on screen, tab-separated output); stock accepts them.
- Password: printable ASCII only (hostapd refuses the rest); stock accepts any ASCII.
- The change confirmation is asked only when devices are connected; stock asks whenever the hotspot is on.
- Not modelled: "Hide my phone" (hidden SSID), Block/Unblock devices, Help pages, Data Saver (this OS has none),
  USB and Bluetooth tethering, the maximum-devices chooser on the page (the backend has
  `set max-devices`, default 10 as stock), a hotspot icon in the status bar.

## 4. Interface (Settings › Network › Hotspot)

Built only from shared components (`page_setting_row` + `page_row_keys`, `page_textarea`, `list_item` choice list,
`page_confirm_choice`, `page_info_row`, `page_empty`, toast); `tools/ui-component-lint.py`: hotspot.c 0 widgets, 0
styles. Rows: Hotspot (switch; "Turning on/off" while switching; the reason after a refused start), Name, Password
(shown, as on the phone the user reads it from; hidden for an open network), Security (WPA2-Personal / None, None
asks "No password?"), Connected devices (count while on; a page of name + address, "No devices" / "Hotspot off"),
Turn off when idle (5/10/20/30/60 min, Never). Editors hide Save until the value is valid (stock). Network page gets a
"Hotspot" row with "On" while on. Captures (light and dark) in `docs/ui/`.

# Mobile data as internet

With the stock one-connection-per-APN rule. Spec: [L-mobile-data.md](../../../docs/telephony/L-mobile-data.md).

## Design

| Piece | What |
|---|---|
| `tools/platform/mobile-data/flip-mobiled.c` | Resident C supervisor, 538 KB static ARM. It wakes only for inotify on its ten input files, each watched by name with the shared `build/tools/flip-file-watch.h` (`/etc/flip` switches, airplane, carrier.json; `/run/flip-modem.sock.status` and `.data-retry-reset`, which flip-rild makes at start; `/run/flip-data-default.json`, watched only while it exists, since only a step makes it; `/run/flip-wifi/network`; `/run/flip-device` tether and display), signalfd, its step's pipe, and one timerfd (CLOCK_BOOTTIME). It decides when the `default` context should be up and runs one-shot `flip-data` steps under a wake lock. **Wanted** means: Mobile data on, airplane off, SIM registered, not roaming unless Roaming is on, and Wi-Fi has no address. **Linger:** down 30 s after Wi-Fi has an address. **Down at once** when the switch goes off, on airplane, on SIM loss, or when roaming is not allowed. **No service:** the context is neither requested nor dropped. **Retries:** the step's answer (`retry MS` / `block`). A "block" waits for a change of radio adapter, SIM, registration class, carrier selection or switch, and all of those also reset the count. **Drop** (state file removed by `flip-data reconcile` on URC 1010): retry after the bundle's delay. **Hotspot on** (`tether` = 1): it owns the context and the supervisor does nothing. **Roaming switch change:** `flip-data settings` at once. **Stall:** ≥ 10 packets sent and none received over 6 min (1 min with the display on, or while recovering). Step 1 is `flip-data reconcile`, step 2 is down then connect. **Publishes** one word to `/run/flip-mobile-data`, only on a change |
| `data_connection.py` / `flip-data` | `connect default N` answers "ok MS", "retry MS [CAUSE]" or "block [CAUSE]" (stock rules: [L-mobile-data.md](../../../docs/telephony/L-mobile-data.md)). The `default` role also gets a **main-table default route at metric 600** (Wi-Fi's dhclient route is 0; the vendor IMS RA default is 1024) for each family. It writes **name servers** to `/etc/resolv.conf` (first line `# flip-data default`) only when no non-cellular default route exists. Release takes back only its own servers and route. MMS and DUN are unchanged (bound sockets only). Every route names the context's own address as its source (`src`): release keeps the link's addresses, and source selection would otherwise prefer an earlier context's /32 on the same link. `flip-data up` exits 3 with "no data plan" on #33. `flip-data settings` re-sends the data settings. The first attempt of a sequence clears the modem's per-APN throttle (stock's typed request, `AT+FLIPDATARESET`) |
| One connection per APN (`data_connection.up/down/reconcile`) | Stock `DcTracker.checkForCompatibleDataConnection`: a request is served by an active connection of another role whose APN setting can handle its type (`ApnSetting.canHandleType`: `(types & wanted) == wanted`; `dun`: the same setting, `ApnSetting.equals`). Each role's state file records the connection's APN type mask and a digest of its setting (no password). No second activation of an active APN (the modem refuses it: `AT+EAPNACT CAUSE: FFFF`, RIL 65535). **Reference counting:** a role releasing a shared connection removes only its own part (the internet role: main route and name servers); `AT+FLIPDATAOFF`, the table, the rule go with the last role; a failure while joining never touches the other role's table. A different APN for the role (Verizon VZWAPP) gets its own connection |
| `flip-rild` (`build/tools/rild-data-retry.h`) | `AT+FLIPDATARESET="<apn>"` issues stock's typed RFX 53015; URC 3059 (RFX 53035) rewrites `/run/flip-modem.sock.data-retry-reset`, which ends the supervisor's block or wait |
| `flip-carrier` | an override keeps the database's spelling of an APN it names |
| `flip-wifi-event` | on DISCONNECTED with no association, it now gives the address up, as stock IpClient does. Before this, the lease's default route (metric 0) stayed in front of mobile data out of range, until dhclient gave up |
| Settings › Network › Mobile network | **Mobile data** switch (`/etc/flip/mobile_data`, default on) and **Roaming** switch (`data_roaming`, default off). Turning roaming on asks "Allow data roaming?" (stock RoamingPreferenceController asks; turning it off does not). Under the switch, "No data plan" (#33) or "Unavailable" (blocked), and nothing otherwise. Both come from an attempt, so they appear only after the supervisor has tried with Wi-Fi off; with Wi-Fi up the line is empty. The network's verdict (an ESM cause, 1-255) is kept for the same carrier selection (content of `carrier.json`: SIM fingerprint and APNs): a later local refusal (the modem's own throttle, `CAUSE: FFFF`, or no cause) after airplane mode, a re-registration or an adapter restart still says "No data plan"; a success or another SIM/selection ends it. `flip-data`'s own lines (the modem retry-count reset and its refusal) go to the same log |
| Hotspot | new reason `no-plan` ("No data plan") when flip-data exits 3 |
| Boot | `/etc/init.d/flip-mobile-data` after flip-radio; `build-all.sh` builds `flip-mobiled`; `tools/install/manifest.txt` installs it and enables the service (image and deploy) |

## Proof (host only, 2026-11-19, `9a2e72a` + the integration)

"Without the rule" means the test files run against the rebased supervisor without the one-connection-per-APN
change. On `9a2e72a` itself the new suites cannot run at all (no supervisor, no resolver fixture).

| Check | Result |
|---|---|
| `tests/test_mobile_data.py` | **34 OK** (21 of the supervisor + 13 for one connection per APN). Without the rule: 11 of the 13 fail, plus the main-route test (no `src`); the 2 that pass are guards that must hold on both (a separate MMS APN gets its own connection; a dropped connection is never joined) |
| `tests/test_data_profile.py` | **23 OK**. Without the rule: 1 fails (releasing the internet role of a shared context left its main route and name servers) |
| `tests/test_rild.py` | **63 OK** (typed 53015 and URC 3059 included) |
| `tests/test_wifi_event.py`, `test_carrier.py`, `test_data_response.py` | 15, 30, 8 OK |
| `tools/platform/mobile-data/test_mobiled.py` (the real daemon, times divided by 100) | **19 OK**, three consecutive runs |
| `tools/platform/mobile-data/mutate.py --jobs 3` | control passes; **63 mutants (24 C, 39 Python), 63 killed** (12 new for the rule, reference counting and `src`) |
| Hotspot | `test_flip_hotspot` 52 OK, `test_hotspotd` 34 OK; `hotspot/mutate.py` **58 of 58 killed**, `hotspot-native/mutate_native.py` **52 of 52 killed** |
| Data, carrier, MMS, Wi-Fi, init | `test_carrier_runtime` 9, `test_carrier_restore` 1, `test_carrier_pack_lifecycle` 28 (1 skipped), `test_live_sim_restore` 9, `test_device_state` 26, `test_wifi_hotspot` 9, `test_wifi_backend` 29, `test_wifi_lifecycle` 20, `test_init_services` 22, `test_rootfs_provisioning` 24; `tools/telephony/mms` 28 + 4 + 10 + 5, `test_flip_carrier_ia` 9, `test_flip_sim_watch` 14, `test_cme_cause` 6, `test_carrier_config` 8: all OK |
| Install | `tools/install/test_install.py` 18, `phone-drift/test_drift.py` 7, `fresh-release-image/test_fresh_release_image.py` 16 OK (the manifest lists `flip-mobiled`, its service and its two settings) |
| Shared writer | `tools/test-all.sh atomic-file`: 107/107 host and 107/107 ARM (qemu) after the staging-name format change |
| UI | `tools/ui-*-test.sh` **16 of 16** exit 0; `tools/ui-checks.sh` **0 findings**; journeys `--app settings` **7 PASS**; `make -C build/gui` builds |
| Copy-paste gate | `tools/dup-lint.py` exit 0 (baseline untouched) |
| Builds | `tools/build-stock-radio.sh` (bionic, `-Werror`): `libflip-rild.so` 170 852 B; ARM `flip-mobiled` (the `build-all.sh` line, `-Werror`) 538 608 B static |
| Captures | 800-811 (light and dark) rendered on this tree and checked by eye; 75 is superseded by 800 and deleted |

## Phone checklist (coordinator)

Prepare: deploy, run `/etc/init.d/flip-mobile-data start`, and use a data-provisioned SIM.
"Log" means `dmesg | grep flip-mobiled`.

| # | Do | Pass when |
|---|---|---|
| M0 | First, the throttle reset. After an FFFF refusal: `flip-modem at 'AT+FLIPDATARESET="VZWINTERNET"'`, then one `flip-data up default` | the reset answers `OK`; the vendor log has the typed reset (no "EDRETRY command returns ERROR"); the attempt then logs a real cause (`CAUSE: 21` on the US Mobile line) or succeeds, **not FFFF**. Also watch for `+FLIPDATA: modem data retry count reset` in `/run/flip-modem.events` (URC 3059) at any time; `/run/flip-modem.sock.data-retry-reset` then changes |
| M1 | Wi-Fi off (`flip-wifi down`), screen on | within 10 s of registration: `cat /run/flip-mobile-data` says `connected`; `ip route` has `default dev ccmniN metric 600`; `/etc/resolv.conf` starts `# flip-data default`; `ping -c3 8.8.8.8`, `getent hosts debian.org`, `curl -sI https://deb.debian.org` work; IPv6 too where the APN gives it (`ping -6`) |
| M2 | Wi-Fi on (`flip-wifi reconnect`) | traffic on wlan0 at once (`ip route get 8.8.8.8` says wlan0); `/run/flip-mobile-data` says `wifi`; the context is released between 30 and 35 s later (log; `/run/flip-data-default.json` gone; the metric-600 route gone) |
| M3 | walk out of Wi-Fi range (or switch the AP off) | wlan0 loses its address on the disconnect; mobile data is up within 10 s; DNS works |
| M4 | Airplane on, then off | on: the context is released and the word is `airplane`; off: connected again with no action |
| M5 | Settings › Network › Mobile network › Mobile data off, then on | off: released at once; on: connected |
| M6 | Roaming switch on | the question appears; Allow; the log has no settings error; `AT+FLIPDATASETTINGS` sent with roaming 1 (radio log) |
| M7 | MMS: send and receive with Mobile data on, with it off, and while on Wi-Fi | all three work. Separate MMS APN (Verizon VZWAPP): `/run/flip-data-mms.json` names another `cid`/`ccmniN` than `/run/flip-data-default.json`; shared APN: the same `cid`, and the radio log has no second activation |
| M8 | Hotspot start with Wi-Fi off and mobile data up | starts; the laptop browses; after stop, mobile data is still `connected` |
| M9 | A SIM the network answers with #33 (today: the US Mobile line) | `/run/flip-mobile-data` says `no-plan`; Settings shows "No data plan" under Mobile data; the hotspot switch says "No data plan"; the log shows either one attempt then "no retry until …" (the modem's never-retry; seen on the handset 2026-11-19) or retries at about 5, 10, 20 … s, never a busy loop. After airplane off: one fresh attempt, the log has "flip-data: modem retry count reset for <APN>" (or "… refused"), and the word stays `no-plan` even if that attempt is refused locally (`CAUSE: FFFF`) |
| M10 | Stall: `iptables -I INPUT -i ccmniN -j DROP` with traffic running, display on | about 1 min later the log has "data stall … step 1"; 1 min later step 2 (down and connect); remove the rule |
| M11 | Idle, screen off, Wi-Fi on, 10 min | `grep ctxt /proc/$(pidof flip-mobiled)/status` changes by no more than a few; RSS recorded |
| M12 | The data-provisioned Verizon SIM: M1-M3 | record the CAUSE of any refusal from the vendor log (`CAUSE:`); compare with the US Mobile line's #33 |
| M13 | A line whose internet and MMS APN are the same row (the 4058W reporter's AT&T MVNO, `ereseller`): data up (M1), then send and receive an MMS; then `flip-data down default` while an MMS is being fetched; then data up again | MMS works with data up and the vendor log has no `AT+EAPNACT CAUSE: FFFF`; `flip-data-mms.json` has the default's `cid`; after the default's release the MMS completes, `ip route` has no metric-600 route, `/etc/resolv.conf` is back to the mark line, the context is released only after the MMS role (`AT+FLIPDATAOFF` once); `ip route get 1.1.1.1 oif ccmniN` shows `src` = the address in the state file |

## Not covered (say it before anyone calls it done)

- **The modem's typed requests are unverified on the handset.** It is not known whether the vendor accepts
  RFX 53015 from the adapter's direct call (53014 works this way), or whether URC 53035 really arrives as 3059.
  Checklist M0 checks both.
- **Nothing ran on the phone.** The routing and resolver behaviour on the handset, URC 1010 drops, real stall
  recovery, RAM and wakeups are unmeasured.
- **Stall steps 3 and 4 are not implemented.** Stock's step 3 is re-register (get/set the preferred network type)
  and step 4 is a radio restart. After step 2 the supervisor starts over at step 1.
- **Metering** (spec row) is not done: the data-usage counter (`tools/ux/datausage`) is not integrated anywhere yet.
- **Simplifications against stock:**
  - Only the selected default APN is tried. Stock walks a waiting list of every default-capable APN, with
    `carrier_data_call_apn_delay_default_long` between APNs.
  - The ONLY_IPV4/IPV6 "retry once with that protocol" is not done; the modem handles 50/51 itself, not verified.
  - MTK's VZW retry-restrict (cleared by the modem's retry-count-reset URC) is not modelled. "block" waits for
    the changes listed in the design instead.
  - Wi-Fi is treated as preferred once it has an address; there is no captive-portal validation.
  - There is no data activity icon in the status bar.
- **Timer clock.** The retry and stall timer is CLOCK_BOOTTIME (non-wakeup): a retry falls due but waits for the
  phone's next wake. It was not checked whether stock's reconnect alarm is a wakeup alarm.
- **Wakeups.** The supervisor wakes for each rewrite of `/run/flip-modem.sock.status` (registration and signal;
  flip-rild skips unchanged ones). Other files never wake it, with one exception: while one of its inputs does not
  exist (by default `/etc/flip/mobile_data`, `data_roaming`, `flight_mode`; `tether` in the device directory;
  `/run/flip-wifi/network` while Wi-Fi has no address), a file created or renamed into that directory wakes it
  once. Those directories are written rarely. M11 measures this.
- **The cellular links' router advertisements** (the IMS context's RA default on ccmni0) no longer route main
  (`flip-cellular-ipv6`): the only cellular IPv6 route in main is the internet context's metric-600 one.
  While both exist (the 30 s linger after Wi-Fi is back), it is ahead of Wi-Fi's RA IPv6 default (metric 1024).
- **No CLAT**, so IPv6-only APNs give no IPv4 internet.
- **Hotspot with Mobile data off:** the hotspot still brings the context up itself; stock would have no upstream.
- **Hotspot `no-plan`:** `LinuxSystem.bearer_up`'s exit-3 path is not unit-tested (the suite uses its fake
  system). `flip-data`'s exit 3 is tested.
- **User data to the modem** stays on even with the switch off, so that MMS works; the internet context is simply
  not requested.
- **One connection per APN, not on a handset.** The rule and its reference counting are host-tested against a
  modelled modem (one activation per APN). Whether this modem, like stock's, also returns the existing CID for a
  `dun` request on the default's APN is unknown; the rule makes it irrelevant. Not modelled: stock's "activating"
  connection as a potential match (our activations are serialized by one lock, so none is ever in progress for
  another role), the MTK "SSC mode 3" exception (5G only).
- **Stall recovery while MMS shares the connection:** step 2 (down then connect) releases only the internet role's
  part and joins the same connection again, so it does not re-establish the bearer until the MMS role lets go.
- **Link addresses after release** stay on the `ccmniN` link (vendor-owned link state; a blanket cleanup failed
  live on 2026-11-17). Routes name the live context's address as source, so they are never used for our traffic,
  but they accumulate until the link is reused or reset.
- **State files from before this change** carry no APN types: such a connection is not shared until it is set up
  again (the next activation of the same APN can then be refused by the modem once).

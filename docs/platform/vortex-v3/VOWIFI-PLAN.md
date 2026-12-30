# Wi-Fi calling (VoWiFi) on the Vortex V3: plan

Status 2026-12-23: plan, with the fields of the modem's Wi-Fi commands. Nothing of this runs on the phone yet. Bench results: VOLTE-BENCH.md, "Wi-Fi calling daemons"
(epdg_wod, charon and wfca run, the tunnel completes against a stand-in gateway, registration and a call over it).

## What stock does (read from the stock firmware)

Three parts, all stock vendor programs or the modem, as for VoLTE:

1. **The modem decides** when IMS goes over Wi-Fi, from what the phone tells it about Wi-Fi. Stock's radio library
   (`libmtk-ril.so`, `RmcMobileWifiRequestHandler`) sends these, with the formats found in the library:

   | Command | Format | Sent by stock for |
   | --- | --- | --- |
   | `AT+EWIFIEN` | `="<if>",<n>` or `="<if>",<n>,<n>` | Wi-Fi on or off (`setWifiEnabled`) |
   | `AT+EWIFIASC` | `="<if>",<s>,"<s>","<s>","<s>",<s>,"<s>"` | associated network (`setWifiAssociated`; it adds the Wi-Fi type from `vendor.test.wifi.type`, default `802.11n`, and the MTU from an ioctl on `wlan0`) |
   | `AT+EWIFISIGLVL` | `="<if>",<n>,"<s>"` | signal (`setWifiSignal`) |
   | `AT+EWIFIADDR` | `="<if>","<s>","<s>",<s>,<s>,"<s>","<s>",<s>,<s>` | addresses (`setWifiIpAddress`) |
   | `AT+EWIFINATT` | `="<s>",<s>,"<s>",<s>,"<s>",<s>` | NAT keep-alive (`setNattKeepAliveStatus`) |
   | `AT+EIMSGEO` | 16 fields | location for emergency calls (`setGeoLocation`) |
   | `AT+EIWLPING`, `AT+ESCREENSTATE`, `AT+ELOCAEN`, `AT+EIMSAID`, `AT+EWFCP=<n>`, `AT+EIMSWFC=<n>` | | ping result, screen, location setting, emergency address id, Wi-Fi calling preference, Wi-Fi calling on/off |

   What each field holds, from stock's Java Wi-Fi offload service (`mediatek-wfo-legacy.jar`, `WifiPdnHandler`;
   read with jadx on 2026-12-23, owner's OK; nothing of it is in Git):

   | Command | Fields, in order |
   | --- | --- |
   | `AT+EWIFIEN` | `"wlan0"`, Wi-Fi on (0/1; 0 also when the carrier does not allow Wi-Fi calling in airplane mode and airplane mode is on), cause bits: 16 airplane mode synced at start, 8 airplane mode on, 4 always set, 2 Wi-Fi on, 1 Wi-Fi calling switched on (`persist.vendor.mtk.wfc.enable`) and airplane mode on and no emergency call |
   | `AT+EWIFIASC` | `"wlan0"`, associated (0/1; 0 without an SSID), SSID, access point's MAC, MTU (1500 when unknown), the phone's Wi-Fi MAC; the radio library adds the Wi-Fi type |
   | `AT+EWIFISIGLVL` | `"wlan0"`, RSSI in dBm, SNR (stock always sends 60) |
   | `AT+EWIFIADDR` | `"wlan0"`, IPv4 address, IPv6 address, IPv4 prefix length, IPv6 prefix length, IPv4 gateway, IPv6 gateway, DNS server count, the DNS servers as `"a","b"` (`""` with none) |
   | `AT+EWIFINATT` | `"wlan0"`, keep-alive on (0/1), source IP, source port, destination IP, destination port |
   | `AT+EIWLPING` | the modem's ping request id, latency in ms, packet loss (stock sends 50 ms and 0 while connected) |
   | `AT+EIMSGEO` | account, broadcast flag, latitude, longitude, accuracy, method, city, state, ZIP, country code, Wi-Fi MAC |

   When stock sends them: on each change of Wi-Fi on/off, association, addresses and signal (`WifiPdnHandler`,
   from Android's Wi-Fi and connectivity callbacks), and at the radio's start (`setWifiEnabledWithSyncAPMode`). The
   modem answers with its own reports, which stock acts on: signal thresholds it wants reported, Wi-Fi PDN activation
   and errors, handover between LTE and Wi-Fi, rove-out, location requests, NAT keep-alive requests, ping requests,
   and Wi-Fi lock requests. Our side (step 1) does the same from NetworkManager.
2. **The tunnel**: `epdg_wod` talks to the modem on `/dev/ccci_woa` (text messages, VOLTE-BENCH.md), runs strongSwan's
   `charon` for IKEv2/EAP-AKA to the carrier's ePDG, and makes an XFRM interface on `wlan0`. Needs `iptables`
   (Debian: the nft variant) and stock's CA certificates from the vendor partition. On the phone its tunnel is plain
   XFRM policies and SAs (no XFRM interface), the outer packets marked 0x30000.
3. **The audio**: `wfca` moves the modem's finished RTP packets between `/dev/ccci_imsa` and the sockets `volte_ua` gives it.

## Steps, in order (each verified on the phone before the next)

1. Done 2026-12-23: `vortex-wifi-calling` sends the Wi-Fi commands from NetworkManager's state (dispatcher and
   the plugin's socket); host test `test-vortex-wifi-calling.sh`. Still to do: the modem's Wi-Fi reports.
2. Kernel: done in #180 (2026-12-23): XFRM interfaces, nft's xtables compatibility, TCPMSS, as modules; the IPsec
   algorithms were already there.
3. Done 2026-12-23: `vortex-ims` starts `epdg_wod` (which runs `starter`, `charon`, `stroke`) and `wfca` with the
   other programs when `/etc/flip/wifi_calling` holds 1; `iptables` in the image, run through Android's wrapper names
   as Debian's nft variant. On the phone: after a reboot `epdg_wod` reaches "Daemon & Adpt are ready" with the modem,
   makes its `oem_epdg_*` chains, VoLTE stays registered. `epdg_wod` starts once per modem run: started again, the
   modem reports it as still there (`wostatusget:1,1`) and it asks for a modem reset and exits (stock's init resets
   the modem then). So `vortex-ims` starts it only once per run of `vortex-modem` (its invocation id), and both are
   optional in `ims-run`: their end leaves VoLTE running. A restart of the IMS service was checked on the phone: VoLTE
   back, `epdg_wod` skipped. Not done: what to do when it ends in a run (Wi-Fi calling then waits for a modem restart).
4. Partly done 2026-12-23: the Settings switch "Wi-Fi calling" under VoLTE (off by default) writes
   `/etc/flip/wifi_calling`; `vortex-wifi-calling` (its path unit) gives the modem Wi-Fi's bearer in `AT+EIMSCFG`
   (third value, stock `triggerImsCfg`; the plugin and `vortex-ccci-at.py` at radio start too; the modem passes it on
   to `epdg_wod` as `woimscfg`, seen on the phone) and starts the IMS programs again with Wi-Fi calling's own when they
   may. The modem's location request `+EIMSGEO` (stock `WfcLocationHandler`) is answered as stock does with no
   location: the country of the network's MCC, no coordinates, the Wi-Fi MAC (host-tested; the request was seen once on
   the phone, before the answer existed).
   - `AT+EIMSWFC` (stock `requestSetWfcEnabled`) is **never sent**: this modem does not answer it by itself (its OK came
     only when ModemManager gave up at its 30 s timeout), it holds the AT port meanwhile, and retried by the first
     version on every Wi-Fi event it ended in a modem assert (`atp_other_funcs.c` line 145, then the watchdog; the phone
     was restarted). After one `AT+EIMSWFC=1` the modem did pass the Wi-Fi network's name and access point on to
     `epdg_wod`, so it is the switch stock uses; what it waits for before answering is not known.
   - `AT+EWFCP` (preference): stock's mapping (`MtkImsConfigImpl.setWfcMode`): Wi-Fi only 3, cellular preferred 2,
     Wi-Fi preferred 1. Not sent by this OS yet.
   - In airplane mode with Wi-Fi on (cause 15) the modem did not attach to the ePDG (`woattach` never came).
   - From the modem firmware (2026-12-23; symbols in artifacts/vortex-v3-volte/derived): `+EIMSWFC` is a VDM
     command with no response message (its table entry has none), and VDM only stores the switch
     (`vdm_ads_rcv_ctrl_ads_cmd_wfc_switch_ind`): the modem never sends a final result, so the OK seen was the one
     that comes when the next command arrives. Sent with a 5 s wait and then any command, the port carried on (once
     in each mode, no assert). `AT+EIMSGEO` is parsed as two integers, three decimals and five strings
     (`atp_iwlan_eimsgeo_req_func`); the country is compared without case with the MCC's
     (`wans_wlan_rb_location_optr`, from `ims_rat_barring`), so the answer's country matters. WLAN for IMS on a
     T-Mobile profile is allowed by the third `AT+EIMSCFG` value (`wans_ims_wlan_optr` reads it). The other checks in
     `ims_rat_barring`: flight mode, Wi-Fi switched on (`AT+EWIFIEN`'s two values), roaming, VoPS, the location,
     "WFC allowed", DPD.
   - Seen on the phone with all of that sent and Wi-Fi preferred (`AT+EWFCP=1`): the modem asks for the location
     after each IMS registration, gets the answer (OK), gives `epdg_wod` the SIM's identities, the PLMNs and the IMS
     settings, and stays on LTE; `epdg_wod` reports that charon is not running (it starts strongSwan's `starter`
     itself on an attach). In airplane mode (`AT+EFUN=0`) with Wi-Fi on, the modem sends no IMS report at all.
     Next: stock's own sequence for flight mode with Wi-Fi calling (whether it keeps IMS up with `EFUN=0`), and
     the modem's trace (the `kal_prompt_trace` lines above name each barring) if a CCCI log channel can be read.
   - `vortex-wifi-calling` sends each command only when it differs from what this run of the plugin was last told:
     the dispatcher runs it on every DHCP renewal, about once a minute on the test network (on the phone).
   - Not done: the row's state (owner request, 2026-12-23: like VoLTE's) and the status bar's mark, which need the
     modem's report of IMS over Wi-Fi; the preference.
   - Findings of 2026-12-23 (on the phone, read-only unless said):
     - `AT+EIWLCFGGET="<name>"` reads the modem's Wi-Fi offload settings and answers at once (133 names answer;
       the names are the `wans_*` strings of md1rom). Nothing there bars Wi-Fi: no location barring, no Wi-Fi
       roaming barring, rove thresholds -70/-80 dBm (the test network reports about -49).
     - Stock always tells the modem the Wi-Fi calling preference: `AT+EWFCP=` 1 Wi-Fi preferred, 2 cellular
       preferred, 3 Wi-Fi only (MtkImsConfigImpl.setWfcMode maps Android's 2/1/0 to them). This OS never sent it;
       sent, the IMS programs ask the modem for the IMS PDN at once. `AT+EWFCP?` holds the AT port: never query it.
     - Every such request is refused by the modem (volte_imsm: `PDN_ACT_REJ_RSP`, cause 31) in airplane mode with
       Wi-Fi on, and also with the radio on and `AT+EWFCP=3` (Wi-Fi only): so it is not airplane mode that bars
       Wi-Fi. `epdg_wod` is never asked to attach. `AT+EWIFIEN` sent again after the radio went off (the modem's
       "RF off for flight mode" bars WLAN until the Wi-Fi report, `wans_set_phone_state`/`wans_set_wifiui_state`)
       did not change it.
     - `AT+EIMSWFC=1`, sent once by hand with the next command right after it, crashed the modem a few minutes
       later at the next radio change (ASSERT atp_other_funcs.c:145, as on 2026-12-22): it stays out, by hand too.
       The modem's "WFC allowed" check (`ims_wlan_wfc_allowed_sta` in `ims_rat_barring`) is the lead: what stock's
       `AT+EIMSWFC` sets, and whether another command or channel sets it.
     - Gaps found: after a boot in airplane mode ModemManager never gets the modem (`vortex-modem` hands it over
       only with the radio on), so nothing of IMS runs until airplane mode is switched off; and then VoLTE does
       not register until it is switched off and on (`vortex-volte apply`). Both closed 2026-12-23: in airplane mode
       the SIM is started with `AT+CFUN=4` (radio off, as the stock RIL) and ModemManager gets the modem, disabled;
       on the phone the IMS programs then run and ask for Wi-Fi in airplane mode (refused 31, as above), and after
       airplane off VoLTE registered within 15 s with no further step.
     - The way to see the modem's own reason is its trace (`kal_prompt_trace`, CCCI channel 42/43, `ttyC1`): the
       driver can open it (`md_log=1`), and it is silent: stock's `emdlogger1` starts logging through the CCB
       shared-memory buffers with a filter file and the DHL protocol, not built here.
   - Findings of 2026-12-23, later (on the phone):
     - `AT+EIWLPLEN=1` (stock, every start) turns on the modem's RAT priority report `+EIWLPL: "notify","<APN type>",
       a,b,c,"<order>"`: with Wi-Fi only it says IMS over `wifi`, with Automatic it moves between `cellular > wifi` and
       `wifi > cellular` with the signal. The value is kept by the modem across restarts; `AT+EIWLPLEN=0` made it refuse
       the IMS PDN on LTE as well (VoLTE outage, fixed: sent at every start, never 0).
     - Stock opens the IMS PDN from the phone side: on `+EIMSPDN: "notify"` its ImsDataSynchronizer asks Android for the
       IMS network, the data framework sends `AT+EAPNACT=1,"<APN>","ims",<interface>` and the modem picks the access
       from its priority list, then `"confirm"`. We confirm at once and let the modem open it itself, which works on LTE
       only. `AT+EAPNACT=1` for the IMS APN by hand was refused (`+CME ERROR: 5841`, the modem data layer's default
       error) in airplane mode and with the radio on, also with the modem's `+EIMSPDN: "notify"` left unanswered while
       it was sent (a test build of the plugin held the answer; transport interface 1 and 100 tried), so the waiting
       request is not what it lacks. The IMS APN entry itself is set at every start (`vortex-ccci-at.py`, stock's
       `AT+EAPNLOCK`/`AT+EAPNSET` sequence). `volte_imcb` asks with `access_rat_type` 0 and its RAT stays LTE's (3) in
       airplane mode: next, what tells it Wi-Fi on stock.
     - In airplane mode with Wi-Fi the modem asks for the phone's location (`+EIMSGEO: 0,1,0,0,0,"",...,<confidence>`),
       which stock's WfcLocationHandler answers (a network fix, else the country alone). The modem's parser
       (atp_iwlan_eimsgeo_req_func) takes `AT+EIMSGEO=<account>,<broadcast>,<lat>.<f>,<lon>.<f>,<acc>.<f>,"<method>",
       "<city>","<state>","<zip>","<country>"`. Answered with the country only it says OK, and its IMS priority report
       then goes from `wifi` to `null`: the answer is read and the decision redone (wans_set_eimsgeo, wans_rpl_gen), but
       Wi-Fi is then barred. Its rules include a flight-mode bar of WLAN (ims_wlan_flight_mode_bar) and country lists.
     - With the radio on and "Wi-Fi calling only" (`AT+EWFCP=3`) the modem's report says IMS over `wifi`, yet it never
       asks epdg_wod to attach (no `woattach`; epdg_wod starts strongSwan's starter only on an attach, so "charon not
       ready" is expected until then).
     - `AT+ECFGDRP` dumps the IWLAN runtime parameters by writing them to NVRAM: never sent.
     - Next: read the modem's own refusal reasons from its trace log (the md_log channel); the reasons are plain
       format strings in the modem image (dataasst_act_eapn, ims_rat_barring).
   - Modem trace log plan (2026-12-23): the modem logs only after the AP logger's handshake. Stock's `emdlogger1`
     (system_ext) talks to it through libccci_util's CCB calls: `/dev/ccci_ccb_ctrl` and the CCB DHL buffers
     (`CCCI_IOC_CCB_CTRL_INFO`, smem base and length ioctls, mmap, poll), as in the published eccci
     `port/port_smem.c`. Steps: (1) those char devices in vortex_ccci (module, no flash); (2) run stock `emdlogger1`
     in the vortex-ims root like the other stock programs, with stock's filter
     (`vendor/etc/firmware/em_filter_1_ulwctg_n.bin`); (3) decode the traces with the stock trace database
     (`vendor/etc/mddb`, MDDB_InfoCustomAppSrcP EDB: a CATD container whose second section is LZMA-alone without its
     size field; inside, an `LTED` table of trace names and their format strings).
   - Simpler than CCB: stock's engineering filter (`em_filter_1_ulwctg_n.bin`) is three ready DHL frames (magic
     `ACDBCFE5`, type, 16-bit length, payload, 16-bit check; its first frame carries the MDDB signature), so the plan
     is to write them to ttyC1 (driver option `md_log`) and read the trace stream (`scripts/vortex-mdlog-capture.py`,
     `scripts/vortex-ccci-module.sh mdlog on|off`). The driver also exposes stock's `ccci_md_log_ctrl` (UART1) and
     `ccci_mdl_monitor` under that option.
   - First try on the phone (2026-12-23, 13:34): with that driver build and `md_log=1` the modem failed handshake 1
     60 ms after its start (an answer without a valid feature query; boot stats 54430007 53320000). Rolled back to
     the previous module without the option and restarted: the modem started and VoLTE registered. Not known yet
     whether the new ports, the option, or chance caused it; next try is the option alone on the previous module.

   - Found on the PC (2026-12-23, evening): stock sends `AT+EEPDG=<isWfcSupport>` at every modem start
     (libmtk-ril RmcDcMiscImpl::init: `AT+EFD=0` when fast dormancy is off, then syncEpdgConfigToMd, then
     syncIwlanOperationModeToMd = `AT+EIWLPLEN`), and stock's vendor build.prop has `persist.vendor.mtk_wfc_support=1`, so
     stock always sends `AT+EEPDG=1`. Nothing here sent it. The modem routes it to its Wi-Fi offload module
     (`MSG_ID_ATP_WO_EEPDG_REQ`, `atp_wo_eepdg_req_struct` in the MDDB), the module that should send the tunnel request
     (woattach) the modem never sends. Now sent before `AT+EIWLPLEN=1` at boot and at radio on (commit below);
     host-tested, not yet on the phone. Other stock commands not sent here: `AT+EAPMODE` (with Wi-Fi on/off, only
     when the request carries a fourth value), `AT+EWOCFGSET`/`AT+EIWLCFGSET` (only from a carrier provisioning app),
     `AT+EWIFIMAC`, `AT+EWIFINATT` (NAT keep-alive, once a tunnel exists).
   - Tried on the phone (2026-12-23, 17:05 and after a restart at 17:12): by hand, then at the modem's start. VoLTE
     still registers; with Wi-Fi calling only the modem still reports IMS over `wifi` and never asks epdg_wod for a
     tunnel. Kept, because stock sends it. The modem's trace remains the way to its reason.
   - Modem trace, second day (2026-12-23 evening, on the phone): this morning's start failure with the log ports was
     not the ports. The driver had been built against an older kernel tree of the same release (#158) than the phone
     runs (#181, `#8 ... Dec 23 00:52`); it loaded, but with other struct layouts (an skb read back with length 0),
     so the modem's valid feature query (`49434343`, seen in the CCIF SRAM dump) was never taken. Built against the
     phone's tree, the modem starts with all three log ports and VoLTE registers. `scripts/vortex-ccci-module.sh` now
     refuses to install or load a build whose kernel build stamp is not the phone's.
   - The stock 4.14 port table (boot image) confirms the channels: `ttyC1` 43/42 queue 2, `ccci_md_log_ctrl` 8/6
     queue 1 (exception queue 6), `ccci_mdl_monitor` 95/94 queue 1. Stock's libccci_util names `/dev/ttyC1` as the
     logger's control port (USR_MDLOG_CTRL).
   - Still silent: the stock filter frames on ttyC1, then emdlogger1's SPLM requests (12-byte header 0x59, length,
     argument, message, token, XOR check; RESET_SPLM_STATE = 5 with 3, AP_LOGGING_IS_READY_V2 = 9 with the mode) on
     ttyC1 and on the control port: no answer on any channel, also with CCB reported unsupported to the modem
     (md_log now does that; the modem starts with it). Next: find which descriptor emdlogger1's splm_send_req
     writes to (function 0x46164) and what it waits for, or drive the CCB DHL control buffer as stock does.
   - The phone was put back on its own driver (no md_log) afterwards; VoLTE registered.
   - Modem trace working (2026-12-23, 21:27, on the phone): the driver's CCB log devices (stock's ccci_ccb_ctrl,
     ccci_ccb_dhl, ccci_raw_dhl, `md_log` only) and stock `emdlogger1` in a root of its own
     (`scripts/vortex-mdlog-stock.sh`); the modem logs with stock's filter at 30 to 60 KB/s and VoLTE stays up.
     `.muxz` logs: Snappy chunks, unpacked by `scripts/vortex-mdlog-decode.py`. First run with `AT+EWFCP=3`
     (Wi-Fi calling only), from the modem's string traces: WANS gets the preference (`wans_set_wfcpref_cfg`
     mode 0 = Wi-Fi only), bars cellular for IMS (`rat_barring op_8 md(0,0x1004) wlan(3,0x0)`), sends its priority
     list (`SEND_RPL type(2)`, `+EIWLPL "notify","ims",3,3,3,"wifi"`, `d2rm_rpl_update_ind` IMS: Wi-Fi), yet its
     Wi-Fi offload status stays 0 (`wans_wo_status_throttling: WO status(0)`, tunnel priorities 254) and no attach
     is asked of epdg_wod. Next: what sets WO status (epdg_wod's reports on the woa channel, or the AP's IMS PDN
     request over IWLAN after `+EIWLPL`), and an MDDB decoder for the index traces (most of the log).

   - The tunnel (2026-12-23, late, on the phone): from the decoded index traces, the modem keys its PDN table by
     `apn##index` and needs a "WLAN APN info" for IMS (`d2rm_parse_request_apn`), taken from the APN entry's
     `bearer_bitmask`: ours sent 0 (no networks), stock 0x7FFFFFFF. With stock's value, in airplane mode with Wi-Fi,
     `d2rm` picks RAN 2 (Wi-Fi) and sends `woattach` to epdg_wod. `AT+EAPNACT` is not needed. epdg_wod then failed
     (1041) on DNS: bionic resolves through netd's `/dev/socket/dnsproxyd`, which `ims-run` now serves. After that:
     IKEv2 with EAP-AKA up, `+woattach:0` (success), the modem's handover report (RAN 2), the IMS link on the Wi-Fi
     bearer's interface, REGISTER and its 401 challenge through the tunnel, AKA answered by the SIM.
   - Next (in progress): the second REGISTER is sent inside SIP's own IPsec (sec-agree) and is not answered. Its
     transport-mode policies come from `volte_stack` (libipsec_ims_shr `setkey_SP`); stock's `ipsec_mon`
     (vendor/bin, init `ipsec_mon.rc`) watches XFRM and makes the incoming ones two-layer (SIP's transport SA inside
     the tunnel's); the outgoing ones stay one-layer on stock, whose packets go to the IMS interface and come back
     through the ccmni driver's forward mode (ioctl 0x89F2), IP forwarding (`ndc ipfwd enable`) and a mangle mark rule.
     Our driver has no forward mode; the Linux way is a two-layer outgoing policy too. Done: `ims/ipsec-join.c`
     (ims-run's child with Wi-Fi calling) joins every direction in place; after a restart in airplane mode with Wi-Fi,
     IMS registered (200 OK). By hand first: copies with other priorities did not replace volte_stack's policies, whose
     selectors carry its pid as the user field; only a netlink update with the same selector does.
   - Done 2026-12-23: the reports were on; they arrived minutes late. ModemManager closes the AT port while the modem
     is disabled (airplane mode) and opens it only to write, so the modem's reports, and its requests to the tunnel's
     programs, waited in the kernel until it next wrote (caught with the driver's queue pointers polled every 0.2 s:
     read off the ring at once, seen by ModemManager minutes later). The plugin keeps the port open. Airplane on to IMS
     registered over Wi-Fi: 16 to 20 s (was 4 to 10 minutes).
   - Done: the VoWiFi mark. A start on Wi-Fi has no handover report; the IMS manager (`volte_imsm_93`) sends `+EWFC: 1`
     when IMS's connection comes up over Wi-Fi and `+EWFC: 0` when it goes. The mark is calls registered and that
     connection over Wi-Fi (or a handover's), told separately and in either order; reset at a new modem, not at each
     enable (IMS can stay on Wi-Fi when airplane mode ends). The status bar shows VoWiFi in airplane mode (on the phone).
   - Done: moves between Wi-Fi and the mobile network. The modem's network agent reports each one
     (`+EIF: <id>, ho, <cid>, <state 0 begin / 1 end>, <success>, <from>, <to>, <address type>[, <address>]`; RAN 1
     mobile, 2 Wi-Fi; `<id> % 100` is the interface) and stock answers every end with `AT+EIF=<id>, "ho", 1`
     (`NetAgentService::handlePdnHandoverControl`, `confirmPdnHandoverControl`); we never did, and after a few moves
     IMS stopped asking for its connection until a restart. Stock also deletes the tunnel's policies by the IMS address
     after a successful move to mobile (`netagent_io_flush_ipsec_policy`); here charon deletes them, and `ipsec-join`
     gives SIP's policies their own template back when the tunnel's go (a new tunnel takes them over). On the phone
     the move to mobile at airplane off (often failing once and succeeding at the modem's immediate retry) re-registers
     over LTE, 200 OK.
   - Open: with this code, after a restart, airplane on reached VoWiFi in 18 to 20 s in 4 of 5 cycles; once it took
     more than 90 s. The modem first tries to move IMS while the radio goes off (fails), Wi-Fi then drops and reconnects
     (airplane mode pauses it; the test turns it on again as a user would), the first attach is refused with error 1040
     and the modem retries; in the slow try no retry came in 90 s. What stock does to prompt it is not known yet.
   - 2026-12-24: the owner's call over Wi-Fi in airplane mode connected, no audio (`+EIMSRTPTO`). The modem's RTP
     does not cross the data links: `volte_ua` passes its RTP sockets to `wfca`, which relays them to the modem over
     `/dev/ccci_imsa` after the modem registers a downlink filter there ("Register wfc downlink filter"). On the
     phone the modem never sends that (strace, driver drop log); a forwarding attempt through the IMS link was wrong
     and reverted. Cause found the same night: the modem greets wfca once at its start, before our wfca has the port
     open; the driver now holds that greeting for it, and the owner's call had audio. Next: incoming calls over
     Wi-Fi, calls with the radio on and Wi-Fi preferred, a call moving between Wi-Fi and LTE.

5. Registration over Wi-Fi with the radio in airplane mode; then a test call to the approved number only.

Calling preference (owner request, 2026-12-23), one Settings choice in place of the Wi-Fi calling switch:
Automatic (cellular preferred, `AT+EWFCP=2`: Wi-Fi when the cell signal is weak or gone, airplane mode with Wi-Fi
included), Cellular only (Wi-Fi calling off), Wi-Fi calling while roaming (none at home, as Cellular only; `AT+EWFCP=1`
Wi-Fi preferred when roaming, from MM's registration state published as /run/flip-device/roaming), Wi-Fi calling only
(`AT+EWFCP=3`). Sent at every modem start and on each change (never asked: `AT+EWFCP?` holds the AT port); the row
shows what Wi-Fi calling does, else the preference; its page shows both. Done 2026-12-23: every choice made on the
phone by keys and the modem told as above; roaming itself not tried (no roaming SIM).

HD Calling (owner request, 2026-12-25) replaces that choice and the VoLTE switch: Enable (`volte`), Roaming Preference
(`calling_roaming`), Automatic Connection (`calling_automatic`) and Connection Preference (`calling_connection`). While
roaming, Roaming Preference decides; at home, Automatic Connection, or Connection Preference when that is off. What each
combination tells the modem is one table, `tools/platform/calling/flip_calling.h`, used by Settings, the
ModemManager plugin and (as `vortex-calling-mode`) the radio's scripts:

| | At home | Roaming, WiFi while Roaming | Roaming, Cellular while Roaming |
|---|---|---|---|
| Automatic Connection | cellular preferred (2) | Wi-Fi preferred (1) | Wi-Fi calling off (2 told) |
| WiFi Only | Wi-Fi only (3) | Wi-Fi only (3) | Wi-Fi calling off (2 told) |
| Cellular Only | Wi-Fi calling off (2 told) | Wi-Fi preferred (1) | Wi-Fi calling off (2 told) |

Without the new files the older ones are read (`calling_preference`, before it `wifi_calling`) and mean what they did,
except that Automatic is now Wi-Fi preferred while roaming; they are never changed, so an older interface finds its own.
Installed 2026-12-28: the modem is told the same mode as before; changes on the page are host-tested.

Not covered by this plan yet: emergency calls over Wi-Fi (never tested by rule), handover between LTE and Wi-Fi.

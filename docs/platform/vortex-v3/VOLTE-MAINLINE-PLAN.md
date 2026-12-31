# Voice over LTE on mainline: the stock IMS programs, then our own

Owner's order (2026-12-21): run the stock voice IMS on the phone as the reference for our own IMS (priority 4, after MTP with
USB tethering, the radio app and the hotspot). Prepared on the computer; nothing here has run on mainline yet.

Why it is needed: on T-Mobile the modem registers for texts only (`+CREG: 0,6`), with no 2G or 3G to fall back on, so calls,
call settings and service codes (`AT+ECUSD` answers `+CME ERROR: 30`) all need IMS. On the vendor 4.14 kernel the stock programs
ran and talked to the modem, but IMS did not register (VOLTE-BENCH.md, 2026-12-17).

## 1. Kernel: the modem's IMS channels (#174, on the phone since 2026-12-22)

The stock programs open these devices. Channels and queues are read from the stock 4.14 kernel's port table (the boot image in the
private inputs; all without a CCCI header, like `ttyC0`):

| Stock device | Our device | Channels (to modem, from modem) | Queue | Opened by |
|---|---|---|---|---|
| `ccci_imsc` | `/dev/vortex-ccci-imsc` | 54, 55 | 6 | `volte_imcb` |
| `ccci_imsv` | `/dev/vortex-ccci-imsv` | 52, 53 | 6 | (voice packets) |
| `ccci_imsa` | `/dev/vortex-ccci-imsa` | 56, 57 | 6 | `wfca` (Wi-Fi calling audio) |
| `ccci_imsdc` | `/dev/vortex-ccci-imsdc` | 58, 59 | 6 | |
| `ccci_imsem` | `/dev/vortex-ccci-imsem` | 101, 102 | 6 | **new** |
| `ccci_imsm` | `/dev/vortex-ccci-imsm` | 170, 169 | 1 | `volte_imsm_93`, **new** |
| `ccci_woa` | `/dev/vortex-ccci-woa` | 172, 171 | 1 | `epdg_wod` (Wi-Fi calling), **new** |

`ims_ports` now defaults to on: a device that is not open gets nothing queued, so they cost nothing until a program opens them.
An open device keeps at most 512 unread packets. `ccci_mdx_sta` (read by `volte_md_status`, which only sets
`vendor.volte_md_status=ready`) is not a channel; the property is set directly, as on the bench.

## 2. The stock programs under Debian

As `phone-services.sh` runs `ccci_fsd` and `ccci_rpcd` today: 32-bit, in a chroot in RAM, the vendor files read-only, the
property sink for `property_service`. Added for IMS: `volte_stack`, `volte_ua`, `volte_imcb`, `volte_imsm_93` (later `wfca`,
`epdg_wod` and `charon` for Wi-Fi calling), the IMS devices bound in as `/dev/ccci_*`, `/dev/socket/volte_*`, and the bench's
properties (`scripts/volte-bench/phone/start-ims.sh`). `volte_imsm_93` sets routes, so it needs `CAP_NET_ADMIN` in the phone's
own network namespace. Their logs hold SIM identities: kept in RAM, never in Git. These files stay private (`services.sh pack`).

## 3. The AT side, in our ModemManager plugin

The stock RIL's part, which the modem waits for: carrier profile (`AT+EDSBP=2`, then the SIM restarted), the APN table with the
`ims` entry (`AT+EAPNLOCK`, `AT+EAPNSET`), `AT+EIMSVOLTE=1`, `AT+EIMSCFG=1,0,0,0,1,0` (emergency IMS stays off),
`AT+EIMSPDN="onoff",1`, `AT+EIMS=1`, then answering each `+EIMSPDN: "notify",<a>,<b>,"ims"` with `AT+EIMSPDN="confirm",<a>,<b>`
and bringing up the IMS data link (`AT+EAPNACT`) the programs ask for. The untried combination from VOLTE-BENCH.md is the first test.
`+CIREG` and the modem's records (`md_monitor`, record 16820) say whether and why IMS refuses.

## 4. Checks, in order (each on the phone only with the owner's go-ahead)

1. **Done 2026-12-22:** #174 flashed; the seven devices exist, LTE, data and the modem as on #173, and `imsm` answers the version request as on 4.14.
2. **Done 2026-12-22:** the stock programs start (`scripts/volte-bench/phone/ims-mainline.sh`), get the version answer on `imsm` and exchange the SIM's and ISIM's data with the modem. Needed: a private `/dev` with nodes volte_imcb can open after it gives up root, and reads shorter than a message (fixed in the driver for the next kernel, in the shim for #174).
3. The AT sequence: `+EIMS: 1`, the IMS link, `+CIREG: 2,1,…`. No call is made.
4. With the owner's word only: a call, then the speech path (the kernel has no route from the modem's speech unit yet).
5. Record every message on `imsc` and `imsm` during registration (private) as the reference for our own IMS
   (`volte-re/IMS-REIMPLEMENTATION-SPEC.md` in the project library).

## Findings, 2026-12-22 (#174, on the phone)

- With every stock setup command sent (carrier profile from the SIM, APN table with `ims`, `AT+EIMSCFG=1,0,0,0,1,0`, `AT+EIMSVOLTE=1`,
  `AT+EIMS=1`, `AT+EIMSPDN="onoff",1`), airplane mode cycled and the SIM restarted once, the modem answers `+EIMS: 0` and never asks for an IMS
  bearer. `volte_imcb` and the modem exchange messages on `imsc` both ways (start-up, SIM and ISIM reads, cell state); the stack sees the cell as
  attached.
- `+ESBP:` went from `0,65535` to `0,8` after `AT+EDSBP=2`; whether the first field is the profile in use (still 0) is not known. Our driver sends
  profile 0 in the modem's boot data (`RTF_MISC_INFO_SBP_ID`); stock's `ccci_mdinit` takes it from its carrier properties. Tried with
  `vortex_ccci.sbp=8` (#175): the modem stops during its start (assertion, `mml1_rf_error_check.c:211`). It boots on 0 only; the SIM's
  profile comes at run time with `AT+EDSBP=2`. Not the cause.
- `AT+EIMSCFG?` stops the command port until a restart: never send it.
- Second lead: the modem's own status records (`md_monitor`, record 16820 `EM_IMC_IMC_INFO_IND`, `ims_support` at +28) say why IMS stays off.

## Findings, 2026-12-22 (#176, the stock RIL with binder)

- The stock RIL runs under Debian (`ims-mainline.sh ril`). Given every start request of the IMS service (IMS enable 53536, VoLTE 53509,
  IMS configuration 53513, bearer notification 53022, sent by RFX id) it sends the same commands as the list above; `+EIMS: 0`, no notify.
- The owner confirms stock Android had VoLTE on this phone with this SIM. The SIM's pack is OP08. Stock `ccci_mdinit` takes the boot SBP
  from `CXP_SBP` (absent in nvdata), `persist.vendor.mtk_usp_md_sbp_code` (absent in the stock property dump) or NVRAM `MD_SBP`, so stock most
  likely boots on 0 too and uses the dynamic profile (`persist.vendor.radio.mtk_dsbp_support=2`), as here. SBP is probably not the difference.
- Next: the modem's reason. `md_monitor` reads its records through CCB (`ccci_ccb_*`: `/dev/ccci_ccb_ctrl` ioctls and the CCB shared memory,
  `RTF_CCB_SHARE_MEMORY`, which vortex_ccci already sets up). A CCB control device in vortex_ccci (loadable, no flash) would let the stock
  `md_monitor` show record 16820 (`EM_IMC_IMC_INFO_IND`, `ims_support`).

## Finding, 2026-12-22 late morning: the sixth value of AT+EIMSCFG is the IMS switch

Read from the modem firmware with its symbol table (MIPS16e2; a small decoder in the scratch area, nothing tracked):
- `rmmi_eimscfg_hdlr` stores the first value (VoLTE) and the sixth in L4C's state, the sixth in the same byte as `AT+EIMS`.
- WANS relays the six values to IMC (`wans_update_imscfg` -> `wans_update_imscfg_to_imc`); the sixth lands in byte 11 of
  IMC's configuration message, which `imc_mngr_ims_cfg_ind_handler` stores as `ims_support`. Only when it is 1 does IMC
  send `+EIMS: 1` and power on (`imc_mngr_set_power_on`), which is what asks for the IMS bearer.
- We always sent `AT+EIMSCFG=1,0,0,0,1,0`, reading the sixth value as emergency IMS. That is why IMC stayed off: `+EIMS: 0`,
  no `+EIMSPDN: "notify"`, no registration. The TCL Flip's working stock trace sends `1,0,0,0,1,1`.
- Other facts checked on the way: the modem runs T-Mobile's profile dynamically (`AT+ESBP=7,"SBP_TMOUS_VOLTE_FT"` = 1),
  `AT+CEVDP?` = 3 (IMS preferred), `AT+CEMODE?` = 1 (voice centric); `AT+EIMS` and `AT+EIMSVOLTE` act only on a change.

Next, with the owner's agreement: send the sixth value as 1 on the bench, then check `+EIMS: 1`, the bearer request and `+CIREG`.

## Result, 2026-12-22 evening: switch on, IMS starts, its connection request is held

- Owner agreed to the sixth value 1. `+EIMS: 1` follows; IMC powers on; `volte_imcb` asks for the IMS PDN and `volte_imsm_93` sends
  `AP_ID_D2CM_ACT_DATA_CALL_REQ` (type `ims`, empty APN) on `ccci_imsm`. The modem's D2CM never confirms it (only `DATA_CALL_INFO_IND`
  "default"/"reuse"); after an abort it answers `pdn_count=0`, cause 31. The TCL Flip showed exactly this ("pending, netif201") until the stock
  RIL ran; here the stock RIL gives the same pending state once it has the APN table (and an immediate cause 31 without it).
- Ruled out on the phone: the IMS PDN itself (comes up by hand, IPv6 address by RA on `wwan0-1`), `AT+EPDN=<cid>,"ifst",0`, `AT+EAPNACT=3,<aid>`,
  `AT+EIAAPN` (re-attaches), the `pttyims` channel (`volte_imsm_93` makes it; the RIL opens it as `RIL_CMD_IMS`; nothing arrives on it here).
- Firmware: `mod_imsm` holds the request itself only for a test SIM (`imsm_uart_read_data`, `is_test_sim`); otherwise D2CM
  (`d2cm_imsm_act_data_call_req_custom`, then `dataasst_act_data_call`) owns it. Its blocking conditions include retry timers, "IA is ongoing"
  and D2AM's data-switch queue.
- Next: the stock RIL's NetAgent steps our plugin lacks (`AT+EIFCONFIG=3` capability sync, IPv6 `ipupdate`/RA confirmations) before the
  IMS request; then D2AM's data-switch state (`AT+EDALLOW`, as stock sends it, `2,<n>`).
- Emergency (read only): `+CNEM: 1,0,1` and `+CNEMS1: 1` (emergency bearer services on LTE), `+CEN1`/`+CEN2` numbers received.

## Result, 2026-12-22 night: registered (kernel #177, bench)

`+CIREG: 2,1,7` and SIP `200 OK` on the phone. What the stock RIL's NetAgent does and our stack did not:

1. `AT+EIFCONFIG=3` before IMS (capability sync).
2. On `+EIF: <id>, ifup, 2, <link-local bytes>` (the IMS PDN, IPv6 only): name the link `ccmni<id % 100>`, bring it up,
   add the link-local address from the report, wait for the global address from router advertisement.
3. `AT+EIF=<id>, "ipupdate", 2, "<16 bytes, XX:XX:...>"`. Only then does the modem's data manager confirm the IMS
   programs' `ACT_DATA_CALL_REQ`; registration follows (401 challenge, SIM AKA, IPsec, 200 OK).
4. The kernel needs IPsec (`XFRM_USER`, ESP, the 3GPP TS 33.203 algorithms) for the protected REGISTER.

Bench: `ims-mainline.sh ims` (steps 1 to 3). Next, in our own stack: the plugin does steps 1 to 3 itself (it already
sees and acknowledges the `ifup`), and the IMS switch in `EIMSCFG`; then a decision on keeping the stock IMS programs
(they work) or replacing them piece by piece. Untested: re-registration after its expiry, loss of LTE, airplane mode,
calls and texts over IMS (no test call or text without the owner's OK), the iif rules on `wwan*` against incoming SIP.

## Into our own stack (2026-12-22 night)

Done, on the phone: the plugin's IMS link step (`vortex-ims-link`), alternative names `ccmni<N>`, the IMS settings at
modem start and before radio on (behind `/etc/flip/volte`). Next, in order:

1. `vortex-ims.service`: the stock IMS programs started at boot from the phone's own stock partitions, mounted
   read-only (vendor_a and system_a in super, as the bench does), with `ims-run` and the shim built from this
   repository; nothing copied from a computer. Needs a build of the shim against the stock bionic libraries at build
   time (stock firmware input) or at first start on the phone.
2. Done, on the phone (2026-12-22): the VoLTE switch in Settings > Calls > HD Calling writes `/etc/flip/volte` (on by
   default, owner 2026-12-23: US networks have nothing older to fall back on); `vortex-volte.path` applies it while the phone runs (on: the IMS programs, then the
   radio off and on, the plugin telling the modem IMS is on before it starts; off: stock's two forms of IMS off, the
   programs kept until the phone stops, which the modem needs to power its radio down; STATUS December 22).
   The status bar shows VoLTE in place of LTE while `+CIREG`/`+CIREGU` say registered with voice (the plugin's
   `/run/flip-device/volte`). On again: registered again in 14 to 18 s.
3. Texts with IMS registered (does the network deliver them over IMS, and does the modem still hand them over as
   `+CMT`?): a real text, owner's OK.
4. USSD over IMS: this network attaches SMS-only on the circuit side, so USSD (`+CUSD: 4` today) needs USSI.
5. Calls: the stock `volte_ua` with audio through the modem; first test call only with the owner's OK.
6. VoWiFi (`persist.vendor.mtk_wfc_support`, the ePDG over Wi-Fi; `vortex_ccci` already exposes the `woa` channel). Plan: VOWIFI-PLAN.md.

## Owner requests for later (2026-12-22)

- **Wi-Fi calling milestone:** calls over Wi-Fi must also work in airplane mode with Wi-Fi switched back on (the radio stays off;
  `wfca`/`epdg_wod` on `imsa` and `woa` carry it).
- **Status bar:** an indicator at the top right showing whether voice over LTE or Wi-Fi calling is in use.
- **Settings:**
  - Network operator: automatic, or chosen by hand. The list needs a network search (`AT+COPS=?`), which stopped the modem on the
    vendor kernel; it must be proven safe on mainline before it ships.
  - Network band selection.
  - Wi-Fi calling preference: Wi-Fi while roaming, Wi-Fi always, Cellular always, Automatic.
- Each of these is held to docs/ui/STANDARD.md and ships with its captures.

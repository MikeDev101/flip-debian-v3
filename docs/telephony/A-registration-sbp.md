# A: Registration: MediaTek SBP and Carrier Express

The modem boots with an SBP (a MediaTek operator profile id) that `ccci_mdinit` passes in the modem's boot data. On
Android, the stock Carrier Express (USP) maps the SIM to an operator pack and its SBP and reboots. This port does the
same by writing `CXP_SBP` and resetting the modem once ([carrier-pack-lifecycle](carrier-pack-lifecycle.md)). Sources:
`stock/system/system.img`, `stock/vendor/vendor.img`, `dump/md1img.img`, live captures ([live-at](live-at.md)).

Without it, the test SIM (MCC/MNC 311480, a Verizon-network MVNO) registered on the factory SBP 8 (OP08, the T-Mobile
US pack) and did not register for service; with SBP 12 (OP12, Verizon) it registers, with IMS.

## 1. SIM → operator pack (CarrierExpress.apk)

`/system/priv-app/CarrierExpress/CarrierExpress.apk`, resource `array/operator_map_list` (399 entries, from `aapt dump
--values resources`, saved as `tools/telephony/data/operator_map_list.txt`), format `"mccmnc_lo, mccmnc_hi, OPnn[,
sbp]"`:

```
311480, 311489, 12        <- the test SIM (Verizon network)
310260, 310260, 08        <- T-Mobile
313100, 313100, 07, 196   <- FirstNet: an explicit SBP override
```

Decompiled `CarrierExpressServiceImpl`:
- `getOperatorPackForSim(mccmnc)`: the first range containing the MCC/MNC gives `"OP"+field[2]`.
- `getSbpIdForOperator("OP12")`: `field[3]` if there are 4 fields, else `"OP12".substring(2)` = `"12"`.
- `getMdSbpId(optr)`: `"0"` for OP00, else `getSbpIdForOperator`; `getRefinedOperator` gives OP00 for a SIM with no
  shipped pack.
- `setProperties(optr, subid)`: applies `[Property-start..end]` of `/system/usp/usp-content-<optr>.txt`, then
  broadcasts `cxp_set_vendor_prop` to `com.android.phone` with `OPTR`, `SPEC`, `SEG`, `SBP=getMdSbpId`, `SUBID`; the
  phone process and RIL set the vendor properties.
- `handleSwitchOperator`: with `persist.vendor.mtk_usp_switch_mode=1` (the stock value) the user dialog is skipped and
  the switch takes effect through a reboot.

The OP12 property set (`usp-content-OP12.txt`): `persist.vendor.operator.optr=OP12`, `.spec=SPEC0200`,
`.seg=SEGDEFAULT`, `volte_support=1`, `mtk.volte.enable=1`, `mtk_wfc_support=1`, `mtk.wfc.enable=1`,
`vilte_support=1`, `mtk.ims.video.enable=1`, `viwifi_support=1`, `mtk_rcs_ua_support=1`, `mtk_uce_support=1`,
`mtk_rcs_support=0`, `mtk_rtt_support=1`, `vzw_device_type=3`. The pack also installs `com.mediatek.ims.pco` (Verizon
PCO). Packs on this firmware: OP07, OP08, OP12, OP20, OP236 (`usp-info.txt`). `tools/telephony/carrier-pack.sh` and
`flip-carrier-pack` reproduce the selection from the phone's own data (`tools/telephony/data/`).

## 2. Operator pack → modem boot data (ccci_mdinit)

`vendor/bin/ccci_mdinit` (Thumb; disassembled with capstone, helper `tools/telephony/strrefs.py`) has two init flows.
Its dispatcher @0xc640 calls 0xe3cc (a global set by 0xe3d8); value 2, this phone's, selects the **legacy flow** (@0xc75c
→ F1 @0xec70, called @0xcf98 with mode 2). The new flow (F2 @0x113bc), which reads `persist.vendor.mtk_usp_md_sbp_code`
and logs `USP_SBP:`, is not taken here, so that property has no effect.

F1:
- First `open(CXP_SBP, O_RDONLY)` (@0xec9a) on `/mnt/vendor/nvdata/APCFG/APRDCL/CXP_SBP`. If it opens and `read` returns
  bytes, `atoi` gives usp_sbp; any value of 0 or more, "00" included, is stored, logged as `Get: usp_sbp=%d`, and
  returned at once (@0xed3a-0xed4e to 0xef38): cip, project and NVRAM values are never read. Logged on the phone:
  `Read 2 bytes from ...CXP_SBP,sbp_id:08`.
- Only when the open or read fails (`fail to open %s: %d`, @0xecfe) does it take cip at least 1, then project at least
  1 (`ro.vendor.mtk_md_sbp_custom_value` through 0xe980, decimal or 0x hex, log `PRJ_SBP_ID value: %d for md%d`; stock
  value 0), then NVRAM `MD_SBP` above 0; otherwise the cached value, 0 at process start (.bss 0x156e8). The decision
  block @0xeefc logs `Get: usp_sbp=%d, cip_sbp=%d, project_sbp=%d, nvram_sbp=%d, set sbp=%d`.
- The parser at 0xe18c (emulated with unicorn on the real code) reads `"12"` and `"0x0c"` as 12, but `"12\n"`, `"12\r"`
  and `"12 "` as **0**: the file holds digits without a newline.
- The result goes into the modem boot data (`set md boot data:mdl=0 sbp=... sbp_sub=...`), consumed only when the modem
  boots. `persist.vendor.operator.subid` (absent) gives `sbp_sub=0`, right for OP12.

Who writes `CXP_SBP`: only the stock RIL. `MtkRadioExImpl::setVendorSetting` in `librilfusion.so` (@0x4e148-0x4e342,
the SBP setting) sets `persist.vendor.mtk_usp_md_sbp_code` and `vendor.gsm.ril.eboot=1`, then `umask(033)` and
`open(CXP_SBP, O_WRONLY|O_CREAT|O_TRUNC, 0644)`, and writes the value with `%s` (at most 8 bytes, no newline), logging
`[CXP]... Open NVDATA CXP_SBP fail` on error. So the file is radio:radio 0644, as in a 4058G nvdata archive
(`radio/radio 0644 "08"`). A full factory UPCI 4058G dump has no `CXP_SBP` (APRDCL holds only FILE_VER, MD_SBP, AUXADC
and FG): a unit in the factory state boots its modem on cip, project or NVRAM, otherwise on 0.

## 3. The modem firmware has the Verizon profile

`dump/md1img.img` contains VZW logic and APNs: `is_pdn_allowed_vzw(): ...`, `vzw_d2cm_post_act_data_call_hdl(VzW)`,
`vzwinternet`, `vzwims`, `vzwapp`, `vzwadmin`, `vzwrsrp/vzwrsrq`, `vzw_reset`: not only an AP-side pack.

## What this port does

`flip-carrier-pack` maps the SIM to its pack as Carrier Express does, backs up the factory `CXP_SBP` once
(`/etc/flip/CXP_SBP.orig`: "08" on the 4058G, or `absent`), writes the pack's SBP as two ASCII digits with the stock
owner and mode, switches a SIM without a shipped pack to OP00 / SBP 0 as stock does, and publishes the pack's
properties before `ccci_mdinit` boots the modem; one bounded modem reset applies a change. `AT+EDSBP=2` from the RIL
does not change the SBP by itself. Tests: `tools/telephony/test-carrier-pack.sh` (including a modem model that ignores
the property, as the phone does).

Check on the phone: the `ccci_mdinit` log shows `usp_sbp=12` and `set md boot data:mdl=0 sbp=12`; `AT+ESBP?` gives 12
first; `AT+CEREG?` gives 1 or 5. Rollback: restore `CXP_SBP.orig` (or delete the file when the backup says `absent`)
and reset the modem.

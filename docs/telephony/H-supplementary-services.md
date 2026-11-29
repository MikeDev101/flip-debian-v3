# Supplementary services (call forwarding / waiting / caller ID / barring): stock architecture

## Per carrier type
- **Verizon family** (OP12, incl. MVNOs on 311480): no Ut. Feature codes dialled as calls: `*72<number>` forward,
  `*73` cancel, `*70` cancel call waiting for one call. These are ordinary outgoing calls and work as such.
- **Ut/XCAP carriers** (stock carrier config `carrier_supports_ss_over_ut_bool=true`: 35 carriers incl. AT&T,
  Telstra, Vodafone, O2, Bouygues, au, SoftBank, BT, Three, Videotron, Taiwan Mobile, Chunghwa) send SS over Ut.
- Others: classic GSM SS (`AT+CCFC` etc.) through the standard RIL requests.

## How stock does Ut on this MTK platform (smali + libmtk-ril)
- **The modem runs XCAP itself** (MD-XCAP): ImsService `MtkImsUtImpl` sends CF/CW/CLIR/barring operations to the
  RIL (`ImsCommandsInterface.queryCallForwardStatus`, `setCallForwardInTimeSlot`, …); libmtk-ril drives
  `AT+EXCAPCFGSET`, `AT+EXCAPUAS`, `AT+EGBA`, `AT+ESSP=1` and handles `+EXCAPRCN`.
- Configuration inputs:
  1. ImsService resources per MCC/MNC (`values-mccXXX-mncYYY`, 360 networks): `conf_xcap_root`, `conf_xcap_port`,
     `conf_auid`, `conf_ruleid_cf*`, `conf_use_xcap_apn`, `conf_xcap_http`, `conf_not_support_xcap`, … read by
     `SuppSrvConfig.updateResourceBySim`; `persist.vendor.ss.*` (xcaproot, xcapport, auid, ruleid.*, timers,
     boolconfig/boolvalue bitmasks indexed by PROP_BOOL_IDX_*) override them.
  2. Carrier config `mtk_carrier_ss_*` keys → `MtkSuppServConf` → `persist.vendor.ss.cfg.boolconfig/boolvalue`.
  3. RIL requests: **2167** SETUP_XCAP_USER_AGENT_STRING, **2168** SET_SS_PROPERTY (`0x878` in MtkRILConstants), **2117** RUN_GBA,
     **2163** GET_XCAP_STATUS, **2164** RESET_SUPP_SERV; XCAP traffic uses the `xcap` APN type when `conf_use_xcap_apn`.

## This port
- Settings › Calls › Call forwarding, waiting and caller ID use the standard RIL SS requests ([S](S-call-settings.md));
  the modem chooses Ut where configured.
- Not built: a generator from ImsService `conf_*` per network and carrier config `mtk_carrier_ss_*` to a per-SIM
  property set (the carrier-pack mechanism), applied at SIM change.
- **Open (needs a Ut carrier SIM, for example AT&T or T-Mobile):** confirm which of the inputs the modem actually consumes
   (property overrides vs pushed config, `RFX_MSG_EVENT_SET_XCAP_CONFIG` source) by a read-only CF query.
   The test SIM (on Verizon's network) never uses Ut, so this cannot be verified on the current device.

# K. MediaTek operator packs (OP07 AT&T, OP08 T-Mobile, OP12 Verizon, OP20 Sprint)

Stock ships per-operator plugins that load when the SIM's operator pack is active (CarrierExpress, see
A-registration-sbp.md). Extracted from stock system/vendor; smali in `build/logs/cc-stock/op/`,
`build/logs/smali/OPCommonTelephony`, vendor `libmtk-rilop.so`.

## What they are

| Package | Content | Debian relevance |
|---|---|---|
| OP07/08/12/20 TeleService | Call settings UI, disconnect-cause text, TTY list, WFC summaries; OP12: **SCBM** service, notification and exit dialog; emergency dialer note "last ECC call on IMS" | SCBM (below); the rest is UI wording |
| OP08/OP12 Ims | WFC offload service, VT provider, IMS call-session tweaks; only `ImsManager.setWfcSetting` / `setEnhanced4gLteModeSetting` | none while WFC/VT are gated off |
| OP07/08/12 Contacts/Dialer/Telecom, OP07/08/20 SystemUI, OP07 Browser/Wos | UI customisation | none |
| OP12ImsPco (priv-app) | Verizon PCO (protocol configuration options) handling | check when Verizon data activation rules are needed |
| `OPCommonTelephony.jar` + vendor `libmtk-rilop.so` | the **operator radio HAL** `vendor.mediatek.hardware.radio_op@3.0` (IRadioOp) | radio duties below |

Only one property is touched: `persist.vendor.entitlement_enabled`. No operator plugin changes carrier
config. That all comes from MtkCarrierConfig (docs/telephony/C-carrier-config.md).

## Operator radio duties (libmtk-rilop, exact strings)

| Feature | Modem side | Who needs it |
|---|---|---|
| **SCBM**: SMS callback mode after a text to 911 | URC **`+CIEV: 103,3`** → `RFX_MSG_UNSOL_ENTER_SCBM` (0xFE0A); **`+CIEV: 103,0`** → `EXIT_SCBM` (0xFE0B); exit request `RFX_MSG_REQUEST_EXIT_SCBM` → **`AT+SMEMEXIT=1`** | Verizon (OP12): status bar indicator with countdown, user exit; same UX as ECBM (`+CIEV: 102`, `AT+VMEMEXIT`) |
| Emergency call config | `RFX_MSG_REQUEST_SET_EMERGENCY_CALL_CONFIG` → `AT+EGMC=1,"rat_disable_with_ecc",<n>` / `AT+EGMC=0,"rat_disable_with_ecc"` | operators that disable a RAT during ECC |
| Disable 2G | `RFX_MSG_REQUEST_SET/GET_DISABLE_2G` (51556/51557) only for OP07/OP08 (`AT+EDRAT=<n>`); others "NOT SUPPORT" | AT&T, T-Mobile setting |
| Remote SIM unlock / subsidy lock | `AT+ESMLRSU=…`, `+ESMLRSUEVT`; T-Mobile `AT+ETMOSLB/ETMOSK`, `+ETMOEVT`; AT&T `AT+EATTSLB/EATTSK` | only devices with an operator lock. This phone's lock queries return unlocked, so it is informational |
| Modulation info | `+EMODCFG` → `RFX_MSG_URC_MODULATION_INFO` (51594) | engineering only |
| USSI from / dial from / device switch / incoming virtual line | `AT+EIUSD`, `AT+ECT`, … | T-Mobile DIGITS multi-line; not applicable |
| RCS | `AT+EIMSRCS…` | not used |

## What this port does with them

1. **SCBM** (Verizon emergency text): the RIL bridge maps `+CIEV: 103,3/0` to an SCBM state (`build/tools/rild-scbm.h`);
   the GUI shows the callback-mode indicator and its Exit sends `AT+SMEMEXIT=1` ([N](../telephony/N-sms-callback-mode.md)).
   Host-tested; it can be tested only with an operator-provided test, never a real 911 text.
2. ECBM (`+CIEV: 102`, `AT+VMEMEXIT`) shares the same indicator code (`rild-ecbm.h`).
3. `AT+EGMC "rat_disable_with_ecc"`: only if a carrier config key asks for it (stock's framework sets it from operator
   config); by default nothing is sent.

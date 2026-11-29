# SMS callback mode (SCBM, text-to-911) on the stock RIL

After an emergency text the network keeps the phone reachable for replies, like emergency callback mode after a
call. On this firmware it lives in the **operator library** `libmtk-rilop.so`, not in libmtk-ril:

| Step | Stock | Evidence |
|---|---|---|
| Modem signals | `+CIEV: 103,3` = entered, `+CIEV: 103,0` = left | `RmcOpSCBMUrcHandler::handleSCBMStatusMessage` @0x2a4b4: indicator `cmp #0x67`, value 3 → message 0xFE0A, 0 → 0xFE0B |
| RIL URCs | **12004** ENTER_SCBM, **12005** EXIT_SCBM, no payload | `getOpRequestIdFromMsgId` executed for 0xFE0A / 0xFE0B |
| User exit | request **11013** EXIT_SCBM, no payload → `AT+SMEMEXIT=1` | `getOpMsgIdFromRequestId(11013)` = 0xFE09; `RmcOpSCBMRequestHandler::requestExitSCBM` @0x2a734 (returns success without sending when the modem is off) |
| HAL names | `radio::enterSCBMInd`, `exitSCBMInd`, `RadioImpl::exitSCBM` in the operator library | symbols |

Operator request/URC numbers are a separate range (11xxx requests, 12xxx URCs) translated by the operator
library's `getOpMsgIdFromRequestId` / `getOpRequestIdFromMsgId`; the main `ril-request-map.json` does not contain
them. Whole table found by executing the function for 0…11999: 2101, 2102, 11003–11011, 11013–11017.

Preconditions on Debian:
- The operator library is loaded by `RfxOpUtils::initOpLibrary` exactly when `isOMSupport()` is false, and
  `isOMSupport()` (libmtkrilutils @0xab90) is "`persist.vendor.operator.optr` equals the single character `0`"
  (its default). Our carrier pack sets `persist.vendor.operator.optr=OP12` for Verizon-network SIMs
  (docs/telephony/A-registration-sbp.md), and `libmtk-rilop.so` is in the runtime, so on such a SIM the library
  **is** loaded. Independent confirmation from the phone: the four emergency additions read live
  (`*911`, `#911`, `922`, `*272911`) are exactly the entries of `ecc_list_OP12.xml`, which the RIL only reads
  when that property says OP12. On an open-market SIM (`optr` = 0) 12004/12005 cannot arrive and 11013 is not
  routed.
- Text-to-911 is a Verizon/US feature; other operators never send the indicator.

Handling (same shape as the callback mode already applied in `rild-ecbm.h`): publish a `scbm` device input on
12004/12005, reset it when the backend starts, exit with 11013, state changes only on the modem's URC. UI: the
same indicator and exit prompt as emergency callback mode; while it is active, do not switch off mobile data or
enter airplane mode without asking.

## The operator range, for reference
Executing the operator library's mapping over the whole range gives requests 11003–11011 and 11013–11017 and
unsolicited 12003–12006. By name (strings in the library): SIM-lock/RSU (AT&T and generic remote SIM unlock),
RCS capability updates, T-Mobile multi-line features (`DIAL_FROM`, `DEVICE_SWITCH`, `SEND_USSI_FROM`),
`SET_DISABLE_2G`, antenna info, `EXIT_SCBM` (11013) and `SET_EMERGENCY_CALL_CONFIG` (→ `AT+ESCI=<category>,<force>`).
The last one has **no caller** in the decoded framework and operator apps of this product (only its HAL
interface exists), so it is not part of the Verizon emergency path and nothing needs to send it.

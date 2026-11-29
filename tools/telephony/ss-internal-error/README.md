# Call settings answer `ERROR ss 38` on the Verizon-network line: where 38 comes from (offline trace, 2026-11-23)

The problem: on the handset (read-only), `AT+FLIPSS=cw?` (request 35, int[1]{1}),
`clir?` (31, no data) and `cf?0`..`cf?3` (33, RIL_CallForwardInfo {2, reason, 1, 0, "", 0}) each came back as
RIL error 38 after about 8.5 s. The line is a Verizon MVNO on LTE only, VoLTE, OP12, carrier config
`carrier_supports_ss_over_ut_bool` false.

Everything below was read offline. Nothing here was run on the phone. Names, addresses, constants and call order
only; no stock code is copied.

Sources:
- `build/android-rt/vendor/lib/libmtk-ril.so` (4058G, sha256 `c1fcb09605a794b3…`, same file as
  `stock/vendor/ril/libmtk-ril.so`). It is Thumb code. Addresses are virtual.
- Stock framework smali in `build/logs/smali/`: telephony-common, mediatek-telephony-common, ImsService,
  TctGcsTeleService, OP12TeleService.
- Modem symbol ELF `build/logs/takeover/md1-symbols.elf` (MOLY, MIPS16e2).
- Stock carrier config: `tools/telephony/carrierconfig/stock/`.

Reproduce a range with `arm-linux-gnueabihf-objdump -d -M force-thumb --start-address=A --stop-address=B LIB`.
A string is loaded as `ldr rX,[pc,#imm]` followed by `add rX,pc`. The literal is the word at `((pc+4)&~3)+imm`.
The string address is that literal plus the `add` instruction's own address plus 4. `tools/audit/arm-dis.py`
resolves strings only for ARM-mode code, so for this library the rule above has to be applied by hand.

## 1. What 38 means in this RIL

- 38 is `RIL_E_INTERNAL_ERR`. In stock `CommandException.fromRilErrno`, the second packed switch starts at 0x1d
  (29). Its tenth entry is `INTERNAL_ERR`, so 38. The other numbers used below decode the same way:
  - 2 is `GENERIC_FAILURE`.
  - 3 is `PASSWORD_INCORRECT`.
  - 6 is `REQUEST_NOT_SUPPORTED`.
  - 14 is `FDN_CHECK_FAILURE`.
  - 60 is `NETWORK_NOT_READY`.
  - 501-525 are `OEM_ERROR_1..25`. `MtkGsmCdmaPhone` names 502 `UT_XCAP_403_FORBIDDEN` and 503 `UT_UNKNOWN_HOST`.
- Nothing between the handler and our client changes the number. `RtcSuppServController::onHandleResponse`
  @0x257ca8 and `handleSSResponse` @0x257ee0 only end USSD/USSI sessions and pass the response on.

## 2. The path of one request

1. `RtcSuppServController::onHandleRequest` @0x257658 runs first.
   - It logs "Check data only project, CONFIG_SS_MODE = %s" from `mtkGetFeature(1)`.
   - Any value other than `'1'` answers **6** at once, without a modem command. Our answers were 38 after 8.5 s, so
     this gate passed.
2. `handleSSRequest` @0x257970 runs one supplementary-service request at a time.
   - Requests that arrive while one is running are queued: "[%d]%s, a SS request is in process, add it into queue"
     / "No SS request in process, directly execute it".
   - The request then goes to `requestToMcl`.
3. `RmcSuppServRequestHandler::onHandleRequest` @0x25ffec (log "onHandleRequest: %d", tag `RmcSSHandler`) calls
   one of the `RmcSuppServRequestBaseHandler` handlers in section 3.

## 3. The modem command each request becomes

| Request | Handler | Checked before any modem command (answers **38** at once if it fails) | Modem command |
|---|---|---|---|
| 35 QUERY_CALL_WAITING | `requestCallWaitingOperation` @0x25db4c | The data length must be 4 (query) or 8 (set). Any other length gives 38. | `AT+ECUSD=1,1,"*#43#"` (prefix `+CCWA:`). The service class is only logged ("sendBsCode = %d") and does not appear in the command. |
| 31 GET_CLIR | `requestClirOperation` @0x25abb8 | SIM state (status key 37) must not be 1 or 6. Otherwise: "requestClirOperation Fail, SIM is absent or not ready yet". | `AT+ECUSD=1,1,"*#31#"` (single line, prefix `+CLIR:`). The request carries no data. |
| 33 QUERY_CALL_FORWARD_STATUS | `requestCallForwardOperation` @0x25b398 | Reason must be below 4 (@0x25b47c). Otherwise: "CF_ALL & CF_ALLCOND cannot be used in QUERY". | `AT+ECUSD=1,1,"*#<service code>[**<BS code>]#"` (prefix `+CCFC:`). See the notes below. |

Notes on request 33:
- The handler forces the query status to 2 ("Call Forwarding: change DEACTIVATE to INTERROGATE").
- The BS code comes from `InfoClassToMmiBSCodeString(class)`.
- `toa` and the empty number are used only to build a registration.

So two of the three failing requests carry nothing that shapes the command: call waiting always sends `*#43#`, and
GET_CLIR has no data. All three failed in the same way. Our payload therefore cannot be the cause.

## 4. How the modem's answer becomes 38

All three handlers decide in the same way:

1. **AT-level failure.** If there is no response, or the response's AT error field (offset 24) is below 0, the
   handler logs an error and answers 38. The error lines (tag `RmcSSBaseHandler`) are "requestCallWaitingOperation
   Fail", "requestCallForwardOperation Fail" or "requestClirOperation Fail".
2. **The modem's final answer.** Otherwise `RfxAtResponse::atGetCmeError` @0x16e7b0 turns the final response into
   a number:
   - success gives 0;
   - a bare `ERROR` gives **100**;
   - `+CME ERROR: n` gives **n**;
   - anything else gives -1.
3. That number is looked up in the table below. **Any code not listed, including 100 (bare `ERROR`) and -1, gives
   38.** This happens silently: no log line at warning or error level.

| Modem code (CME) | Call waiting (35/36) | Forwarding (33/34) | Caller ID (31/32) |
|---|---|---|---|
| 0 | success | success | success |
| 4 (operation not supported) | 6 | 6 | 6 |
| 8, 10 | 505 | 505 | 505 |
| 31 | 503 | 503 | 503 |
| 403 | 502 | 502 | 502 |
| 404 | 38 | 38 | 504 |
| 409 | 525 (with the XCAP text) | 525 | 6 when `convert409ToNotSupportCallerID` says so (the other branch was not traced) |
| 412 | 506 | 506 | 506 |
| 415 | 524 | 524 | 524 |
| 500 | 523 | 523 | 523 |
| 503 | 522 | 522 | 522 |
| 832 | answered on the phone from `persist.vendor.radio.terminal-based.cw` | 38 | answered on the phone from `…terminal-based.clir_n` |
| 844 | 6 | 6 | 6 |
| 845 | 60 | 60 | mapped (not traced further) |
| 2600 | 14 | 14 | 14 |
| **any other, incl. 100 (`ERROR`) and -1** | **38** | **38** | **38** |

`+ECUSD` and `+ECMCCSS` are not involved. A query's answer is the direct response to `AT+ECUSD=1,1,…` with the
intermediates `+CCWA:`, `+CLIR:` or `+CCFC:`. `+ECMCCSS` is the notification during a call.

## 5. The 8.5 s is spent in the modem, not in the RIL

- None of these three handlers waits or retries. `RmcSuppServRequestBaseHandler::sleepMsec` is called only from
  the call-barring handler (@0x25f0f8).
- `RfxSender::getATCommandTimeout` @0x16f748 sets the AT timeouts:
  - 15 minutes for CGACT, CGATT, COPS, EFUN, EGACT, EAPNACT, EPDN, EOPS and EDALLOW; 10 minutes for CMGS;
  - every other command, including `AT+ECUSD`, gets `vendor.ril.atsend.timeout` minutes. That property defaults to
    "5" (`RfxSender` constructor @0x16ec7c), and our port does not set it.
- An AT timeout (error -4) logs "AT command pending too long!!!", writes `vendor.ril.mux.report.case` and calls
  `mtkAssert` (@0x16f35c onward). That resets the modem. It never produces 38.

So the modem held each `AT+ECUSD` for about 8.5 s before it gave a final answer.

## 6. What the modem does with `AT+ECUSD` (MOLY symbols; the names are read, the code was not run)

- The modem functions involved are `rmmi_ecusd_hdlr` @0x909ff294, `atp_ssds_ecusd_construct_func` and
  `l4c_ss_exe_ecusd_req`. They pass the request to **SSDS**, the modem's SS domain selection.
- `_custom_ssds_get_req_path_variable` @0x9130b830 chooses the path. It uses lists of operator IDs and MCC/MNC
  prefixes:
  - `_custom_ssds_ps_only_path_variable` (Ut only): 65 operator IDs and a list of MCC/MNCs;
  - `_custom_ssds_cs_only_path_variable` (CS only): 61 operator IDs and a list of MCC/MNCs.
- **Operator 12 is in neither ID list, and 311480 / 31148 is in neither MCC/MNC list.** None of the request,
  response, call-waiting, Caller ID or PDN path selectors compares the operator ID with 12. OP12 therefore gets the
  default path. NVRAM can override that path (`custom_ssds_config_*nvram*`); the NVRAM contents cannot be read
  offline.
- `_ssds_atp_handle_path` @0x90dae7f4 answers two path types at once:
  - type 4 gives CME **832**, the "terminal-based" answer that the RIL resolves on the phone;
  - type 5 gives CME **277**. That code is not in the RIL's table, so it would become 38, but immediately.
- Our 8.5 s rules out both. The modem tried a network path and it failed. That path is Ut over an XCAP PDN
  (`ssds_network_*` PDN setup and retry, "SSDS Should release PDN connection Before CSFB") or CS fallback
  (`custom_ssds_is_csfb_allowed`).
- A Verizon-network line offers neither:
  - there is no Ut/XCAP for OP12 (docs/telephony/H-supplementary-services.md);
  - there is no GSM/UMTS circuit-switched domain to fall back to.
- The exact code the modem returns is not visible offline. Section 9, check B, shows it.

## 7. Stock's payloads compared with ours

| Request | Stock Java | Ours | Same modem command? |
|---|---|---|---|
| 35 | `IRadio.getCallWaiting(serial, class)`, which gives int[1]{class} | int[1]{1} | yes: always `*#43#` |
| 31 | `getCLIR` with no data | no data | yes |
| 33 | `MtkGsmCdmaPhone.getCallForwardingOption` uses class 1. `RIL.queryCallForwardStatus` / `ImsRILAdapter.queryCallForwardStatus` build `CallForwardInfo` with status unset (0), the reason, class 1, toa `toaFromString(null)` = 129, number `convertNullToEmptyString(null)` = "", time 0 | {2, reason, 1, 0, "", 0} | yes: the RIL forces status 2, and toa and the number do not enter a query |

How stock routes these requests on this phone (`ro.vendor.md_auto_setup_ims=1`, the stock value, set in
`build/android-rt/android-props.defaults`):
- With IMS in service, `MtkGsmCdmaPhone.getCallForwardingOptionInternal` hands the query to the IMS path:
  `MtkImsPhone`, then `MtkImsUt.queryCFForServiceClass`, then ImsService `MtkImsUtImpl.queryCFForServiceClass`,
  then `ImsRILAdapter.queryCallForwardStatus`. That is request 33 on the IMS radio service, which reaches **the
  same libmtk-ril handler and the same `AT+ECUSD`**.
- Without IMS service it calls `mCi.queryCallForwardStatus` (CS), which also ends in the same handler.
- Either way the **modem** chooses Ut or CS.
- `carrier_supports_ss_over_ut_bool` and the CS-fallback branch (`isNotSupportUtToCS`, which gives
  OPERATION_NOT_ALLOWED) are used only when `md_auto_setup_ims` is off, which is not the case on this phone.
- A phone type other than GSM without Ut over CDMA gets GENERIC_FAILURE immediately ("not possible in CDMA").

Supplementary-service properties set by our port: only `ro.vendor.md_auto_setup_ims=1`. There are no
`persist.vendor.ss.*` or `persist.vendor.radio.ss.*` properties and no `vendor.ril.atsend.timeout`. The RIL itself
writes `persist.vendor.radio.terminal-based.cw` and `.clir_n`.

## 8. What stock would show on this line

- **The rows are shown.** TCL's `CallFeaturesSetting` removes Call forwarding, Call barring and Additional settings
  only when two conditions both hold (log "remove supplementary preferences for UT unsupport, eg: VZW"):
  - `carrier_supports_ss_over_ut_bool` is false;
  - `carrier_remove_call_feature_when_no_ut_bool` is true.

  The second key appears in none of the 532 `MtkCarrierConfig` assets, in neither `vendor.xml` nor `product.xml`,
  and not in the framework defaults. It is therefore false everywhere. `Op12CallFeaturesSettingExt` (the OP12
  TeleService plugin) changes only the video-calling and Wi-Fi calling rows.
- **Opening a row sends the same request, which gets the same 38** (section 7). The error then passes through three
  mappings.

  ImsService `ImsSSOemPluginBase.commandExceptionToReason` maps the RIL error to an IMS reason:

  | RIL error | IMS reason |
  |---|---|
  | REQUEST_NOT_SUPPORTED | 801 |
  | RADIO_NOT_AVAILABLE | 802 |
  | PASSWORD_INCORRECT | 821 |
  | FDN_CHECK_FAILURE | 241 |
  | OEM 6 and 22-25 | 0xf0xx |
  | anything else, **INTERNAL_ERR included** | 804 |

  `MtkImsPhone.getCommandException` maps the IMS reason back to an error:

  | IMS reason | Error |
  |---|---|
  | 241 | FDN_CHECK_FAILURE |
  | 801 | REQUEST_NOT_SUPPORTED |
  | 802 | RADIO_NOT_AVAILABLE |
  | 804 | GENERIC_FAILURE (default) |

  `TimeConsumingPreferenceActivity.onException` decides what the screen shows:

  | Error | Screen |
  |---|---|
  | FDN | dialog 600 |
  | RADIO_NOT_AVAILABLE | dialog 500 |
  | SS_MODIFIED_* | dialogs 700, 800, 900, 1000 |
  | PASSWORD_INCORRECT | dialog 10000 |
  | **REQUEST_NOT_SUPPORTED** | **the row is disabled, with no dialog** |
  | anything else | **dialog 300, EXCEPTION_ERROR** ("Network or SIM card error") |

  So on this line stock shows the error dialog, as our GUI does. If the modem had answered CME 4 or 844 (giving 6),
  stock would silently grey out the row. Our GUI does not do that yet (build/gui/call_settings.c shows the error
  for every refusal).
- Verizon's own way to change these settings is feature codes dialled as calls (`*72`, `*73`, `*71`, `*70`,
  `*67`, `*82`; docs/telephony/S-call-settings.md). Stock Settings does not offer them. The stock dialer dials
  them.

## 9. Read-only checks on the phone (nothing written to the network)

**A. At the normal log level, no change needed.** Error lines are kept. Run:

```
grep -nE 'RmcSSBaseHandler.*(Operation Fail|SIM is absent|cannot be used in QUERY)' \
  /var/log/android-shim.log.1 /var/log/android-shim.log
```

- If a line appears at the time of a query, the 38 came from the AT layer (no final response) or from the local
  check named in the line.
- If no line appears, the 38 is a modem code that is not in the table in section 4. This is the expected case.

**B. One query with AT lines.**

1. Run `android-shim --log-level 4` (`--log-level 3` also prints the handlers' debug lines).
2. Send one `AT+FLIPSS=cw?`. It is a query, so nothing changes on the network.
3. Wait 10 s.
4. Run `android-shim --log-level 5`.
5. Run:

   ```
   grep -nE 'AT> AT\+ECUSD|AT< (\+CME ERROR|ERROR|OK|\+CCWA)|RtcSuppServController|RmcSSHandler|RmcSSBaseHandler' \
     /var/log/android-shim.log | tail -30
   ```

What to expect:
- `AT> AT+ECUSD`. On this user build the service code is hidden: `needToHidenLog` lists `AT+ECUSD` and `+CCFC`, so
  only the prefix is printed.
- About 8.5 s later, on the same channel, the final line: `AT< +CME ERROR: <n>` or `AT< ERROR`.
  - Look `<n>` up in section 4.
  - If `<n>` is not in the table, or the line is a bare `ERROR`, the modem refused the query (its SS domain
    selection found no working path).
  - If `<n>` is in the table, the adapter would have answered with the mapped number, not 38. That would contradict
    this trace and must be reported.
- At log level 3 you also see:
  - "onHandleRequest - RFX_MSG_REQUEST_QUERY_CALL_WAITING";
  - "No SS request in process, directly execute it";
  - "tbCWStatus = disabled_tbcw";
  - "sendBsCode = 1";
  - "CONFIG_SS_MODE = 1".

**C. Optional.** Repeat B with `AT+FLIPSS=clir?` and `AT+FLIPSS=cf?0`. Expect the same final line. For GET_CLIR,
"requestClirOperation, simState = <n>" shows the SIM state the check in section 3 reads.

Raw logs can contain identifiers. Quote only the matched lines above, never whole logs, in Git.

## 10. What the adapter does with this

1. `build/tools/rild-ss.h`:
   - `cf?` accepts reasons 0-3 only. Stock's RIL refuses 4 and 5 in a query itself, with 38 and no modem command
     (section 3), and stock's Settings never asks for them. The adapter says "invalid call setting request" instead
     of returning an opaque 38.
   - The header comment names 6, 38 and 5xx as above (3 is PASSWORD_INCORRECT in this RIL, not a generic failure).
2. `build/tools/flip-rild.c` (host fake only): `FLIP_TEST_SS=refuse` answers 38, which is what the handset returned.
3. `tools/telephony/call-settings/test_rild_ss.py` and `test_rild_clir.py` expect 38 for a refusal; `cf?4` and
   `cf?5` are among the requests that never reach the radio.

Host test: `test_ss_query_reasons.py`. It reuses `test_rild_ss.py`'s harness from the tree under test and runs that
suite with two more checks.

## Not covered

- The exact modem code. Check B on the phone gives it.
- The modem's default SSDS path and its NVRAM override for SBP 12. They are not decoded; only the compiled lists
  were read.
- Stock's behaviour is inferred from code. Stock Android is never booted on this phone, so the stock
  dialog was not observed.
- Two branches in the Caller ID handler were not traced further: CME 845, and the 409 XCAP-text branch.

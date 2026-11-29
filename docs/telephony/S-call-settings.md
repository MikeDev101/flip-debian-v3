# Call settings (forwarding, waiting, barring, caller ID) on the stock RIL

Traced offline in libmtk-ril (`RmcSuppServRequestBaseHandler`, `RmcSuppServRequestHandler`), the stock framework
smali and the resolved stock carrier config, plus what the phone answers on one test line.

## How stock does it

On the circuit-switched path the RIL does **not** use `AT+CCFC`/`AT+CCWA=`/`AT+CLCK`. Each request becomes the
standard MMI code, sent through the modem's USSD/SS engine with `AT+ECUSD=1,1,"<code>"`; the modem parses it and
answers with the supplementary-service result.

| Setting | Request | Stock command |
|---|---|---|
| Call forwarding query/set | 33 / 34 | `AT+ECUSD=1,1,"<MMI built from reason, class, number, time>"` (`requestCallForwardOperation`; codes 21 always, 67 busy, 61 no answer, 62 unreachable, 002 all, 004 conditional) |
| Call waiting query/set | 35 / 36 | `AT+ECUSD=1,1,"*#43#"`; `"*43#"`/`"#43#"`, with class `"*43*<class>#"` |
| Call barring query/set | 42 / 43 with facility AO, OI, OX, AI, IR, AB, AG, AC | `AT+ECUSD=1,1,"*<code>*<pw>*<class>#"`, `"#<code>*<pw>#"`, `"#<code>#"` |
| Barring password | 44 | `AT+ECUSD=1,1,"**03*<fac>*<old>*<new>*<new>#"` |
| Caller ID (CLIR) get/set | 31 / 32 | get `AT+ECUSD=1,1,"*#31#"`; set `AT+CLIR=<n>` (0 default, 1 hide, 2 show) |
| CLIP / COLP / COLR / CNAP query | 55, MTK | `"*#30#"`, `"*#76#"`, `"*#77#"`, `"*#300#"` |
| Call waiting indication on | (start-up) | `AT+CCWA=1` in the call-control handler constructor |
| USSD send / cancel | 29 / 30 | `AT+ECUSD=2,1,"<text>",72[,"<lang>"]` / `AT+ECUSD=2,2`; over IMS `AT+EIUSD=2,1,...` |

So typing the MMI code in the dialler takes the same path as a settings screen: a dialled string that is an MMI code
(`*21*number#`, `#21#`, `*#21#`, `*43#`, `**03*...#`, `*#31#`) goes to the SS requests or SEND_USSD, not to DIAL;
results come back as URC 1006 (USSD) or the request's response ([K](K-call-control-abi.md) has the URC shapes). The
dialler classifies a dialled string exactly as stock's `GsmMmiCode` does (tools/ux/mmi/mmi.h: a call, a call with a
one-off caller-ID choice, a service code, or USSD; no operator code list built in).

## What the carrier config says to show

Resolved stock defaults (carriers override): `call_forwarding_visibility_bool`, `call_barring_visibility_bool`,
`additional_settings_call_waiting_visibility_bool`, `additional_settings_caller_id_visibility_bool` true;
busy/unanswered/unreachable forwarding supported; `call_waiting_service_class_int` 1 (voice);
`carrier_supports_ss_over_ut_bool` false (no XCAP by default); `call_forwarding_blocks_while_roaming_string_array`
set for some carriers (the Verizon file): forwarding codes are refused while roaming. The settings screen reads these
from `/run/flip/carrier-config.json` and hides what the carrier hides.

## US CDMA-heritage carriers (Verizon and its MVNOs)

These networks use **feature codes dialled as calls**, not GSM MMI: `*72<number>` forward all, `*71<number>` busy/no
answer, `*73` cancel, `*70` cancel call waiting for one call, `*67`/`*82` per-call caller ID. They are ordinary dial
strings (the network answers with a confirmation tone) and go through DIAL unchanged. The only stock special case is
`*67`/`*82`, below.

## Terminal-based call waiting

MediaTek can do VoLTE call waiting in the handset (`persist.vendor.radio.terminal-based.cw`: `enabled_tbcw_on`,
`enabled_tbcw_off`, `disabled_tbcw` = the network's). The RIL resets it to `disabled_tbcw` when it starts. Stock's
framework turns it on at IMS registration (`MtkSuppServHelper` onImsRegistered, `setTbcwToEnabledOnIfDisabled`, RIL
request 2168 SET_SS_PROPERTY) **only when `ro.vendor.md_auto_setup_ims` is not 1**. Every Flip 2 build sets it to 1, so
stock never touches it and call waiting is the network's. ImsService reads the property only to refuse a waiting call
when it is `enabled_tbcw_off`. Checked on the phone: a second call arrives as an ordinary incoming-call indication
(`+EAIC`, approved by request 2016) beside the first, with `disabled_tbcw`. This port sets nothing.

## Our adapter: AT+FLIPSS

`build/tools/rild-ss.h` sends stock's requests with stock's payloads, so the stock RIL builds the same service codes:

| Command | Request |
|---|---|
| `cw?` | 35, int[1]{1} → `+FLIPSS: cw,<0\|1>` |
| `cw,<0\|1>` | 36, int[2]{on,1} |
| `clir?` | 31 → `+FLIPSS: clir,<n>,<m>` |
| `clir,<0\|1\|2>` | 32 |
| `cf?<reason>` | 33, RIL_CallForwardInfo status 2; reasons 0-3 only → one `+FLIPSS: cf,<reason>,<status>,<class>,<time>,<number>` per answer |
| `cf,<action>,<reason>[,<number>[,<time>]]` | 34; time only for "no answer", 5-30 s; toa 145 for "+" |

Reasons: 0 always, 1 busy, 2 no answer, 3 unreachable, 4 all, 5 all conditional. Stock's RIL refuses 4 and 5 in a
query without asking the modem (error 38) and stock Settings never asks them, so the adapter refuses them at once
("invalid call setting request"; verified on the phone). Actions: 0 off, 1 on, 3 register, 4 erase. A refusal is
`ERROR ss <RIL error>`: 6 the modem has no such service, 38 a modem answer or AT failure the RIL has no mapping for,
5xx MediaTek's Ut/XCAP and network refusals. Airplane mode refuses the command (it asks the network). The forwarding
number goes only to the asking client, never to the event stream or a log. Host tests:
tools/telephony/call-settings/test_rild_ss.py, tools/platform/flight-mode/test_flight_rild.py. The settings screen
(build/gui/call_settings.c) uses it; a network refusal shows stock's "Network or SIM card error".

## Caller ID on outgoing calls

Traced in the 4058G `vendor/lib/libmtk-ril.so` (Thumb; addresses are virtual) and the stock framework smali.

**How the stock RIL dials with a CLIR mode.** CS DIAL (52013), IMS_DIAL (53541, framework request 2098), IMS video
dial (53540), the IMS emergency dial (53543) and LOCAL_EMERGENCY_DIAL (52041) all end in
`RmcCallControlCommonRequestHandler::requestDial` @0x26e868 (dispatch in `onHandleRequest` @0x26e2a8). It builds one
AT line, `"%s%s%s"` = `ATD` (or `ATDE` for emergency) + **`getClirPrefix(clir)`** + number, then `;` (none for video).
`getClirPrefix` @0x274cf0: clir 1 → `#31#`, 2 → `*31#`, else empty. So hiding is `ATD#31#<number>;`, showing
`ATD*31#<number>;`, network default `ATD<number>;`: the 3GPP TS 22.030 per-call CLIR codes in the dial string, not the
TS 27.007 `I`/`i` modifiers and no `AT+CLIR` before the dial. Other rules in that path:
- `RmcCallControlBaseHandler::handleClirSpecial` @0x2754e8 (IMS ids 53540/53541/53543 only): emergency → 0; and when
  status key 117 `RFX_STATUS_KEY_HIGH_PRIORITY_CLIR_PREFIX_SUPPORTED` is `"true"`, hide + a number starting `*82` → 0.
  Key 117 defaults to `"false"` (table @0x29ef04) and nothing in this library writes it (`libcarrierconfig.so`, which
  the RIL would read carrier keys from, is not in this image): dormant here.
- `handleNumberWithClirString` @0x2755e4 (CS dial only): only when `persist.vendor.operator.optr` is `OP12` and the
  voice registration is roaming (5): `*67...` → `#31#...`, `*82...` → `*31#...` (log "is *67, covert to #31#").
- The dial string without prefix must be under 41 characters, else the dial is refused (@0x26e930).

**IMS_DIAL with clir 0** (`RtcCallController::handleClirSpecial` @0x278378, from `onHandleRequest` @0x27764e): an
emergency number with clir not 0 is forced to 0; clir 0 on a non-emergency number becomes **status key 116** (the
saved value) and the request is re-issued (log "handleClirSpecial() : modify clir to %d"). CS DIAL is not touched.

**SET_CLIR (32)** (`requestClirOperation` @0x25abb8): `AT+CLIR=<n>`. Only on success (`handleSetClirResponse`
@0x25b124) the RIL saves n with `setMSimProperty` in `persist.vendor.radio.terminal-based.clir_n` (one comma-separated
field per SIM slot) and sets key 116; `syncCLIRToStatusManager` @0x25ff00 reloads key 116 from that property when the
RIL starts. GET_CLIR (31) asks `AT+ECUSD=1,1,"*#31#"`; with CME 832 it answers from the two properties; otherwise from
the modem, but n is reported 0 when the property is 0 (`handleGetClirResponse` @0x25b1cc). `AT+CLIR` is sent nowhere
else. This port keeps `persist.*` across reboots (android-shim, /var/lib/flip/persist), so the saved value survives as
on stock.

**What stock Java passes.**
- CS: `GsmCdmaPhone.dialInternal` dials with CLIR_DEFAULT (0), except a dial string starting `#31#`/`*31#` (the prefix
  is stripped and clir set 1/2, so the RIL puts the same prefix back). The saved setting reaches the modem through
  `syncClirSetting` (on every EVENT_REGISTERED_TO_NETWORK): SET_CLIR with the saved `clir_sub_key<subId>` when one was
  ever saved. TCL's `TctGsmCdmaCallTracker.dialGsm` sets clir 2 for a number starting `*82`, 1 for `*67` (digits kept),
  on every carrier.
- VoLTE (`ro.vendor.md_auto_setup_ims=1` on this phone): `MtkImsPhone` puts `ImsPhoneCallTracker.getClirMode()` (the
  same preference, default 0) in the dial args; `TctImsPhoneCallTracker.dial` applies the same `*82`/`*67` rule; the
  call profile's `oir` becomes the clir of request 2098 IMS_DIAL (`ImsCallSessionProxy.start`; its own OP08 check is
  skipped when the modem sets up IMS, which is the dormant key 117 above). With nothing saved, clir 0 becomes the
  RIL's key 116.
- Emergency: always clir 0.

**Our dial path** (`build/tools/rild-clir.h`). `flip-call` sends a raw `ATD<number>;` through request 60, which passes
none of that code, so the bridge does it:
1. A voice dial (emergency dials leave earlier through `ecc_dispatch`) gets stock's prefix: none if it already starts
   `#31#`/`*31#`; `*31#` if it starts `*82`; `#31#` if `*67`; otherwise from the RIL's saved value (slot 0 field of
   `persist.vendor.radio.terminal-based.clir_n`): 1 `#31#`, 2 `*31#`, 0/absent/unreadable nothing. A line that would
   not fit with the prefix is refused ("ERROR dial string too long"), never dialled showing the number.
2. On each transition to registered (home or roaming), the saved value, if any, is re-sent with SET_CLIR (stock's
   `syncClirSetting`), keeping the modem's `+CLIR` state, and so GET_CLIR's answer, equal to the saved choice after a
   modem reset or reboot.

The source of truth is the RIL's property, written only when the modem accepted the value. As with stock's RIL (key
116 is per slot), a different SIM in the slot inherits it; stock Java's CS re-send is per subscription. Not ported: the
OP12-roaming rewrite, the dormant key-117 rule, the 41-character limit. Host test:
tools/telephony/call-settings/test_rild_clir.py. Not checked on the phone: the caller ID a far end shows for each mode.

The dial guard (tools/telephony/dial-guard, armed only for unattended handset tests) refuses any ATD with `*` or `#`,
so with Caller ID set to hide or show a guarded test call is refused (fail-closed); guarded journeys keep Caller ID at
the network default.

## `ERROR ss 38` on a Verizon-network line

On the test line (a Verizon MVNO, LTE only, VoLTE, OP12) every call-settings query (call waiting, Caller ID,
forwarding reasons 0-3) answers RIL error 38 after about 8.5 s. Traced offline; the addresses, strings, error map and
timing are in `tools/telephony/ss-internal-error/README.md`.

- **What 38 is.** `RIL_E_INTERNAL_ERR`, the stock RIL's catch-all. The handlers give it in two ways: an AT-level
  failure (no final response or a negative AT error; the handler also logs "request...Operation Fail", tag
  `RmcSSBaseHandler`), or a modem answer the RIL cannot map (a `+CME ERROR` outside its table, or a bare `ERROR`, code
  100; silent). Mapped codes give other numbers: 4 or 844 gives 6, the Ut/XCAP codes 502-525.
- **Not our input.** The call-waiting query always sends `*#43#` and GET_CLIR has no data; both fail like forwarding.
  The forwarding payload reaches the same command as stock's (the RIL forces status 2 and ignores toa and the number
  in a query; class 1 as stock's). Local refusals answer at once, not after 8.5 s.
- **The 8.5 s is the modem's.** The handlers neither sleep nor retry. The RIL's timeout for `AT+ECUSD` is
  `vendor.ril.atsend.timeout`, 5 minutes by default (not set by this port); a timeout resets the modem and never
  gives 38.
- **Most likely cause** (inferred from the modem symbols): the modem's SS domain selection has no entry for operator
  12 or MCC/MNC 311480, so OP12 takes the default path; the two paths the modem answers at once (type 4 → CME 832,
  type 5 → CME 277) do not fit the 8.5 s; so the modem tried a network path (Ut over an XCAP PDN, or CS fallback),
  which a Verizon-network line does not have, and answered with a code the RIL does not map.

So on this line forwarding, waiting and Caller ID cannot be read or set through 3GPP supplementary services; Verizon's
way is the feature codes above.

What stock does on this line (from code): Settings shows Call forwarding, Call barring and Additional settings (TCL's
rule that removes them for "UT unsupport, eg: VZW" needs `carrier_remove_call_feature_when_no_ut_bool`, which no stock
carrier config sets); with `md_auto_setup_ims=1` the query goes through the IMS stack (`MtkImsUt`, ImsService,
`ImsRILAdapter`) to the same RIL handler and the same `AT+ECUSD`, so it gets the same 38, which reaches
`TimeConsumingPreferenceActivity` as the EXCEPTION_ERROR dialog ("Network or SIM card error"), as on this port. A "not
supported" answer (RIL 6) would make stock disable the row silently; this port does not do that.

To confirm the modem's code: `grep -nE 'RmcSSBaseHandler.*(Operation Fail|SIM is absent|cannot be used in QUERY)'
/var/log/android-shim.log*` at the query time (a line means an AT-level or local failure); or raise the log level
(`android-shim --log-level 4`), send one `AT+FLIPSS=cw?`, restore level 5, and read the `AT<` line after
`AT> AT+ECUSD`: `+CME ERROR: <n>` outside the README's table confirms the conclusion.

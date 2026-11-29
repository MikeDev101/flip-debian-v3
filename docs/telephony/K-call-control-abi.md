# Call control, USSD and SIM PIN through the stock RIL

A raw `ATD` through request 60 places a call; for a second call, hold, merge, USSD and SIM PIN the stock path is the
RIL request, because libmtk-ril chooses the modem command per bearer (CS or IMS) and keeps its own call table in sync.
Request numbers are confirmed in `docs/audit/ril-request-map.json` (unsolicited numbers in `docs/audit/ril-urc-map.json`,
made by executing the RIL's own `msgIdToId`:
USSD reply = **1006** confirmed, string-array payload); payloads are the AOSP `ril.h` shapes that stock `RadioImpl` passes
(signatures checked in librilfusion); AT strings are the ones in libmtk-ril.

| Action | Request | Payload | Modem command the RIL issues |
|---|---|---|---|
| Answer | 40 ANSWER | none | `ATA` (after `AT+EAIC` approval) |
| Reject ringing / end held | 13 HANGUP_WAITING_OR_BACKGROUND (IMS 2179) | none | `AT+CHLD=0` |
| End active, take waiting/held | 14 HANGUP_FOREGROUND_RESUME_BACKGROUND (IMS 2180) | none | `AT+CHLD=1` |
| Hold active and answer waiting / swap | 15 SWITCH_WAITING_OR_HOLDING_AND_ACTIVE (IMS 2181) | none | `AT+CHLD=2` |
| Merge | 16 CONFERENCE | none | `AT+CHLD=3` (`AT+ECONF` belongs to CONFERENCE_DIAL 2089, a one-step conference call) |
| End one call | 12 HANGUP | `int[1]` call index | `AT+CHLD=1<n>` |
| End all | 2019 HANGUP_ALL | none | `AT+CHLD=6` |
| Split from conference | 52 SEPARATE_CONNECTION | `int[1]` index | `AT+CHLD=2<n>` |
| Transfer | 72 EXPLICIT_CALL_TRANSFER (IMS: 2083 IMS_ECT) | none | IMS: `AT+ECT` (traced); CS: `AT+CHLD=4` (string present, handler not traced) |
| Busy to caller | 17 UDUB | none | `ATH` (one branch sends `AT+CRM=1`) |
| IMS hold / resume one call | 2084 HOLD_CALL / 2085 RESUME_CALL (`controlCall(type, callId)`) | `int[1]` call id | `AT+ECCTRL=<id>,131` / `,132` |
| DTMF | 24 DTMF `char*` one digit; 49 DTMF_START `char*`; 50 DTMF_STOP | | 24: `AT+VTS=<c>`; 49: `AT+EVTS=0,"<c>"`; 50: `AT+EVTS=1` |
| Mute | 53 SET_MUTE | `int[1]` | `AT+CMUT=<n>` |
| Call waiting | 36 SET_CALL_WAITING `int[2]` {enable, class 1}; 35 QUERY `int[1]` class | | `AT+CCWA=` / over IMS `AT+ECUSD` or Ut ([H](H-supplementary-services.md)) |
| USSD | 29 SEND_USSD `char*`; 30 CANCEL_USSD; reply URC **1006** ON_USSD `char*[2]` {type "0" final / "1" needs reply / "2" terminated / "3" other client / "4" not supported / "5" timeout, text} | | `AT+ECUSD=1,1,"…"`, `AT+CUSD=1` |
| SIM PIN | 2 ENTER_SIM_PIN `char*[2]` {pin, aid or NULL}; 3 ENTER_SIM_PUK `char*[3]` {puk, new pin, aid}; 6 CHANGE_SIM_PIN `char*[3]` {old, new, aid}; 43 SET_FACILITY_LOCK `char*[5]` {"SC", "1"/"0", pin, class, aid}; response `int[1]` retries left | | `AT+CPIN="…"`, `AT+CPWD="SC",…`, `AT+CLCK="SC",…` |
| Call list | 9 GET_CURRENT_CALLS (already polled as `AT+CLCC`) | | `AT+CLCC` |

**VoLTE:** every call on the test line is IMS, and stock controls an IMS call one at a time by its call id from MTK's
IMS service: hold/resume 2084/2085 `int[1]`, end/decline request 12 `int[1]` (2177 `int[2]` {id, reason} only for a
few reasons), answer 40; swap and answering a waiting call are hold, then resume or answer once the hold is confirmed.
From the bridge, request 15 answered OK without holding and request 12 crashed the RIL, so the bridge offers
`AT+FLIPHOLD`/`AT+FLIPRESUME`/`AT+FLIPEND` by call identity and refuses `AT+CHLD` (the rows above stay as the RIL's
own mapping); the call screen's tests cover it. A VoLTE call's hold state is
never read from `+CLCC` (the modem lists a held IMS call as active; stock's RIL returns an empty call list while an
IMS call exists): it comes from URC 3031 CALL_INFO_INDICATION (`+ECPI` 131 held, 132 active), as in stock's IMS
service.

Rules worth copying from stock:
- Carrier config gates the softkeys (C2): `allow_hold_in_ims_call`, `support_swap_after_merge_bool`,
  conference size. Verizon: no Hold key.
- Second incoming call during a call: play the call-waiting tone in the earpiece (never the ringer), show both.
- USSD type "1": keep the session and send the user's answer with another request 29; cancel (30) on Back/End.
- SIM PIN: show retries left before the last attempt; after 3 wrong PINs the PUK screen; 10 wrong PUKs kill the
  SIM — never retry automatically, never cache a PIN across SIM swaps.
- A PIN-locked SIM must still allow emergency calls (request 151, [J](J-emergency-dial-abi.md)).

Full acceptance needs a second far-end line: call A, call B arrives → answer (A held) → swap → merge (where the carrier
allows) → end one → end all; `*#06#`-style local codes never reach USSD; a balance USSD code on a carrier that supports
it; SIM PIN enabled, reboot → PIN screen → unlock → service.

Length convention (checked in librilfusion `dispatchString` / `dispatchStrings`): a single-string request
(29 SEND_USSD, 24 DTMF, 49 DTMF_START, 70 STK terminal response, 69 envelope) passes the C string with
**datalen = sizeof(char *)**, not its length; string-array requests pass `count * sizeof(char *)`.

**Verification level:** the command column was checked handler by handler in libmtk-ril
(`RmcCallControlChldRequestHandler::request*`, `RmcCallControlCommonRequestHandler::request*`,
`RmcCallControlImsRequestHandler::controlCall/explicitCallTransfer`). Also traced: 2177
HANGUP_WITH_REASON → `AT+ECHLD=1<n>,<reason>` or `AT+CHLD=8`; 99 EXIT_EMERGENCY_CALLBACK_MODE → `AT+VMEMEXIT`;
40 ANSWER → `ATA`; 53 SET_MUTE → `AT+CMUT=<n>`. Not traced per handler: call waiting, USSD and SIM PIN rows
(payload shapes are the AOSP ones; the commands are strings present in the library).

## Ringback tone: when the phone must play its own

Traced in `RmcCallControlUrcHandler::handleECPI` @0x27355c and `sendRingbackToneNotification` @0x2736b0.
The modem's call-progress line `+ECPI: <call id>,<msg type>,<in-band tone>,…` drives URC **1029**
`RINGBACK_TONE`, `int[1]` = 1 start / 0 stop:

| `+ECPI` msg type | in-band tone flag | Result |
|---|---|---|
| 2 (remote party alerting) | 0 — the network sends no audio | **start** local ringback (1029 = 1) |
| 2, 4 or 5 | 1 — network audio (early media / announcement) present | **stop** local ringback if it was playing (1029 = 0) |
| 6 (connected) | — | stop if playing |
| 133 (call ended) | — | stop if playing; state cleared |

So the phone plays the ringback tone only between 1029 = 1 and 1029 = 0, in the earpiece (or current call
route), never on the ringer; on VoLTE most networks send early media and no local tone is requested. The tone
itself is the standard country ringback (US: 440 + 480 Hz, 2 s on / 4 s off) from the tone generator.
Raw `ATD` through request 60 still produces `+ECPI` and therefore 1029, because the URC handler is independent
of how the call was placed.

## Notifications during calls (for the call-waiting / forwarding indicators)

Numbers from `docs/audit/ril-urc-map.json`; struct sizes and pointer offsets read from the RIL's data classes
(`RfxSuppServNotificationData` @0x22b6a4, `RfxCrssNotificationData` @0x1cb9fc: both copy a 20-byte struct).

| URC | Payload (ARM32, 20 bytes) | Meaning |
|---|---|---|
| **1011** SUPP_SVC_NOTIFICATION | `{ int notificationType; int code; int index; int type; char *number /* +0x10 */ }` (AOSP `RIL_SuppSvcNotification`) | type 0 = about the call I am making (`+CSSI`): code 0 unconditional forwarding active, 1 a conditional forwarding active, 2 call was forwarded, **3 call is waiting at the other side**, 5/6 outgoing/incoming calls barred. type 1 = about a call I receive or have (`+CSSU`): code 0 forwarded call, **2 put on hold by the other party, 3 retrieved**, 4 joined a conference, 5 held call released |
| **3025** CRSS_NOTIFICATION | `{ int code; int type; char *number /* +0x08 */; char *alphaid /* +0x0C */; int cli_validity /* +0x10 */ }` | MediaTek's carrier for `+CCWA` (a second call is waiting: number and name), `+CLIP`, `+COLP`, `+CDIP`; `cli_validity` 0 valid, 1 withheld, 2 not available (the code values follow the MediaTek header order CCWA, CDIP, CLIP, COLP — field layout traced, code values not) |
| **1018** CALL_RING | none on GSM/LTE | repeat ring while an incoming call is unanswered |
| **3027** SPEECH_CODEC_INFO | `int[1]` | codec of the active call (HD-voice icon: wideband codecs) |
| **1039** SRVCC_STATE_NOTIFY | `int[1]` | VoLTE call being handed to 3G/2G (keep the call UI, audio path changes) |

A waiting call still arrives through the incoming-call indication (3015, which must be approved) and
shows as state 5 in the call list; 3025 adds the caller's number and name early.

## `*67` / `*82` (hide / show caller ID for one call) — stock VoLTE handling

TCL's `TctImsPhoneCallTracker.dial` (tct-telephony-common): if the dialled string starts with `*67` it sets the
call's CLIR mode to **1 (invocation: hide my number)**, if it starts with `*82` to **2 (suppression: show my
number)**, and passes the digits on unchanged. Reason: on a circuit-switched call the US network itself acts on
`*67`; over VoLTE the IMS stack needs the CLIR flag.

The stock RIL itself writes CLIR 1/2 as a `#31#`/`*31#` prefix (`ATD#31#*67<number>;`), not the TS 27.007 `I`/`i`
modifiers; the bridge applies the same rule to raw dials ([S](S-call-settings.md), "Caller ID on outgoing calls").

Other TCL-only keys found in the same classes (`carrier_name_override_pnn_bool`,
`carrier_default_data_roaming_mode_int`, `carrier_data_recovery_disable_bool`, `carrier_gcs_*` data/dialling
switches) are set by no carrier file in this firmware, so they change nothing here.

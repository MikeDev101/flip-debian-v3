# Digits during a call (DTMF): what stock does

Sources: stock `vendor/lib/libmtk-ril.so` (symbols, strings, disassembly of three handlers) and the decompiled stock
framework and IMS service (class and method names, constants and call order only; no stock code is kept in the repo).
This port implements it in the RIL bridge (`build/tools/rild-dtmf.h`) and the call page (`build/gui/call_tones.c`);
verified on the phone: the far end decodes digits pressed on the earpiece and the loudspeaker (journey `call_audio`).

## The contract

| moment | RIL request | payload | AT command the stock library sends | handler |
|---|---|---|---|---|
| key goes down | `RIL_REQUEST_DTMF_START` (49) | one character as a string | `AT+EVTS=0,"<c>"` | `RmcCallControlCommonRequestHandler::requestDtmfStart` |
| key comes up | `RIL_REQUEST_DTMF_STOP` (50) | none | `AT+EVTS=1` | `…::requestDtmfStop` |
| one fixed-length tone | `RIL_REQUEST_DTMF` (24) | one character as a string | `AT+VTS=<c>` | `…::requestDtmf` |

Each mapping was read in the handler itself (the format string is loaded in the function named), not
inferred from the string table.

- **The same two requests serve ordinary and IMS (VoLTE/VoWiFi) calls.** The telephony framework's
  `GsmCdmaPhone.startDtmf/stopDtmf` call `CommandsInterface.startDtmf/stopDtmf` (requests 49/50 in `RIL`),
  and the stock IMS service's `ImsRILAdapter.startDtmf/stopDtmf` obtain request 49/50 on the same radio
  interface. There is no separate IMS tone command on the host side; what the modem does with `+EVTS` on an
  IMS call is inside the modem. So one adapter command covers every carrier and both call types.
- **Characters:** `GsmCdmaPhone` refuses anything that is not a 12-key character (`0-9`, `*`, `#`) before
  the request is made.
- **Order (stock IMS adapter, `DtmfQueueHandler`):** one tone request is outstanding at a time; the next is
  sent when the previous one is answered; at most 32 are queued; a start while a tone is already started is
  refused ("status conflict"); nothing is sent while a hold/swap (`CHLD`) request is pending. A start is
  always followed by its stop.

## What this port does

1. Bridge: tone start with one character and tone stop, as requests 49 and 50 with the payloads above, serialised as
   stock does (one outstanding, start and stop paired, not during a pending hold or swap), only while a call is
   active, with minimum and maximum tone lengths. A stop is sent on key release and whenever the key can no longer be
   released into the call: call ended, page covered, lid closed.
2. Call page: `0-9`, `*`, `#` while a call is active start on press and stop on release; the digits typed are shown;
   Back and the softkeys are unchanged.
3. The digits are never logged (they are PINs and account numbers as often as menu choices).

## Not traced

- Who uses request 24 (`AT+VTS`) on stock; pause characters in a dialled number (`,` `;`) and the post-dial
  sequence that sends the remaining digits after connect.
- The local key tone the caller hears in the earpiece (audio side).
- CDMA burst tones (`requestBurstDtmf`): not relevant to this modem's networks as far as known; not read.
- The modem's behaviour for `+EVTS` (in-band, RFC 4733, minimum duration). Not needed for the host contract.
- The exact refusal when no call is active.

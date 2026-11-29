# Service codes (USSD), ringback indication, and in-call actions in the radio adapter

Stock behaviour per [K](../../../docs/telephony/K-call-control-abi.md). Code: `build/tools/rild-ussd.h`,
`build/tools/rild-callctl.h`, `build/tools/flip-rild.c`.

## Service codes and ringback

| Interface | Meaning |
|---|---|
| `AT+FLIPUSSD=<code or answer>` | request 29 with the exact string (≤ 182 characters, no control characters or quotes); `OK` when the RIL accepted it |
| `AT+FLIPUSSD=` | request 30: cancel the session (Back/End/Home). Works while a send is still waiting for the radio; that send then answers `ERROR service code cancelled` |
| event `+FLIPUSSD: discarded` | a network reply that arrived after an accepted cancel (while the cancelled send was unanswered, and for 30 s after) was dropped: not stored, no session reopened |
| `AT+FLIPUSSD?` | `+FLIPUSSD: 0` idle, `1` sent, `2` the network waits for an answer |
| event `+FLIPUSSD: <type>,<bytes>` | URC 1006; type 0 final, 1 answer wanted, 2 ended by network, 3 other client, 4 not supported, 5 timeout. The text itself (a balance, an account detail) is never written to the event stream |
| `/run/flip/ussd` (0600, atomic) | first line the type, then the text with its line breaks, for the UI; removed when a new code is sent, so an old answer is never shown as the new one |
| `/run/flip-device/ringback` + event `+FLIPRINGBACK: 0/1` | URC 1029: play the local ringback tone while 1; forced to 0 when the call list is empty and at backend start |

Tests: `patches/test_rild_ussd.py` (one-shot code, menu session with answer and cancel, refusal, unsupported and
malformed replies, cancel while sending, ringback published once and cleared with the call), under ASan/UBSan.

Cancel has its own request record and guard; a new send is `busy` until the radio has answered the previous one; a
refused cancel leaves a pending send as it is; a radio that never answers ends the backend like every other request.
Limits: replies carry no session identity, so a reply of a cancelled session that arrives after the *next* code was
sent is shown as that code's answer, and a message the network starts by itself within 30 s of a cancel is dropped.

## Hold, resume, end one call

Carrier restrictions (for example no IMS hold on some operators) stay a decision of the caller, from the carrier
configuration, as stock does it. A RIL request that does not answer within 30 s ends the backend like every other
request (`wait_response`).

On the handset the GSM requests behind `AT+CHLD` answered OK without
acting on a VoLTE call (request 15) or crashed the RIL (request 12). So `AT+CHLD` from a client is refused
(`ERROR call action unsupported`, nothing sent); in-call actions are by call identity: `AT+FLIPHOLD`/`AT+FLIPRESUME`
(stock IMS requests 2084/2085, `int[1]` call id) and `AT+FLIPEND` (one of several: `AT+CHLD=1<index>` sent as AT).
A VoLTE hold or resume is confirmed, and published as `+FLIPCALL: 1,...` / `0,...`, from URC 3031 (`+ECPI` 131/132),
never from `+CLCC`, which lists a held VoLTE call as active.

| Interface | Meaning |
|---|---|
| `AT+CHLD=...` | refused before the radio |
| event `+FLIPSSN: <type>,<code>` | URC 1011 (forwarded, held or resumed by the other party, conference…); the number it may carry is not written anywhere |

Tests: `patches/test_rild_callctl.py` (every `AT+CHLD` refused, nothing sent, list unchanged; notifications passed
on without the number).

Not covered: merge, private talk and transfer (stock's merge is an operator-dependent IMS conference flow); hold on a
circuit-switched call (needs each call's bearer); the in-call UI and the meaning shown for each `+FLIPSSN` code.

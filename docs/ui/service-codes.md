# Service codes: the dialler and the shared Service page

Codes typed in the dialler are classified as stock classifies them and routed: local codes open their page, USSD
codes go to the shared Service page, emergency numbers are always calls. Built and tested on the host and the phone
without a network exchange: no live carrier code has been sent, so a real USSD answer, reply and cancel are not
proven. Sources: `build/gui/service.c`, the classifier in `tools/ux/mmi`
([README](../../tools/ux/mmi/README.md)); tests: `tools/ui-service-test.sh`, `tools/ui-dial-test.sh`.

## Keypad entry

From Home, `*` or `#` opens Phone with that symbol entered. In Phone, tapping `0` enters zero; holding it for
500 ms replaces that zero with `+` at the cursor. Another key, a covering page or closing the lid cancels the
replacement. These keys only edit the number; Call submits it.

## Routing

1. **Local codes**, handled as soon as the last `#` is typed, with no Call key, as stock: `*#06#` (the device
   identity page) and `*#07#` (the E-Label, [regulatory.md](regulatory.md)). Nothing else from the manufacturer's
   list.
2. On Call or the centre key: an emergency number is always a call (the native emergency decision is asked first);
   with airplane mode on, ordinary numbers and codes say "Airplane mode is on"; `1` calls voicemail. Otherwise
   `mmi_classify(text, {two-digit numbers, feature access codes})` with the carrier's published policy:

| Result | What the phone does |
|---|---|
| `MMI_CALL` | a voice call |
| `MMI_USSD` | the Service page (below) |
| `MMI_CALL_CLIR`, `MMI_SERVICE` (PIN/PUK, forwarding, waiting, barring, caller ID) | "Not supported": never dialled as a number, never sent as USSD. Forwarding, waiting and caller ID are in Settings › Call settings ([S-call-settings.md](../telephony/S-call-settings.md)) |
| refused | "Invalid code" |
| no carrier policy readable, and not a plain call | "Unavailable": an ambiguous service string is never guessed |

The policy (two-digit numbers, feature access codes) is published from the selected carrier configuration at
install, without reapplying APNs or resetting the modem; a missing or bad policy is not treated as an empty one.
Each dialler page's decision is cancelled when the page goes, and discarded after an edit or navigation; a call
covers the dialler and prevents a late outgoing action.

## The USSD exchange (one shared page, "Service")

| State | Screen | Keys |
|---|---|---|
| Sending | the code, shared loader | Back cancels (`AT+FLIPUSSD=`) |
| Answer, final (event type 0 or 2) | the network's text, wrapped, scrollable | OK and Back close |
| Answer, reply wanted (type 1) | the network's text and one text field (digits by default, T9 for letters) | Send (`AT+FLIPUSSD=<reply>`); Back cancels the session |
| Ended by the network, another client, not supported, timeout (2 without text, 3, 4, 5) | toast "Not supported" or "No answer"; the page closes | |
| Send refused (adapter `ERROR`, no service) | toast "Could not send"; back in the dialler with the code kept | |

- The text is read from `/run/flip/ussd` only after the matching event; the file is removed when a new code is sent,
  so an old answer is never shown as a new one. Nothing of it is written to a log or history. Network CRLF, CR and
  tabs are normalised for display after the byte count and UTF-8 are validated.
- One session at a time. Every new page asks the session state (`AT+FLIPUSSD?`) before sending; an inherited active
  session is cancelled rather than receiving the code as its reply. A call shows the call screen on top; the session
  is cancelled if the page is destroyed (Home, End), and the state is asked again when the page is shown after being
  covered. A pending cancel stops a new page or a late event from reopening it.
- A USSD message the network starts by itself opens the same page, as stock.
- "Sending" is bounded by the network's type 5 (timeout) event and by 30 s without any event: then "No answer" and a
  cancel, so the adapter is free for the next code.
- An event can arrive before the send's acknowledgement: it stays visible, and its outstanding callback cannot be
  reused by another Send. Call stays available while waiting.

## Adapter contract (`tools/telephony/callcontrol/README.md` is the reference)

| The page does | Adapter answers | The page then |
|---|---|---|
| `AT+FLIPUSSD=<code or reply>` | `OK`: the radio accepted it; the answer comes later as an event | stays on "Sending" until an event |
| | `ERROR service code <n>`: the radio refused | "Could not send", code kept |
| | `ERROR service code cancelled`: cancelled while sending | nothing; the page is already gone |
| | `ERROR service code busy`: the radio has not answered the previous send (only right after a cancel) | "Try again" |
| | `ERROR invalid service code`: longer than 182 characters, a quote or a control character | "Could not send" |
| `AT+FLIPUSSD=` (Back, End, Home, page destroyed) | `OK`, also while a send is pending; `ERROR service code <n>` if the radio refused the cancel | leaves either way; after a refused cancel the next state query decides |
| `AT+FLIPUSSD?` | `+FLIPUSSD: 0` idle, `1` sent, `2` the network waits for a reply | restores the page after it was covered |

Events: `+FLIPUSSD: <type>,<bytes>` (then the file is read); `+FLIPUSSD: discarded` (a reply that arrived after a
cancel and was dropped) is ignored. Two limits of the radio interface: a reply to a cancelled session that arrives
after the next code was sent is shown as that code's answer (replies carry no session identity), and a message the
network starts within 30 s after a cancel is dropped.

## Tests and captures

- The real ARM interface fixture: sending, answers, replies, cancel, Home, a call covering and resuming, late
  callbacks, invalid files, malformed Unicode; nine single-rule regressions fail it. `tools/ui-dial-test.sh` (all
  commands, calls, numbers and carrier messages synthetic): emergency first, policy, routing, refusals.
- On the phone: a synthetic final answer (type 0) through the production event reader, private file and page, closed
  with OK; the native adapter's read-only session queries; `*#21#` typed on the keypad reaches "Not supported", leaves
  the session idle with no text, and Back returns Home; the dialler's `*`, `#`, `+` and zero entry with no call or
  modem command made.
- Not covered: a live carrier USSD exchange, reply and cancel; outer-display presentation of an answer.
- Captures: [sending](156-service-sending.png), [answer](157-service-answer.png), [reply](158-service-question.png),
  [scrolling](159-service-long.png), [not supported](160-service-unsupported.png), dark 161-163; dialler refusals:
  [unsupported](164-dialer-service-unsupported.png), [dark](165-dialer-service-unsupported-dark.png),
  [unknown policy](166-dialer-policy-unavailable.png), [dark](167-dialer-policy-unavailable-dark.png).

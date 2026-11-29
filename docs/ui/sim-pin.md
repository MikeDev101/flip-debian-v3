# SIM PIN and PUK screens

**Built and host-tested** (`build/gui/sim_lock.c`; ARM QEMU fixture
`tests/ui_sim_lock_device.c` via `tools/ui-sim-lock-test.sh`, against a simulated SIM behind a stand-in adapter at
the AT+FLIP level). **Not on the phone; no code has been sent to a real SIM by this screen.** Adapter:
`build/tools/rild-simpin.h`, [R](../telephony/R-sim-pin-abi.md). Captures 850-879 in [README](README.md#sim-pin-and-puk).

## Stock reference (traced offline from the stock images; names and strings only)
This phone (Gflip6_NA_OM) uses JoySystemUI `com.tcl.keyguard.TclKeyguardSimPinPukMeView`
(layout `tcl_keyguard_sim_pin_puk_me_view`), not AOSP `KeyguardSimPinView`/`KeyguardSimPukView`. Settings is
TctSettings Security › "SIM card lock" (`com.tct.security.simcard.GlipIccSettingsActivity`). The emergency dialer is
`com.android.phone.EmergencyDialer` (TctGcsTeleService). Traced from the stock APKs' resource names.

## Rules
- A code is typed, sent once and forgotten: on standard input to `flip-modemd -c-`, never in argv, an event, a
  log, a toast or a setting. The module's buffers and the field's own copy are wiped when the request is
  submitted, on every stage change, when a page closes, on Home, and on the unlock screen when the screen goes
  dark or the lid closes (stock resets the keyguard entry on screen off).
- What the SIM says is shown: which code from `AT+CPIN?`, the tries from `AT+EPINC` (both read-only through the
  ordinary passthrough) and from the adapter's answer to each try. Nothing is guessed: no answer, no number.
- Every request carries a serial; an answer for an earlier SIM state, SIM, backend or page changes nothing.
- No instruction lines: stock's message texts are reduced to the title and the tries line.

## Unlock screen (keyguard)
| SIM asks for | Title | Content | Left | Centre | Right |
|---|---|---|---|---|---|
| PIN (`+CPIN: SIM PIN`) | SIM PIN | masked field, 4-8 digits; "2 / 3 tries left" once a try was wrong (stock `kg_pin_puk_remaining`), red at 1 | Emergency | OK at 4-8 digits | Erase while there is text, else nothing |
| PUK (`+CPIN: SIM PUK`, tries > 0) | PUK code → New PIN → Confirm PIN | PUK exactly 8 digits; "9 / 10 tries left" | Emergency | OK | Erase; Back to the previous step on New/Confirm |
| PUK with no tries left | — | no screen (stock `isPinPukOrMeRequiredOfPhoneId` is false); status bar "Unusable SIM" | | | |

- Back, Messages, Contacts and Camera do nothing; End returns to the unlock screen; the Call key and Emergency open
  the emergency dialer ("Emergency call": no History, no speed dial or voicemail hold; a number that is not an
  emergency number gets stock's "Emergency call is not available on this number"). While the SIM is locked the
  shell opens no other app from any page (`sim_lock_restricted`).
- Stock dismissals kept: SIM absent, SIM ready, airplane mode on (comes back when it goes off). A network
  ("PH-NET") lock is not a SIM PIN: no screen (stock's ME-lock flow is out of scope; status bar "SIM locked").
- Results: correct PIN "Code accepted", correct PUK "PIN unblocked" (stock toasts), the screen closes at once and is
  not shown again for 15 s while the SIM initialises; wrong "Incorrect PIN"/"Incorrect PUK" with the field cleared
  and the count; PIN at 0 tries: the screen follows the SIM to the PUK; last PUK wrong: "SIM is unusable".
  Refused by the adapter, radio or transport (including a timed-out job): "SIM PIN operation failed" / "SIM PUK
  operation failed", nothing retried by itself, the SIM asked again for its state and tries.
- Radio unavailable when the state is read: no guess, asked again every 5 s. A backend restart (status without a
  live process) changes nothing until a state is published again.
- Lid: the lid closing clears what was typed; opening shows the unlock screen. Nothing SIM-specific on the outer
  display (stock has none).

## Settings › Security › SIM card lock
Rows (stock AOSP strings shipped in TctSettings): "Lock SIM card" (switch, the state read back with
`AT+FLIPPINLOCK?`, never the state asked for) and "Change SIM PIN" (only while locked). Without a ready SIM both are
disabled and the switch row says "No SIM" / "SIM locked"; if the SIM does not answer, "Unavailable".
- Switch → "SIM PIN" page → `AT+FLIPPINLOCK=<1|0>,<pin>` → "SIM card locked" / "SIM card unlocked" (stock "The SIM
  card has been locked."), then read back; refusal "Can't enable PIN" / "Can't disable PIN" (stock).
- Change → "Current PIN" → "New PIN" → "Confirm PIN" → `AT+FLIPPINCHANGE=<old>,<new>` → "SIM PIN changed" (stock).
- Wrong PIN: stays on the page with the count (stock closes the page and says the count in a toast); at 0 tries the
  page closes and the unlock screen for the PUK comes on top.
- SIM removed with a page open: the page closes, "No SIM".

## Deliberate differences from stock
| Stock | Here | Why |
|---|---|---|
| Right softkey "Done", centre empty | Centre "OK", right Erase | OS rule C4 (centre = the obvious action) |
| No title; message line "Enter SIM PIN" / "Enter PUK Code" | Title "SIM PIN" / "PUK code" | no instruction text |
| Warning dialog after every wrong try with a long sentence | toast "Incorrect PIN" + "n / 3 tries left" line, red at 1 | no instruction text; the count stays visible |
| PUK sent on the confirm step | shared confirmation "Unlock SIM?" with the tries left, Unlock on the left softkey, OK does nothing | ten wrong PUKs destroy the SIM (design rule) |
| Settings radio list On/Off with Help | switch row + Change SIM PIN row | the OS's shared setting rows |
| Emergency dialer Options › "In Case of Emergency" | none | no emergency-info store exists yet |
| Emergency dialer closes on screen off | stays | not built |

## Phone acceptance
Only with a SIM whose PIN is known,
never more than one deliberate wrong PIN, never a PUK.

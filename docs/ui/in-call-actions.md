# In-call actions: one call (Mute, hold, resume) and two calls (waiting, swap, Add call)

The "Phone / in call" row of [STANDARD.md](STANDARD.md). Radio side: `build/tools/rild-callctl.h`
(`AT+FLIPHOLD=` / `AT+FLIPRESUME=<identity>`: IMS requests 2084/2085, the held state taken from the radio's
call-progress indication; `AT+CHLD` from clients refused). Hold and resume of one call were verified on the phone
from the call screen with a far-end line; two calls with journey `two_calls` (Add call, Swap call both ways, End
taking the held call back, a waiting call answered; the far end decoded the key tones in each part).

## One call
| Call | Left | Centre | Right | Options |
|---|---|---|---|---|
| ringing | Decline | Answer | Silence | none |
| dialing / ringing at the far end | Options | Speaker | End | Mute / Unmute |
| active | Options | Speaker | End | Mute / Unmute · Hold call · Add call |
| held ("On hold" on both displays) | Options | Speaker | End | Mute / Unmute · Resume call · Add call |

- Mute is in Options and shows as "· Muted" after the call state; the headset button's long press also mutes.
- "Hold call", "Resume call", "On hold", "Can't hold calls", "Can't resume call": stock GcsDialer / TeleService
  wording (`incall_content_description_hold` / `_unhold`, `incall_on_hold`, `incall_error_supp_service_hold` /
  `_resume`) without the full stop.
- Hold and resume name the call by the identity the adapter gives it (`flip-call hold|resume --call <identity>`).
  A call listed without an identity (taken from the call list when the interface started) offers Mute only.
- The screen shows only what the radio lists. An `OK` reply changes nothing by itself: the held or active line in
  the journal redraws the screen. A refusal or a radio error shows the stock toast and leaves the screen as it was.
  "Busy" means another hold/resume or a key tone is still with the radio, and nothing was sent. If the call ended
  meanwhile, no toast is shown and "Call ended" stays.
- An Options menu built for one state closes when the radio lists another one (the call held from elsewhere) or
  when the call ends.
- Key tones are sent only while the call is active ([call-keypad.md](call-keypad.md)). Speech stays open while the
  call is held (the audio owner keeps it for any call below "ringing").

### Mute in stock

`InCallFragment` sets the left softkey to `incall_label_mute` "Mute" or, when muted, `in_call_unmute` "Unmute"
(`updateMenuBar(mMutedStringId, mSpeakerStringId, incall_content_description_options, menu)`: left Mute, centre
speaker, right Options). The centre is drawn as a picture by `StringTransferToImage`:
`quantum_ic_volume_up_vd_theme_24` while the earpiece is in use, `ic_volume_off` on the loudspeaker, or the word
"Sound" (`incall_label_audio`) when a headset or Bluetooth route exists. The in-call button grid that would show a
checked Mute button is hidden: `incall_num_rows` is 0 unless the usable height reaches 320 dp (`values-h320dp`
gives 1; the whole screen is 320 dp and the status bar takes part of it), and `updateButtonStates` returns 0, so
`InCallFragment` hides `incall_pager`. Stock shows mute only in the softkey's word; ours gives that key to Options
and shows "· Muted" on the status line.

## Two calls
The screen is about one call: the ringing one, else the active or dialled one, else the held one. The other call is
named under it ("<name> · On hold", "· Connected", "· Calling", "· Incoming call").

| Calls | Left | Centre | Right | Options |
|---|---|---|---|---|
| a call waits over an active one | Decline | Answer | Silence | none |
| active, another held | Options | Speaker | End | Mute / Unmute · Swap call |
| an added call being dialled, the first held | Options | Speaker | End | Mute / Unmute |

- Answer holds the active call first (ending a held call in the way, or a call still being dialled), then answers.
- Decline refuses only the waiting call. End ends the active (or dialled) call first, then a ringing one, then a
  held one; a held call left alone by it is taken back unless a call rings.
- Add call opens the dialler ("1" calls voicemail there too); dialling holds the active call first and takes it back
  when the dial fails. With two calls, Add call is not offered and a dial says "Can't add call".
- The headset button with two calls: short swaps, long ends the current call. The lid ends every call, ringing first,
  unless the talk is on a wired headset; then only a waiting call is refused.
- Refusals: "Can't switch calls", "Can't hold calls", "Can't resume call", "Call failed" (stock wording without the
  full stop); "Busy" while another call action is with the radio.
- A waiting call plays stock's call-waiting tone on the call's stream; beside a held call only (stock rings there)
  the same tone stands in for the ringtone, which cannot play while the held call keeps speech open.
- The voicemail number shows as "Voicemail" here and in Call history (stock CallerInfo).

## Not covered
- Merge call, Manage calls and conference: not traced or proven on this radio, not offered.
- Carrier rules: stock hides Hold per carrier configuration (`allow_hold_in_ims_call`). Here Hold is always
  offered, and an operator that refuses it gets "Can't hold calls".
- A far-end hold ("+FLIPSSN: 1,2") and other network notices are not shown (stock shows only "Forwarded call" as a
  toast; its dialer ignores the rest).

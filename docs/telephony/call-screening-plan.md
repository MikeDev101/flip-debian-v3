# Call screening, local answering machine and transcripts (Vortex V3): plan

Asked for by the owner on 2026-12-30. Part 1 works on the phone (2026-12-30, the owner's calls); the rest is not built. "Read" below means read in our code or the vendor's; it was not tried on the phone.

## What is there already

| Need | State |
| --- | --- |
| Refuse a call before it rings | The modem announces a call with its number and waits: `+EAIC`. `mm-plugin-vortex.c` always allows it (`AT+EAIC=0`); 1 refuses (read in stock's RIL, not tried or used) |
| Send one contact's calls to voicemail | Route to voicemail (Contacts), ended by `flip-call-event` once it rings |
| Caller's name from the network | In `+ECPI`, taken since 2026-12-23. No call with a name has been seen yet |
| Record the caller | "VUL Capture Source" = "Modem Downlink", measured on the phone 2026-12-22 |
| Play a sound to the caller | **Missing.** The kernel joins only the microphone to the modem's input (O17/O18). Playback (I05/I06) has to be joined to it: a kernel change, so a flash |
| List, play, call back, delete | The Voicemail app; `state` and `list` are its whole contract |

## 1. Which calls may ring

Settings > Call settings > **Blocked calls** (`build/gui/call_filter.c`): **Allow calls from** Anyone (default) / Anyone except / Contacts only; "Anyone except" shows two switches, Block unknown (in no contact)
and Block restricted (withheld). **Blocked numbers**: a list, added to there or with "Block number" on a call in Call history.

- One function decides, `fc_screen` (`tools/ux/contacts`), for the ring hook (`flip-call-event`, through `flip-contacts screen`) and the call screen. The hook ends such a call at once by its identity
  (`flip-call block`), as Route to voicemail always did; the phone does not ring or light up. The `+EAIC` step was not used: it would need the same decision a third time, inside ModemManager.
- The choices are files in `/etc/flip`: `call_filter`, `call_filter_unknown`, `call_filter_restricted`, `blocked_numbers`. What cannot be read blocks nobody.
- Call history shows the call with a cross, "Blocked" in its Details; it is not a missed call and nothing is told of it.
- For 48 hours after an emergency number is dialled nobody is blocked or sent to voicemail, as in stock Android: its operator may call back.
- What the caller gets is the carrier's answer to a refused call, probably its voicemail. To be seen on the phone. That voicemail is then listed as any other.
- Texts from a blocked number still come: "Block number" is therefore not offered in Messages.
- **Spam**: no switch. T-Mobile's Scam Block is on for the owner's line (2026-12-30), so calls it labels never reach the phone. No number is sent to a lookup service.

## 2. Answering machine on the phone

- **When it answers.** The carrier's ring time cannot be relied on: T-Mobile's settings for this line listed no voicemail forwarding (2026-12-29), so probably no time either. The phone measures it instead: a call that
  the carrier takes away while it rings unanswered gives the seconds. The answering machine answers 5 s before the shortest seen; 15 s until one is known. The owner can pick a shorter time.
- **Greeting.** Recorded by the owner in the app, or a text spoken by a small voice. `flite` (602 KB installed) or `espeak-ng` (3.8 MB) from Debian; both sound like a machine. The sound is made once and kept.
- **Taking it.** Answer, greeting to the caller, tone, record up to 2 minutes or until silence or hang-up. Loudspeaker and earpiece silent, microphone not joined. The screen shows "Taking a message" with **Answer** (talk to
  the caller at once) and **Hang up**.
- **Carrier's voicemail stays the fallback** when the phone is off, has no signal, is in a call, or the answering machine fails before it answers.
- The message is a file and a row in the same Voicemail list, marked as taken by the phone.

## 3. Transcripts on the phone

- One program that runs once per message at low priority, then ends: no memory in use otherwise. The text goes under the row and into the notification.
- Candidates, all offline: a 20M-parameter streaming Zipformer (sherpa-onnx; its makers name Cortex-A7 as a target), Vosk small English (40 MB; about 10 % wrong words on clean speech), whisper.cpp tiny.en.
- No speed or accuracy on this processor (4 x Cortex-A53, 1.7 GB) or on telephone sound was found. Measure first, with made-up messages: seconds per second of speech, peak memory, wrong words. Limit: a 30 s message within
  60 s and 400 MB. The sound of a phone call is worse than what these figures are for, so expect mistakes.

## 4. Whose voicemails

Voicemail > Options > Settings: **Carrier voicemail** on/off (as now) and **Answering machine** on/off. Off for the carrier only stops fetching: T-Mobile does not let visual voicemail be turned off again, and it still takes the
calls. Stopping it from answering means changing the line's forwarding at the carrier; not planned until reading it shows a rule to change.

## Order, each with its check on the phone

1. **Calls allowed** (plugin, settings, history): first, the owner's choice of 2026-12-30, before power management. No kernel change. Check: from the owner's other device, in and out of Contacts, and withheld. Refusal has to be seen from the caller's side: where does the call go?
2. **Transcripts**: measure the three candidates, then add the best. Works on carrier voicemails at once.
3. **Playback into the call**: the kernel path, on a flash. Check: the other phone hears the greeting.
4. **Answering machine** on top of 3.

## Needs the owner

A flash for 3; test calls between the owner's two phones; the install of each step.

# A real far end: Google Voice, driven headless on the build host

A Google Voice account of your own, signed in on the build host, as the far end of test calls and texts: what the
other side sends, receives and hears becomes checkable by a machine. **The phone itself is not touched by this tool**;
what the phone shows is checked with the phone-side tools.

## Setup (done once, by a person; nothing here is in git)
- Sign in to voice.google.com in Firefox and copy that profile to
  `~/snap/firefox/common/flip-far-end` (private, mode 700), which this tool runs headless with Firefox's own
  automation interface on 127.0.0.1:2829 only.
- `~/.local/share/flip-far-end/phone-number`: the handset's own number, mode 600.
- `~/.local/share/flip-far-end/voice-number`: the Voice account's number (read from Voice's settings), mode
  600, for phone-side journeys that text or call Voice.
Neither number, nor the account, is ever printed by the tool or written to git or logs.

## Use
    tools/telephony/far-end/voice.py status
    tools/telephony/far-end/voice.py send-text "flip far-end test 1"      # to the handset's own number
    tools/telephony/far-end/voice.py send-picture                         # a picture message: a test card made
                                                                          # on the host (bars and a disc, no text)
    tools/telephony/far-end/voice.py last-texts --count 5                 # in|out<TAB>text, oldest first
A text counts as sent only when it is shown as an outgoing message in the conversation without an error
status (an earlier version reported "sent" from the absence of an error and was wrong twice; fixed).
The tool refuses any destination that is not a full 10-15 digit number, so emergency and service numbers
cannot be used, and uses the handset's number unless `--to` is given.

## Calls (built 2026-11-17; NOT yet run against the handset)
    tools/telephony/far-end/voice.py call --hold 20       # Voice calls the handset and stays 20 s once its own call is up
                                                          # ("connected" comes ~3 s after dialling, before the handset
                                                          # rings ~13 s after it: it does not mean the handset answered)
    tools/telephony/far-end/voice.py answer --wait 60 --hold 20   # the handset calls Voice; Voice answers
Each prints one JSON object: events (dialled, connected, ended by whom, with seconds) and what Voice heard from
the handset while connected: `digits` (keypad tones decoded from the received audio) and the received level per
second in dBFS. That answers "does the other side hear the digits" and "is there audio at all" by machine.
- The headless profile uses Firefox's fake microphone (`media.navigator.streams.fake`), so the handset hears a
  test tone from Voice, and autoplay is allowed so received audio is decoded.
- `listen.js` taps every remote audio stream the page plays and decodes keypad tones, one decoder per stream (a
  shared one decoded nothing when a call had several live streams, 2026-11-23; `test_listen.py` runs it under Node) (Goertzel on 21 ms blocks;
  a key needs one low and one high tone carrying most of the energy, each 8x its neighbours, for two blocks).
  Self-test without any call, over a real local WebRTC loopback (Opus) in a separate tab (`loopback.js`):
  all 12 keys exact; keys between plain 1 kHz tones and under noise exact; plain tones alone decode nothing.
- The headless profile also allows notifications and the microphone (`permissions.default.desktop-notification`,
  `permissions.default.microphone` = 1). Without them (first window, 2026-11-17 17:36) the handset's calls reached
  the account (two missed calls in Voice's history) but the browser was never rung: no dialog, no new control.
  Whether the permissions fix that is not yet proven.
- Hard limits: 1..180 s; the handset's own number unless `--to`; full numbers only; Voice always hangs up.
- The account has anonymous caller ID ON (Voice's Calls page offers "Turn off"), so a call from Voice reaches
  the handset as a private number. Left as it is; it tests the private-caller path. Turning it off is a
  setting change on the Voice account and is not done by this tool.
- Not known until the first real call: Voice's in-call labels (the tool looks for "End call"/"Hang up",
  "Answer", and a m:ss timer), and whether the carrier passes the handset's tones in-band to Voice.

## Not yet
Reading delivery receipts, MMS. Google may at any time ask for the sign-in again or block an automated
session: then `status` says NOT signed in and a person has to sign in again.

## The handset is never made to sound (2026-11-21)
`call`, `send-text` and `send-picture` refuse ("the handset would sound") unless the handset's ringer mode is Silent or the
sound for that kind (`call_sound`, `message_tone`) is off, read over the cable before anything is sent; anything
unreadable counts as not quiet. `--audible` lifts it, for an agreed audible window only. Added after a call placed
by hand rang the phone in Normal mode. Checked: with the handset in Silent the check passes; with Normal mode and the
ringtone on it refuses.

## When the browser hangs

Seen 2026-11-24 after Voice refused a call during the `stress` journey: `voice.py status` then times out in
marionette.py (`TimeoutError` reading the automation socket) and every journey stops at its far-end check. Recovery:
stop the headless Firefox of this profile (`pgrep -f 'profile .*flip-far-end'`, SIGTERM), then `voice.py start` and
`voice.py status` (the sign-in lives in the profile: "signed in" again). Nothing on the handset is involved.

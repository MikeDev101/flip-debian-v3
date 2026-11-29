# How the stock phone presents an emergency alert

The presentation as the stock 4058G does it, read from the decoded `FPWea.apk` (`res/values`, `res/raw`) and the
channel table in `tools/telephony/cellbroadcast/channels.json`. Values are the product's, not generic AOSP.

## What the user sees and hears

| Element | Stock value |
|---|---|
| Title by category | "Presidential alert" (`cmas_presidential_level_alert`; newer wording "National alert" also present), "Emergency alert: Extreme", "Emergency alert: Severe", "Child abduction (Amber alert)", "Required monthly test", "Emergency alert (exercise)", "Emergency alert (operator)"; public safety and ETWS have their own titles |
| Body | the broadcast text as sent, with its time; no truncation; kept in history |
| Screen | full-screen dialog over anything (also over the lock/idle screen and the outer display wakes); one key dismisses (`OK`); a second alert queues behind the first |
| Tone | `res/raw/default_tone.ogg`, **10.5 s**; ETWS uses its own 10 s tones by type (`etws_earthquake`, `etws_tsunami`, `etws_other_disaster`, `etws_default`); `info.ogg`/`area.ogg` 0.6 s for non-emergency information |
| Vibration | `default_vibration_pattern` (ms, off/on…): 0, 2000, 500, 1000, 500, 1000, 500, 2000, 500, 1000, 500, 1000 (the WEA cadence, 10.5 s, in step with the tone); non-emergency: 0, 350, 250, 350 |
| Silent / vibrate / do-not-disturb | `override_dnd_default = false` and no range in the stock table sets `override_dnd`: the alert **follows the ringer mode** on this product (silent → screen only; vibrate → vibration + screen), which is how the AOSP 11 receiver treats `override_dnd = false`. The screen always shows |
| During a call | `enable_alert_handling_during_call = false`: no tone and no full-screen interruption while a call is active; stock posts it as an ordinary notification instead (resource flag from the product; the notification-only behaviour is the AOSP 11 receiver's, not re-traced in this APK) |
| Reminder | "Alert reminder": choices every 1, 2 or 15 minutes, or off (values `1 2 5 15 0`, active `1 2 15 0`); `first_reminder_interval_in_min = 0`; the reminder plays "at regular volume" until the alert is acknowledged |
| Text-to-speech | default on in resources but the setting is hidden (`show_alert_speech_setting = false`); not needed for parity on a phone without TTS |
| After the first non-presidential alert | one-time question "You are currently receiving wireless emergency alerts. Would you like to continue receiving…" (`disable_opt_out_dialog = false`) |

## What the user can switch (Settings › Emergency alerts), and defaults

| Setting | Shown | Default |
|---|---|---|
| Allow alerts (main switch) | yes | on — turning it off never silences presidential alerts |
| Extreme alerts | yes | on |
| Severe alerts | yes | on; **forced off when Extreme is off** (`disable_severe_when_extreme_disabled`) |
| AMBER alerts | yes | on |
| Public safety messages | yes | on |
| State/local tests | yes | off |
| Test alerts (monthly test, exercise, operator) | yes (one switch; no separate exercise/operator switches) | off |
| Vibration | yes | on |
| Presidential alerts | **not shown** — cannot be disabled | always on |
| Override do-not-disturb, audio on/off, speech | not shown | — |
| Alert reminder | yes | off |

`cell_broadcast.enabled_ranges(cfg, prefs)` already takes these switches (`enable_alerts_master_toggle`,
`enable_cmas_extreme_threat_alerts`, `…severe…`, `…amber…`, `enable_public_safety_messages`,
`enable_state_local_test_alerts`, `enable_test_alerts`); after a change, rewrite the channel file and send
`AT+FLIPCB`.

## Rules that are easy to miss
- Additional-language channels (4383–4397, `filter_language`): shown only when the message language matches the
  phone's language; otherwise ignored, not stored.
- 4400 is the geo-fencing trigger, never shown to the user. Without device-based geo-targeting (needs a
  location fix) the stock fallback is to **show** the alert it refers to, not to drop it.
- Duplicates within 24 h are not shown again; an update of the same alert (changed update number) is.
- Alerts are not SMS: no reply, no sender; stock does not mark them into the SMS inbox (history is separate).
- Test categories are off by default, so the required monthly test is the natural acceptance signal only after
  the user (or the tester) turns "Test alerts" on.

## Minimum for parity on this phone
Full-screen alert with category title, text and time; 10.5 s tone + vibration pattern honouring the ringer mode;
no interruption during a call; outer-display banner; history list; the eight switches above; reminder optional.
The tone files are the phone's own (`default_tone.ogg` etc.) and fall under the proprietary-data rule in
SECURITY.md: copy from the device image, do not redistribute.

## Where the tones are (for the build)
Inside the stock system image: `/system/priv-app/FPWea/FPWea.apk`, entries `res/raw/default_tone.ogg` (22 720
bytes, 10.5 s), `etws_default.ogg`, `etws_earthquake.ogg`, `etws_tsunami.ogg`, `etws_other_disaster.ogg` (10 s
each), `info.ogg` and `area.ogg` (0.6 s). They are stored uncompressed-or-deflated zip entries, so `unzip -p
FPWea.apk res/raw/default_tone.ogg` during runtime extraction is enough; Ogg Vorbis, playable by the existing
audio path without conversion. Same proprietary-data rule as the other stock files: extracted from the user's
own image at build time, never committed.

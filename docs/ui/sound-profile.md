# Silent and Vibrate (ringer modes)

Below the lowest volume level the keys reach Vibrate, then Silent, as stock's ring-volume dialog does. Verified on the
phone with real texts and calls from a far-end line (journey `ringer`).

## Stock reference (traced offline, TctSettings)
- There is no Silent or Vibrate row in stock Settings. `com.tct.notification.SilentModePreferenceController` (key
  `silent_mode_switch`, "Silent mode") exists in the APK but nothing constructs it and no preference XML names it.
- The ringer modes live in the ring-volume dialog (`com.tct.sound.TctSoundVolumeDialogActivity`, opened from
  Settings › Sound & vibration › Volume, `TctVolumeFragment`): Down (DPAD_DOWN 0x14 or VOLUME_DOWN 0x19) at ring
  volume 0 goes to Vibrate (`setRingerModeInternal(1)`), Down again to Silent (0); Up from Silent goes to Vibrate, then
  to Normal (2) at volume 1. The dialog shows a Silent view and a Vibrate view in place of the level. These are AOSP's
  AudioManager ringer modes: 0 Silent, 1 Vibrate, 2 Normal.
- Sound & vibration (`sound_settings.xml`): Volume (`phone_volume`), Vibrate when ringing, Phone ringtone,
  Notification ringtone, Dial pad tones. Stock keeps separate stream volumes (ring, media, alarm, call).

## Ours
- Dial pad tones (`dial_tones`, on as stock): a digit, * or # in the dialer sounds its DTMF tone for 120 ms, only while the
  ringer is on Normal and nothing else plays (`flip-audiod` `key`; stock: `ToneGenerator` at relative volume 80).
- One volume for media and ringing ([volume.md](volume.md)): 0-15 outside calls, 1-7 in a call, shown by the volume
  keys' panel and on Settings › Sound & vibration › Volume.
- Settings › Sound & vibration, grouped as stock: Volume (the row says the level, or Vibrate, or Silent, and opens the
  volume control), Ringtone, Message tone, Call vibration, Message vibration.
- The mode is stored as stock's numbers in `/etc/flip/ringer_mode`; missing or unreadable means Normal, so a call is
  never hidden.
- Below the lowest level of the volume, with the keys outside calls and playback and with the Volume page's slider:
  Vibrate, then Silent; Up comes back through Vibrate to level 1. The keys, the order, the three modes, their stored
  numbers and what follows them are stock's; only the volume they sit under is shared with media, because there is
  one volume here. In a call and during playback (Music, a clip in a viewer, an inline voice note) the keys set that
  volume, stop at its lowest level and never change the mode (stock: the dialog belongs to the ring stream).
- What follows the mode (AOSP): **Silent**: no ring, no message tone, no low-battery tone, no vibration. **Vibrate**:
  no ring or tone; calls and messages vibrate whatever their switches say. **Normal**: as set. Emergency alerts keep
  their own rules. The ring hook rings only in Normal.
- **Alarms** never read the mode (AOSP). But at volume 0, the level the way into Vibrate and Silent passes, the audio
  service sounds no ring and no alarm: the alarm shows its page and vibrates if its Vibrate is on. TCL stock does the
  same (its `AlarmKlaxon` sounds only in Normal). An alarm sounds in Silent only if the volume was raised since (the
  keys during music).
- Status-bar marks for Vibrate and Silent (stock JoySystemUI `stat_sys_ringer_vibrate` / `stat_sys_ringer_silent`).

## Tests
- On the phone (journey `ringer`), the result of a mode is measured on the phone itself: the audio service's "a
  playback is in progress" (its status, five times a second) and the vibrator's "running" (its `activate`, twenty
  times a second). Each run first shows that both can say yes: a tone on the earpiece at level 1 is seen as sound,
  the buzz of entering Vibrate as vibration.
  - Volume Down to the lowest level, then Vibrate (stored 1), Silent (stored 0), nothing below; Settings › Sound &
    vibration says Silent; Up: Vibrate, level 1 and Normal.
  - Vibrate: a far-end text and a far-end call (left to ring) each vibrated and made no sound, with both vibration
    switches off.
  - Silent with the volume at level 5 (so that only the mode keeps the phone quiet): a far-end text and a far-end
    call made no sound and no vibration; both arrived.
  - The journey's conversation and calls are deleted through Select; mode and volume are put back.
- Host only: the keys during music and in a call (music on the phone is audible), the low-battery tone in each mode
  (needs a low battery), the alarm in Silent.
- Captures: 888-895 (the Volume page and the keys' panel in each mode, light and dark), 898-899 (Sound & vibration
  with the Volume row saying Vibrate), 48 and 896 (Sound & vibration), 12 and 897 (Notifications).

## Not built
A separate ring volume and an alarm volume (stock's streams; when they exist, the modes sit under the ring volume), and
a quick way to Silent such as a long press (stock has none on this phone).

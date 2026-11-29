# Volume: one setting, stock's fifteen media steps, the seven stock levels in a call

One stored volume serves media and calls: fifteen steps outside a call, stock's seven levels in one. On the phone
the receiver gain and the modem level follow all seven stock levels (read from the audio library's log and the
earpiece amplifier, with the loudspeaker off), and two-way speech was confirmed by ear on a live call.

| Sound page during a call | Volume key during a call | Sound page otherwise |
| --- | --- | --- |
| ![Seven positions](152-volume-call-steps.png) | ![Level shown](153-volume-call-key.png) | ![Fifteen steps](154-volume-media.png) |

The captures pose the states with synthetic data (a call to a fixture contact, stored value 60); settings and the
audio command are stand-ins.

**Below the lowest level: Vibrate and Silent** ([sound-profile.md](sound-profile.md)). Outside calls and playback,
Down at level 0 goes to Vibrate and then Silent; Up comes back through Vibrate to level 1. The keys and the Volume
page's Left and Right do the same. The modes do not change the stored volume. The Volume page is the first row of
Settings › Sound & vibration, which also holds the ringtone, the message tone and the two vibration switches
([the page](48-settings-sound.png)).

| Volume page, Vibrate | Volume page, Silent | Volume Down at level 0 | Volume Down in Vibrate |
| --- | --- | --- | --- |
| ![Vibrate](888-ringer-sound-vibrate.png) | ![Silent](891-ringer-sound-silent-dark.png) | ![Vibrate](892-ringer-key-vibrate.png) | ![Silent](895-ringer-key-silent-dark.png) |

## The setting

- One stored volume, `/etc/flip/volume` (0..100); the audio service's `volume N` command applies it. The interface
  and the audio owner share one bounded integer reader. An absent, malformed or out-of-range value means 70 % for
  media and stock level 4 of 7 in a call; opening Sound leaves the file as it is.
  [Media fallback](261-sound-invalid-media.png) · [Call fallback](264-sound-invalid-call-dark.png).
- **Media** (no call): stock's fifteen steps (AudioService `MAX_STREAM_VOLUME` for STREAM_MUSIC is 15, no
  `ro.config.media_vol_steps` override; TctSettings `TctSoundVolumeDialogActivity` shows 0..15, one step per key,
  the step as a number). The keys and the Sound slider move one step; the slider reads "11 / 15". Step n is stored
  as `round(n * 100 / 15)` (0, 7, 13, 20, 27, 33, 40, 47, 53, 60, 67, 73, 80, 87, 93, 100); a stored value between
  steps shows at the nearer step and is kept until changed. The audio service applies it as a software gain.
  Default 70 while nothing is stored (step 11; stock's `ro.config.media_vol_default` is also 11, which would be
  stored as 73).
  Stock trace: `services.jar` `AudioService.<clinit>` `MAX_STREAM_VOLUME` and `onInitStreams` reading
  `ro.config.media_vol_steps`; the product `build.prop` sets only `ro.config.media_vol_default=11`,
  `ro.config.ring_vol_default=11`, `ro.config.vc_call_vol_default=4`; TctSettings
  `TctSoundVolumeDialogActivity.onCreate` (`mCount = 15` for media and alert volume) and `onKeyDown` (DPAD and
  VOLUME up and down change the step by one).
- **Voice call** (dialling, alerting or connected): seven levels, as stock. Level = `min(7, value * 7 / 100 + 1)`
  (a low stored value such as 10 is level 1); the seven positions are stored as 0, 17, 33, 50, 67, 83, 100. The
  keys' panel says "Call" with seven segments; the Sound slider has seven positions and reads "5 / 7". While nothing
  is stored a call starts at stock's default, level 4. The audio service applies the same rule to the same value:
  - the **modem side** gets the level itself (1..7; never 0, which would mute the downlink), before speech opens for
    a new call and whenever it changes;
  - the **analog side** gets the same level through the stock index entry (`setAnalogVolume`), on the table of the
    device in use (earpiece or loudspeaker), at call start, at every route change and on every change of level; the
    float entry is still given first because the library re-applies its remembered float when routing. Narrowband
    earpiece, levels 1..7: -10, -8, -5, -2, +1, +4, +7 dB.
- **Ringing**: the keys silence the ring and do not change the volume.
- The Sound page follows a call starting, ending or failing to start while it is open, and the keys move an open
  slider. Looking at the page writes nothing. During a call the page hides Test; Test offers Stop while playing,
  keeps the media route and reports "Volume muted" or "Audio busy"; Back and screen changes cancel the preview.
- Changes go to the audio service one at a time; presses made meanwhile are merged and the last value is sent when
  the first returns.
- If the service refuses a change ("Audio unavailable"), the stored value, slider and label go back to the last
  value it accepted. In the service a change is float, modem level, analog level; if a later step fails the earlier
  ones are put back in reverse order, so the two halves never disagree. A change queued behind a refused one is
  dropped with it.
- If the setting cannot be saved, nothing is sent and only the save error is shown.

## The keys' panel

Every volume key shows stock's volume dialog in the middle of the screen (`page_volume_panel`,
`build/gui/ui_components.c`): the stream's name ("Call" in a call, "Media" during playback, else "Alert sounds"),
the speaker, a column of the scale's segments (7 or 15) filled to the level, and the level as a number; in Vibrate
or Silent, stock's mark and the word alone. It takes no keys and goes 3 s after the last change; while it is up it
follows the level, the mode, a call starting or ending, and a refused change put back. Over the Sound page the keys
move the slider and no panel opens.

Stock: the in-call screen does not take the volume keys. `InCallActivity.onKeyDown` passes keys to
`InCallFragment.onKeyDown` (DTMF digits only) and `InCallActivityCommon.onKeyDown`, which handles only CALL (5),
CAMERA (27), the debug slash (76) and MUTE (91, a key this phone lacks). The keys reach the framework, and
`AudioService` (`getActiveStreamType`: `STREAM_VOICE_CALL` in a call, `DEFAULT_VOL_STREAM_NO_PLAYBACK` = 2, ring,
otherwise, music while it plays) asks SystemUI for its dialog. In JoySystemUI, `VolumeDialogComponent.createDefault`
builds `VolumeDialogImpl` (`VolumeDialogGCImpl` only when `TclNaConfig.isGc()`), layout `feature_volume_dialog`
with one `smart_volume_dialog_row` per stream; with every row's `defaultStream` false, `shouldBeVisibleH` shows only
the active stream's row:

- a card in the middle of the screen (`rounded_bg_full`, 6 dp corners; the window's `dimAmount` is 0.3), the row
  190 x 180 dp inside 8 dp of padding;
- header `volume_row_header`: the stream's label (`VolumeDialogControllerImpl.STREAMS`): "Call"
  (`stream_voice_call`), "Bluetooth" (`stream_bluetooth_sco`), "Media" (`stream_music`), "Alert sounds"
  (`stream_ring_fp`); 22 px;
- left `volume_row_icon` (`alert`, a 40 x 40 speaker; `media_normal` / `media_zero` for music); centre a 22 x 93 dp
  `SondVolumeAbsSeekBar` between the `volume_up` / `volume_down` arrows: `setItemcount(levelMax)` segments (item
  height `(93 - (n+1)*2)/n`, 2 px apart) filled from the bottom, `sound_bar_progress_color` #4484cc on
  `sound_background_color` #dadada; right `sound_size_show`: the level as a number (music at 0: "Off"), 22 px;
- for the ring stream in Vibrate or Silent the row is replaced by `sound_vibrate_only_view` (`vibrate_only`,
  50 x 50, "Vibrate Only") or `sound_silent_view` (`silent`, "Silent");
- dismissed `DIALOG_TIMEOUT_MILLIS` = 3000 ms after the last change (`computeTimeoutH`).

Not built: stock's "Bluetooth" panel for call audio on a Bluetooth headset (it moves `STREAM_BLUETOOTH_SCO`; the
interface would need that route from the audio service's status), and stock's lid-closed volume view on the outer
display (`com.tcl.keyguard.KeyguardSmallVolume`, `keyguard_small_volume_view.xml`: title, image, level,
vibrate-only view).

## How stock sets the call level

| Fact | Source |
|---|---|
| Stock call volume has seven positions, 1..7, default 4 | `AudioService` (max 7, min 1); product `build.prop` `ro.config.vc_call_vol_default=4`, no `vc_call_vol_steps` |
| The policy passes the stream index unchanged to the audio library as `volumeStreamType` / `volumeDevice` / `volumeIndex` | `AudioPolicyManagerCustomImpl::gainTable_applyAnalogGainFromCheckAndSetVolume` → `setVolumeParameterToHAL` |
| The library answers those keys with two calls: `setAnalogVolume(stream, device, index, false)`, then `setVolumeIndex(stream, device, index)` | `AudioALSAHardware::setParameters`, 0x11d3dc and 0x11d3f0 |
| `setVolumeIndex` is the **modem side**: index 0 in a call mutes the downlink; otherwise `SpeechDriverNormal::setMDVolumeIndex` stores index - 1 and, with speech on, refreshes the speech parameters for that level. The driver starts at 3 (= stock level 4) | 0x1ad158, 0xba8f4, constructor at 0xb2e6c |
| `setAnalogVolume` in call mode hands the index to the speech gain function, which clamps above 7 | 0xd20e0, 0xd26ec |
| The earpiece tables are per band, seven entries: narrowband `dl_gain` 19,16,13,10,7,4,1; wideband 20,17,14,11,8,5,2 (indices into a gain map: narrowband total -11, -8, -5, -2, +1, +4, +7 dB; analog part -10, -8, -5, -2, +1, +4, +7 dB) | `SpeechVol_AudioParam.xml` (`NB,RCV,GSM`, `WB,RCV,GSM`), `VolumeGainMap_AudioParam.xml` |
| The loader writes a mute level (digital -64 dB) into slot 0 and the seven entries into slots 1..7 | `GainTableParamParser::updateSpeechVol`, loop at 0xd7f1c |
| The float entry yields indices 1..6 only | `(int)(v * 5) + 1` in `AudioALSAStreamManager::setVoiceVolume` |
| On the phone: float index 1 gives earpiece PGA -10 dB, index 2 gives -8 dB | measured |

So one index domain, 1..7, is used by the framework, the analog gain table and (minus one) the modem driver. Both
halves here get the level 1..7, as the stock volume keys do. Level 7 is stock's maximum (+7 dB narrowband on the
earpiece).

On the phone in a connected call: the audio library's log shows `setVolumeIndex` / `setMDVolumeIndex` with index
1..7 following the keys; the earpiece PGA follows the same level through the stock analog entry (control index,
narrowband 18, 16, 13, 10, 7, 4, 1 for levels 1..7; wideband 18, 17, 14, 11, 8, 5, 2); the loudspeaker follows its
own table (`NB,SPK` 24, 21, 18, 15, 12, 8, 5). A level change with speech on is synchronous but bounded:
`updateSpeechParam` writes the parameters to shared memory and queues one message, and the caller waits at most the
per-message time from `getBlockThreadTimeMsByID` (0, 50, 100, 300 or 500 ms; "wait ack timeout" is logged when the
modem does not answer). So `volume N` in a call can take up to half a second, inside the audio service's 2 s client
bound.

## Tests

`tests/test_audio_call.py` (the fake audio library logs the float, the analog level and the modem level as three
separate lines: every value 0..100 in a call with the analog level equal to the modem level, each modem level sent
once and in order, route changes, a low stored setting, restart with and without a stored value, a level set
outside a call, failure of either half with the undo sequence) and `tools/ui-volume-test.sh` (the real `apps.c`
under qemu: every press against the service's rule, the unset default, the open page across calls). 20 + 7
single-rule mutations fail them. On the phone: journey `call_volume` (an answered call; Volume Up and Down show the
Call panel and move the call volume).

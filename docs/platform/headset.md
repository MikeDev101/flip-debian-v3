# Wired headset: plug, unplug and button

Stock (vendor rc, audio HAL `audio.primary.mt6739.so`, kernel `mediatek,pmic-accdet`):
- Driver "Accdet_Driver": state in `/sys/bus/platform/drivers/Accdet_Driver/state` (the audio HAL reads it;
  `AudioMTKHeadSetMessager::SetHeadSetState`), `/dev/accdet`, and an input device "accdet" that reports
  `SW_HEADPHONE_INSERT` / `SW_MICROPHONE_INSERT` switch events and the hook key (`KEY_MEDIA`/`KEY_PLAYPAUSE`,
  volume keys on 3-button headsets).
- This kernel's MT6357 driver (`drivers/misc/mediatek/accdet/mt6357/
  accdet.c`) has no `accdet_call_state` attribute (only `start_debug`, `set_reg`, `dump_reg`, `set_headset_mode`,
  `state`), and no stock app writes one. The button is `KEY_PLAYPAUSE` (MD_KEY) in every call state; volume keys
  of 3-button headsets are `KEY_VOLUMEUP/DOWN`; `KEY_VOICECOMMAND` is unused. A 4-pole plug is reported as
  `SW_MICROPHONE_INSERT` alone; an unplug clears both switches in one report.

## What this port does (tests: tools/acceptance/headset-routing/test_headset_routing.py)
- `flip-audiod` opens the ACCDET input device itself (the event device with SW_HEADPHONE_INSERT/MICROPHONE_INSERT),
  reads the switches at start (EVIOCGSW) and applies each complete report (SYN_REPORT; SYN_DROPPED re-reads).
  Stock mapping (WiredAccessoryManager) in `build/tools/flip-jack.h`, shared with the interface.
- Media and Music play on the headset; ring, alarm, alert, notification and ringtone preview on loudspeaker AND
  headset (notification 6 dB down); recordings use the headset microphone on a 4-pole plug. Unplugging pauses media
  and Music at once (the stock 1 s noisy delay is replaced by an immediate pause) and the viewer/Music show it.
- Calls: start on the headset; plugged in, a call moves to the headset even from the loudspeaker; unplugged, back
  to the loudspeaker if it was there, else the earpiece (Telecom mWasOnSpeaker, reset at call end). The HAL takes
  the headset microphone itself for output 4. SAR: the earpiece flag is off on the headset.
- Interface: stock status-bar icon (stat_sys_headset_mic / stat_sys_headset), call softkey "Headset" on the
  loudspeaker, closing the lid keeps a headset call, the button: ringing short answers / long declines, in a call
  short ends / long mutes, otherwise short plays/pauses the viewer on top or Music (400 ms long press).

Verified on the phone (journey `headset_jack`, which writes the driver's own switch reports into its input device):
the audio service takes the headset (4) or headphones (8); during media the codec's headphone amplifiers are on and
the loudspeaker's off, and the other way round unplugged; an unplug during playback pauses at once; the status bar
shows and drops the headset icon. Not proven: a real plug, the button, the headset microphone and calls on a headset.

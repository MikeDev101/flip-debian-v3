# Sounds: ringtones, message tones, my sounds, system sounds

Settings, Sound & vibration. State (2026-12-30): installed on the phone; adding and removing a sound works there; the owner has heard the startup sound and the interface's sounds.

## What there is to choose
- **Ringtone:** Off, the three shipped ones, the person's own. **Message tone:** Off, the stock tones where the phone has them (TCL), this
  system's own (Chime, the default there, Bell, Glass, ...), the person's own. The same list serves a contact's ringtone and an alarm's sound.
  The timer's sound is a choice in Clock's settings.
- **Add sound**, the last row of each list: a file from the phone. The list then closes with the new sound chosen. **My sounds** lists the
  added ones: Play, Remove, Add sound. Up to 23.
- A sound that is chosen somewhere and then removed: the ringtone goes back to Rotary, a contact to the phone's ringtone, the message tone to
  the default, an alarm to the audio service's built-in tone. Nothing goes silent.

## How
- `tools/ux/tones/flip-tone` turns any file `flip-ffmpeg` reads into two WAV files once, when it is added: at most 40 s for a call, 6 s for a message,
  each fading out. FFmpeg runs as the parser's user, as for all media. Playing starts no decoder: the ring, the alarm and the message tone go to
  `flip-audiod` as before.
- Sounds are numbers (`build/gui/tones.c`): 1 to 3 shipped, 10 to 32 added, in `/var/lib/flip/tones`. A removed number is given again last.
  `flip-call-event` reads the same numbers.
- Message tones and system sounds are made at build time by `tools/ux/tones/make-tones.py` from sine waves: no recording, no licence, the same
  bytes each time. Both manifests install them with `gen` lines.

## System sounds
| Switch | Sound | Default |
|---|---|---|
| Dial pad tones | DTMF, made in `flip-audiod` (as before) | on |
| Key sounds | a 10 ms click made in `flip-audiod` (`key tick`); a key that makes a touch tone makes no click | off |
| Call ended | stock's prompt tone on the call's own output; two falling notes when the phone has no service, or its radio was lost (`call-idle ended`, `call-idle dropped`) | on |
| Lock and unlock | closing and opening the lid | on |
| Start up | once for each start of the phone, not of the interface | on |
| Power off | before the phone powers off or restarts; it waits for the sound, 3 s at most | on |

All but the call's tone need the ringer on Normal, and none interrupts a call, music or an alarm. The second call's tone during a call
(call waiting) and the ringing tone of a call being placed were there already, also made in software. The low-battery tone is stock's where the phone
has it, else this system's.

## Not proven

By ear, on the phone: whether the call's output still plays after the network has ended the call, and an own ringtone. Adding 3 s of music took 0.5 s; a long file has not been timed.

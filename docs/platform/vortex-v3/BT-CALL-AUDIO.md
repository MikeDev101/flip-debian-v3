# Vortex V3: calls on a Bluetooth headset or in a car

State 2026-12-30: **installed on the phone, not yet tried with a headset or a call there.** Whether the modem and the Bluetooth
chip exchange the voice as stock's files say is only seen in a real call (Risks, Acceptance).

## How stock carries it (offline, the Vortex's own audio.primary.mt6739.so)

Same SoC and the same reading as the TCL phones ([../bluetooth-audio.md](../bluetooth-audio.md) 1.1-1.3): the
connectivity chip's SCO voice goes to the modem over the chip's PCM link, not to the AP. The audio HAL opens no PCM for
a Bluetooth call; it only tells the modem's speech DSP that the call is on Bluetooth. Traced in the Vortex HAL
(addresses are this file's):

- `SpeechDriverNormal::SetSpeechMode(input, output)` @0xba320 keeps the two devices (+360/+364), rebuilds the speech
  info block (`configSpeechInfo` @0xb3d30) and sends it to the modem as message **0x2F2B** with the same 128-byte
  payload (type 25) that speech on (0x2F20) carries. flip-audiod-alsa.h already sends that block at speech on.
- In the info block (`sph_info_t`): byte 0 the application (0 a call); **byte 1 the Bluetooth interface**: 0 not
  Bluetooth; for an output of `AUDIO_DEVICE_OUT_BLUETOOTH_SCO` 0x10, `_HEADSET` 0x20, `_CARKIT` 0x40 or the input
  0x80000008, 1 when `WCNChipController` says the merged AP interface is supported, else 2 (the case on this chip,
  per the TCL trace); byte 2 the sample rate (0 narrowband 8 kHz, 1 wideband 16 kHz; `switchBTMode` sets it from the
  headset's codec, CVSD or mSBC); half-word 10 the acoustic device (0 for Bluetooth: the jump table covers only wired
  devices 1-8); byte 13/14 the headset's noise-reduction flag and its echo delay when NREC is on.
- `switchBTMode(rate)` @0xbe864 during a call: sets the rate, marks a switch (byte 5 = 2) and sends 0x2F2B again.
- `setBtSpkDevice` / BT volume: messages 0x2F23 and 0x2F2C (not needed for a first narrowband call; to trace when
  volume is done).

- Also there: byte 5 is 1 for a normal start and 2 for a switch of the band; 0x2F02 mutes the uplink; the HAL waits
  200 ms between muting and the change of the route so that no click is heard.

## What is built

- **Chip side: nothing to add** (checked offline, 2026-12-25). Stock's library sets the CONSYS core up with its "consys"
  script for chip 0x6739, without a Write Voice Setting (0x0C26) or PCM setting (0xFC72); `modules/vortex-btstp` sends the
  same script, so the voice goes wherever the chip's ROM sends it, as on stock.
- **`flip-hfp`** (`tools/platform/bt-audio/flip_hfp.c`, `vortex-bt-handsfree.service`, the interface's user): the phone's end
  of the Hands-Free Profile. BlueZ hands it the headset's channel, `hfp_ag.c` speaks on it, and it holds the voice link while
  a call's sound belongs there. CVSD and mSBC; a headset that refuses mSBC gets CVSD. One headset at a time. BlueALSA keeps
  the music. Samples that arrive on the link after all are dropped and counted in the journal: that would be risk R1.
- **`flip-audiod`**: call routes 0x10, 0x20 and 0x40 (headset, car kit): info byte 1 = 2, the band's rate, the phone's own
  outputs and microphone closed. A running call moves with 0x2F2B. `media-headset` says that music is on a headset.
- **Switching by itself** (the interface decides, `build/gui/apps.c`): a call goes to a headset that is connected when it
  starts or connects during it; a choice of the person's stands until the headset leaves; a headset that goes away leaves
  the call on the phone. A call pauses music, and the music comes back on the headset. The closed lid keeps such a call.
- **Call screen**: the middle key is Audio while a headset is connected: Bluetooth, Earpiece, Speaker. The volume keys then
  set the headset's own level (0 to 15), and its keys show here.
- **Headset and car**: answer, hang up, redial, dial a number, tones, hold and swap (`+CHLD` 0, 1, 2), caller's name and
  number, signal, roaming, operator, the phone's battery. Music's title, play, pause, next and previous over AVRCP (`bt_player.c`).
- **Battery** of the headset: from BlueZ (`Battery1`) or the headset's own HFP report, in the list of devices.

## Limits

- The ringback, end and key tones that the phone makes itself are not heard in the headset during a call.
- A car learns of a changed signal or battery within 10 s. The operator's name is the SIM's carrier, also while roaming.
- No phone book for the car (PBAP) and no messages (MAP): the car shows the name of a caller, not the contacts.

## Risks

- R1 (from bluetooth-audio.md): the modem path is inferred, never seen on a phone. Acceptance E1 there (speech both
  ways, no SCO data on HCI, BTCVSD interrupts idle) decides it on the Vortex. If the voice does come to the AP, the AP
  must bridge it, which is far more work.
- The Vortex's Bluetooth runs on our kernel and firmware loader, not stock's: the PCM routing of step 1 is unproven.
- Wideband (mSBC) needs the controller to accept transparent SCO towards PCM; narrowband first.

## Acceptance (needs the owner, a headset and a call he places)

1. Pair a headset; `journalctl -u vortex-bt-handsfree` names it, and the list of devices shows its battery.
2. A call placed with it connected: both sides hear each other. Then the journal must show no dropped samples (R1).
3. Audio: Earpiece, Speaker, Bluetooth again, all in one call. Volume from both sides. Lid closed: the call stays.
4. An incoming call: it rings in the headset; answer and hang up with its key. Redial with its key.
5. The headset switched off during a call: the call goes on at the earpiece; switched on again: it comes back.
6. Music, then a call, then the music again; pause, next and previous with the headset's keys.
7. A car: name of the caller, dialing from the car, signal and battery, song title. Two calls: hold and swap.

Tests: `make -C tools/platform/bt-audio`, `tests/test_audiod_alsa.py`, `tests/test_bt_status.py`,
`tools/platform/bt-audio/ui/test_headset_ui.py`.

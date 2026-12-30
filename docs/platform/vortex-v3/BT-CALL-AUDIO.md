# Vortex V3: calls on a Bluetooth headset (plan)

Owner, 2026-12-25: the field test found no headset audio while dialing or in a call; the headset meant is Bluetooth.
Today the Vortex has no Bluetooth call route at all: `flip-audiod-alsa.h` refuses every call device but the earpiece
and the loudspeaker, and nothing speaks the Hands-Free Profile (HFP) to a headset. Media (A2DP through BlueALSA) works.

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

## What to build (in this order)

1. **Chip side: nothing to add (checked offline, 2026-12-25).** The Vortex's stock library sets the CONSYS core up
   with its "consys" script for chip 0x6739: BD address, 0xfc79 radio, 0xfc93 TX power offset, 0xfc7a sleep mode,
   HCI Reset; no Write Voice Setting (0x0C26) and no PCM setting (0xFC72), unlike the TCL phones' GORM init. Our
   `modules/vortex-btstp` sends the same script, so the SCO routing is whatever the ROM defaults to, as on stock.
   On the phone this is first seen in E1 below (Bluetooth was off at the time, and turning it on is the owner's).
2. **flip-audiod (ALSA backend):** a Bluetooth call route (0x10/0x20/0x40): speech on with info byte 1 = 2 and the
   band's rate, the card's outputs off and the microphone path closed (the modem takes both ends from the chip); moving
   a running call between the phone and the headset sends 0x2F2B. The shared `sco` command and its route policy
   already exist in flip-audiod.c (host-tested on the TCL HAL fake); this is the Vortex backend of it.
3. **flip-hfp:** the HFP audio-gateway daemon designed in bluetooth-audio.md 3.1 around the existing
   `tools/platform/bt-audio/hfp_ag.c` (71 host checks): BlueZ profile registration, call state from the plugin's call
   list, actions through flip-call, the SCO socket held open while a call needs audio, and `sco ...`/`sco off` to
   flip-audiod. BlueALSA keeps A2DP only (its own HFP gateway would carry SCO audio through the AP and knows no calls).
4. **Interface:** a Bluetooth entry in the call screen's audio route.

## Risks

- R1 (from bluetooth-audio.md): the modem path is inferred, never seen on a phone. Acceptance E1 there (speech both
  ways, no SCO data on HCI, BTCVSD interrupts idle) decides it on the Vortex. If the voice does come to the AP, the AP
  must bridge it, which is far more work.
- The Vortex's Bluetooth runs on our kernel and firmware loader, not stock's: the PCM routing of step 1 is unproven.
- Wideband (mSBC) needs the controller to accept transparent SCO towards PCM; narrowband first.

## Acceptance (needs the owner, a headset and a call he places)

As bluetooth-audio.md section 4, on the Vortex: E1 first by hand, then calls through flip-hfp (ring with caller ID,
answer and hang up from the headset, volume), route changes mid-call, then wideband.

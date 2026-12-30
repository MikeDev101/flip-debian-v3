# Call audio (speech path) for VoLTE calls: plan, 2026-12-22

## Why

With IMS registered, outgoing VoLTE calls connect (SIP 200 OK, dedicated voice bearer) and ModemManager shows their
state (`+ECPI`, plugin). At answer the modem asks the phone for the speech path (`+ESPEECH: 1,4,0`) and nothing acts on
it, so no voice flows; the network ends each call about 20 s after it connects (BYE, cause 16). On stock the audio HAL
answers that request. The same path serves CS calls.

## What stock does (mapped)

- Audio HAL `audio.primary.mt6739.so` (vendor_a, read on the phone, not in Git): `SpeechDriverNormal` and
  `SpeechMessengerNormal` (stock paths `vendor/mediatek/proprietary/hardware/audio/common/speech_driver/`). It talks to
  the modem's speech task through `/dev/ccci_aud` (CCCI channels `CCCI_PCM_TX`/`CCCI_PCM_RX`, 5/4, with the CCCI header
  from user space) and keeps speech parameters in the modem's shared memory through `/dev/ccci_raw_audio`.
- Messages: 16-byte CCCI message, optional payload (sync word `0x1234`, at most 3456 - 16 - 10 bytes). The
  application-to-modem IDs are the `0x2Fxx` family (seen as immediates in the HAL: 0x2F20, 0x2F21, ... 0x2FB8); the
  modem's acknowledgements are `0xAFxx` (0x8000 | ID). Which ID is speech on/off, router, mode, volume and mute still has
  to be read from the code around `sendSpeechMessage` (disassembly, `arm-linux-gnueabihf-objdump -d`).
- Vendor kernel 4.14 (`~/Documents/VORTEXV3_LINUX/sources/mtk-vendor-4.14`):
  - `drivers/misc/mediatek/eccci/port/port_cfg.c`: `ccci_aud` (char port, user header) and `ccci_raw_audio` (shared
    memory port, `SMEM_USER_RAW_AUDIO`); `ccci_modem.c`: the audio region is 52 KiB at 108 KiB in the modem's shared
    memory (`SMEM_OFF_AUDIO`/`SMEM_LEN_AUDIO` in `vortex_ccci.h` already).
  - `sound/soc/mediatek/common_int/mtk-soc-pcm-voice-md1.c`: the AFE side of a call: modem PCM interface config
    (`SetModemPcmConfig(MODEM_1, Voice1Pcm)`, `SetModemPcmEnable`) and the interconnects between the modem PCM and the
    ADDA (downlink to the DAC, microphone to the modem).

## Found on the phone, 2026-12-22 (test script, not yet a service)

- Wire format (from `SpeechMessengerNormal::speechMessageToCcciMessage`): a mailbox is the 16-byte CCCI header alone:
  `data[0] = 0xFFFFFFFF`, `data[1] = msg_id << 16 | param16`, channel 5, reserved = param32. A payload is the header
  with `data[0] = 0`, reserved = `u16 (size + 6), u16 msg_id`, then `u16 0xA2A2, u16 type, u16 size` and the data.
  The driver sets the channel and, for a payload, `data[1]` (the length), as stock's does.
- Speech on: payload `0x2F20`, type 25, a 128-byte `sph_info` (byte 0 the application, 0 for a call; byte 2 the sample
  rate, 1 = 16 kHz; the rest left zero in the test). Speech off: mailbox `0x2F21`. The modem acknowledges with the
  mailbox `0xAFxx` (`0xAF20`, `0xAF21`) and, after speech on, sends `0xAF75` and a payload `0xAF90` with the network
  codec (`codec=EVS;sr=16k;br=13.20;` on this network).
- **With speech on sent when the call connected, a VoLTE call to the approved number stayed up until the phone hung up
  (46 s and more), where every call without it was ended by the network about 20 s after connecting.** Nothing was
  heard yet: the AFE route (step 3) is missing. No speech parameters were written to the shared memory.

## Call audio, 2026-12-22 (kernel #179 and flip-audiod, on the phone)

- AFE (`kernel-patches/vortex-v3/audio/0001-mt6739-audio-modem-voice-path.patch`): "Modem Voice Switch" sets PCM2
  (`PCM2_INTF_CON` 0x053c = 0x4f: on, async FIFO, 16 kHz, mode B, 16-bit, as the vendor's `Voice1Pcm`) and connects modem
  in (I14) to the DAC (O03/O04, `AFE_CONN3`/`AFE_CONN4` bit 14) and the ADC (I03/I04) to modem out (O17/O18,
  `AFE_CONN17` bit 3, `AFE_CONN18` bit 4), from `mt6739/mtk-soc-afe-connection.c` and `mt6739-sound.c`. "VUL Capture
  Source" = "Modem Downlink" records I14 instead of the microphone. The ADDA runs at the rate of the streams that are
  open, so a call keeps a playback and a capture stream at 16 kHz (`pcm.flip_call` in `/etc/asound.conf`).
- Measured on the phone, calls to the approved number: the modem downlink recorded at RMS about 2000 for 12 s during
  the call, exactly 0 with no call; with the loudspeaker on, the microphone heard it (AC RMS 55 to 88), and 5 once the
  loudspeaker was switched off in the same call (a call driven by hand). Through the daemon the call's playback stream
  never started and nothing was heard until 2026-12-23 (STATUS: silence written before the start); then heard by the owner.
- flip-audiod's ALSA backend (`build/tools/flip-audiod-alsa.h`) does the stock entry points for real: the route opens
  speech (speech on, acked within 1 s, or the route fails), the call stream moves to `flip_call` and runs free (silence
  between tones), a capture keeps the microphone path running, "Modem Voice Switch" on; mode normal undoes all of it
  with speech off. A route change hands the running stream to the new device (the card has one playback stream). The
  call level 1..7 is the analog gain of the output (Handset or Lineout Volume, 3 dB a level; index 18 is the loudest); the modem's digital gain
  stays at its default. `/dev/vortex-ccci-aud` is group audio (`60-vortex-speech.rules`).
- On the phone: `flip-audio-native call receiver` right after dialing (stock opens speech at dialing too) was acked;
  the call stayed up past 32 s; `call speaker` and back to `call receiver` mid-call worked; `call-idle` after hang-up
  closed speech and switched the AFE path off.
- Not yet: a person listening; the microphone reaching the far end (needs a call between two phones); incoming
  calls (the Phone app places outgoing calls since the plugin publishes the call list, STATUS December 22);
  speech parameters (the HAL's `etc/audio_param` tuning) are not loaded; mute is the codec's microphone switch.

## Steps

1. Kernel, `modules/vortex-ccci`: a char port for `CCCI_PCM` with the user header (as `fs`/`rpc`), and a device that
   maps the audio region of the shared memory; check that the runtime data the AP sends advertises it
   (`RTF_AUDIO_RAW_SHARE_MEMORY`). Built-in on #177: a new kernel (flashes are authorized for the modem work).
2. Protocol (speech on/off done, above): read the HAL's remaining message IDs, payloads (speech on with its `sph_info`, router, mode, volume, mute, off) and
   which parameters the modem needs before speech on (the HAL loads them from `etc/audio_param` into the shared memory).
3. AFE, mainline MT6739 sound driver (our port): the modem PCM interface and its interconnects, as in the vendor's
   `mtk-soc-pcm-voice-md1.c`, switched on and off with the call; earpiece/speaker/headset routing from the existing
   codec controls. Coordinate with the audio work before touching the sound driver.
4. A small C daemon (event-driven): ModemManager's plugin passes `+ESPEECH` on; the daemon sends speech on/off and the
   parameters, and sets the route. Volume keys and mute later.
5. On the phone: a call to the approved test number only; the owner listens (output only, no microphone needed).

## Acceptance

Audible far-end audio on the earpiece and the speaker during a VoLTE call to the approved number; the call is not
ended by the network after 20 s; speech off and the route restored after hang-up; the same with a CS call where the
network offers one. Microphone uplink verified later with a call between two phones (owner's OK).

# Stock audio HAL under Debian

The stock audio HAL (`/vendor/lib/hw/audio.primary.mt6739.so`) runs under Debian inside `flip-audiod`
(build/tools/flip-audiod.c), the one owner of the HAL. Calls, ringtones, notifications, media and recording all go
through it. No Android framework is involved.

## Runtime the HAL needs

`tools/extract-stock-audio.py` extracts the HAL, `audio_device.xml`, the tuning XML directories and the dependency
closure into the ignored build/android-rt, including the libraries the HAL opens with dlopen (parameter parser, custom
parameters, speech enhancement, codecs), which ELF NEEDED does not show. Without them
`AudioSpeechEnhanceInfo::IsAPDMNRTuningEnable` calls a null function pointer. Parameter XML parsing also needs the
dlopen-loaded libxml2 with its exact ART ICU libraries and data; Aurisys playback needs `aurisys_config.xml`, the
configured effect libraries and the stock /system/vendor compatibility link; parameter initialisation needs the
/data/vendor/audiohal directory. `Speech_MD_USAGE` is a mixer control the HAL asks for and the stock kernel does not
have either; the HAL reports it and continues with modem index 0.

The kernel's audio, codec, accessory and modem-interface options (`CONFIG_SND*`, `CONFIG_MTK_SND*`,
`CONFIG_MTK_AUDIO*`, `CONFIG_MTK_ACCDET*`, `CONFIG_MTK_ECCCI*`, `CONFIG_MTK_CCCI*`) are identical to the stock kernel's.

## The service

`flip-audiod` serves /run/flip-audio.sock. `flip-audio-native` starts it (through `android-as vendor.audio-hal`, the
stock HAL's identity: [privileges](../platform/privileges.md)) and checks that each command completed. The service:
- validates PCM16 WAV headers, plays and records on one worker, and returns an error for partial playback or a
  cancel;
- interrupts playback before opening a call route, and never lets media override an active call;
- exposes receiver and speaker speech, volume, mute and release;
- shares a POSIX lock with the diagnostic probe, so two HAL owners are refused before the library loads.

Resident memory measured on the phone: about 10 MiB, 10 threads.

The diagnostic probe `tools/telephony/audio-stock-probe.c` (built with `tools/build-stock-radio.sh`) opens playback,
capture or the speech route directly on an idle phone and places no call; see
[speaker-acoustic.md](../platform/speaker-acoustic.md). Measured with it: the primary output plays a tone on PCM7 with
the normal speaker routing, and the built-in microphone (48 kHz mono PCM16) records it (1 kHz amplitude 4509 against
32 and 34 at 950 and 1050 Hz). Opening the speech route logs the parsed 3280-byte speech tuning, SPEECH_ON (message
0x2f20), 32 kHz PCM2 in and out, and SPEECH_OFF (0x2f21) on close.

## Entering and leaving a call (traced from the stock library)

Calls are entered the way the stock framework does it, never by opening the speech controller directly. The relevant
functions of `audio.primary.mt6739.so` (disassembled, PLT and string references resolved):

| Stock function | What it does |
|---|---|
| `AudioALSAHardware::setVoiceVolume(float)` | float in r1 (softfp; the library is built for the Android target, so the ABI matches); rejects values outside 0..1; calls the stream manager |
| `AudioALSAStreamManager::setVoiceVolume(float)` | device = `output_devices` of the **first open output stream**, **0 if there is none**; mode = IN_CALL when the speech controller is open, else the current mode; then `AudioMTKGainController::setVoiceVolume(volume, mode, device)` |
| `AudioMTKGainController::setVoiceVolume(index, devices, mode)` | `getGainDevice(devices)`, then `ApplyAudioGain(index, mode, gainDevice)` and `ApplyMicGainByDevice(devices, mode)` |
| `AudioMTKGainController::getGainDevice(devices)` | bit 2 loudspeaker, bit 4/8 headset, bit 1 earpiece; anything else: "error, devices (%d) not support, return GAIN_DEVICE_SPEAKER" |
| `AudioALSAHardware::setMode(int)` | `updateAudioModePolicy(mode)`, then `AudioALSAStreamManager::setMode(mode)`; leaving call mode closes the speech controller ("force unmute mic after phone call closed") |
| `AudioALSAStreamManager::routingOutputDevicePhoneCall(device)` | returns at once ("directly return") unless the policy flag is set and device is not 0; speech not open: `open(mode, device, input)` ("phonecall open"); open on another device: `routing` ("phonecall routing"); then voice volume **with this device**; resumes streams. Always returns 0 |
| `AudioALSAStreamManager::isPhoneCallOpen()` | the controller's own state (a bool in the low byte) |

So a call with no output stream open would apply the call gain to the loudspeaker gain device and the microphone gain
"by device 0". `flip-audiod`'s `call_enter` / `call_leave` follow the stock order:
1. open one silent output stream on the call device (it exists for the whole call);
2. `setMode(2)`; 3. `routingOutputDevicePhoneCall(device)`; 4. require `isPhoneCallOpen()`;
5. set the call level and the microphone mute.

A route change opens a stream on the new device before closing the old one, then routes again. Ending (and shutdown):
`setMode(0)`, require speech closed, close the stream.

Failures: a call that cannot start ends idle with nothing open; a route change whose stream cannot be opened keeps the
call on its old route; a route change that loses the speech path ends idle and says so; a call that cannot be left
stays a call (nothing released, media still refused) and `idle` can be retried; a failed start whose cleanup also
failed is cleaned by the next `idle`. Quiet mode refuses the loudspeaker.

Tests: `tests/test_audio_call.py` runs the service against a fake HAL that follows the rules in the table (routing
does nothing without the mode policy and still returns 0; the gain device is the first open stream, the loudspeaker if
none; leaving call mode closes speech; the bool has garbage above its low byte) and takes faults while running. It
asserts the start order, volume changes on the device in use, route changes, idempotence, release, each failure above,
playback's stream gone before the call stream exists, quiet mode and shutdown in a call; single-line mutations of the
orchestration fail it. A test checks that every symbol the service looks up is exported by the phone's library.
`tests/test_audiod.py` covers the socket service.

## The call level

The stock framework answers each volume change with `setAnalogVolume` and `setVolumeIndex`; `flip-audiod` drives both
from one level 1..7 (stock default 4, `ro.config.vc_call_vol_default`):
- **Modem half:** `AudioALSAStreamManager::setVolumeIndex(0, device, level)`. `SpeechDriverNormal::setMDVolumeIndex`
  keeps level - 1 and, with speech on, sends the modem the speech parameters for that level. Sent before speech opens
  for a new call and on every change. Level 0 would mute the downlink and is never sent.
- **Analog half:** `AudioALSAStreamManager::setAnalogVolume(0, device, level, false)`, the entry the stock volume keys
  use, at call start, on every route change and on every level change. The earpiece table is band-specific
  (narrowband -10 to +7 dB over levels 1..7).
- The float `setVoiceVolume` is still given first, because the library re-applies its remembered float at every
  routing. It reaches only six steps: `(int)(volume * 5) + 1` (instructions at 0x1a6b8c..0x1a6c00).

Measured on the phone through the service, receiver route, no call: the seven levels (settings 0, 17, 33, 50, 67, 83,
100) give `Handset_PGA_GAIN` indices 18, 16, 13, 10, 7, 4, 1, and the HAL log shows modem levels 1 to 7; the receiver
amplifier stays on and both speaker amplifiers off; a level command takes about 200 ms including the client's startup.
The HAL debug log of a call entry shows phonecall mode 2 and voice gain device 0x1, with no loudspeaker fallback.
Full facts and sources for the volume keys: [docs/ui/volume.md](../ui/volume.md).

## Call audio parameters stock sends

Read from the stock framework and telephony code (smali of `services`, `framework`, `mediatek-telephony-common`,
`TctGcsTeleService`): the only `AudioManager.setParameters` calls from telephony are `ims_rtt_capability` /
`rtt_call_type` (real-time text), `HACSetting=ON|OFF` (hearing-aid mode, from Settings and at phone start; default
off) and `Enable_Dual_Mic_Setting`. Everything else stock does for call audio is the mode, the routing and the volume.

The earpiece driver the library picks (`OpenReceiverPath`): `receiver_output` (`Voice_Amp_Switch`) unless the
two-in-one-speaker feature is on, plus `hac_output` (`Hac_Switch`) only when HAC is on. The library also has
`AudioALSACodecDeviceOutReceiverSpeakerSwitch` (`Receiver_Speaker_Switch`) for handsets whose earpiece is switched with
the loudspeaker; on this handset opening the receiver route switches `Voice_Amp_Switch` and leaves
`Receiver_Speaker_Switch` and both speaker switches off.

Every message the library sends to the modem's speech task goes through a queue that waits for the modem's
acknowledgement and logs "wait ack timeout! ..." when none comes (`SpeechMessageQueue::waitUntilModemAckBack`): that
line after SPEECH_ON in a call's HAL log means the modem never started speech.

## What is proven

- Live VoLTE calls, incoming and outgoing, on the earpiece and the loudspeaker: speech heard in both directions by a
  person; the far end decodes digits pressed on the earpiece and the loudspeaker (journey `call_audio`); a speakerphone
  call at maximum volume recorded by the phone's microphone recovers all four far-end tones in order.
- During a call the kernel shows the `Voice_MD1` capture node and both speech streams opened and prepared at 32 kHz
  after each route change, closed after hang-up; the driver connects the modem paths during playback preparation (its
  PCM trigger does no routing).
- After hang-up: speech off, call status 0, no audio wake lock, LTE and IMS still registered.
- Not proven by machine: the far end's audio heard on the phone (only by a person), behaviour with a wired or
  Bluetooth headset in a call beyond what [headset.md](../platform/headset.md) and
  [bluetooth-audio.md](../platform/bluetooth-audio.md) record.

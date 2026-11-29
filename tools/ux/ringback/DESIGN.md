# Outgoing ringback: stock evidence and decision

Stock read offline (debugfs from `stock/system/system.img`, apktool/baksmali privately into
a private scratch folder, vendor libraries in `build/android-rt/vendor/lib`). Only names, constants, addresses
and `.line` numbers are cited; no proprietary code is committed.

## 1. Who decides that the phone plays its own ringback

| Layer | Evidence | Rule |
|---|---|---|
| Vendor RIL, CS **and** IMS calls | `libmtk-ril.so` `RmcCallControlUrcHandler::handleECPI` @0x273554..0x273686 (already summarised in `docs/telephony/K-call-control-abi.md`, "Ringback tone") | `+ECPI` msg 2 (alerting) with in-band flag 0 → `sendRingbackToneNotification(1)` (0x27366e). Msg 2/4/5 with in-band flag 1 → `(0)` only if the RIL's own "playing" flag (this+0x2024) is set (0x27359e..0x2735ae). Msg 6 (connected) → `(0)` if playing (0x273654). Msg 133 (ended) → `(0)` if playing, state cleared (0x273630..0x273650). There is **one** ECPI handler in the library (no IMS-specific one; `RtcCallController` only reads the number from ECPI), so the indication covers VoLTE calls too. |
| Indication id | `sendRingbackToneNotification` @0x2736b0: `RfxMclMessage::obtainUrc(0xcb44 = 52036, …)`; `build/logs/rfx-ids.json`: `RFX_MSG_UNSOL_RINGBACK_TONE 52036` → external URC 1029 | `int[1]`, 1 start / 0 stop, **no call id**. |
| Stock IMS framework (for comparison) | `ImsService` `ImsCallSessionProxy.updateIsIbt` (`.line` 4288-4299): ECPI field 2 (`isIbt`) 0 → `mAudioDirection = 0` (INACTIVE), else 1; `ImsPhoneCall.isLocalTone` (`.line` 330-338): local tone iff `mAudioDirection == 0`; `ImsPhoneCall.update` (`.line` 347-352): ALERTING + local tone → `startRingbackTone`, otherwise `stopRingbackTone` | The same ECPI in-band bit decides; same rule as the RIL's 1029. |
| Attribution | `TctGcsTeleService` `TelephonyConnection$1.handleMessage` (`.line` 262-270): a ringback message is ignored when "original connection is not foreground connection" | The id-less indication belongs to the **foreground** (dialing/alerting) call only. |
| Telecom | `TctGcsTelecom.apk` `CallAudioManager.onCallEnteringState` (`.line` 752-753) → `playRingbackForCall` (`.line` 985-986: only if the call is `mForegroundCall` and `isRingbackRequested()`); `onRingbackRequested` (`.line` 410-413): start if foreground, stop on false; `onCallLeavingState` (`.line` 714): leaving DIALING → `stopRingbackForCall` | Plays only while the call is in Telecom DIALING (RIL dialing **or** alerting) and requested; stops on answer, hang-up, failure, or request false. |
| Player | `RingbackPlayer.startRingbackForCall` (`.line` 55: `checkState(state == DIALING)`; 57-58: duplicate request for the same call ignored; 65: "two foreground-dialing calls" is a wtf; 72-73: `InCallTonePlayer` tone 11); `stopRingbackForCall` (`.line` 83-94) only for the call it plays for | One ringback at a time, keyed to its call. |
| Tone | `InCallTonePlayer.run` switch (`.line` 255, packed-switch from 1, entry 11 → `:pswitch_3`): ToneGenerator tone **0x17 = TONE_SUP_RINGTONE**, duration `0x7fffffeb` (until stopped), volume **0x50 = 80**, stream **0 = STREAM_VOICE_CALL** (6 = Bluetooth SCO when BT audio is on, `.line` 352) | Plays on the **in-call stream**, i.e. the current call route (earpiece, loudspeaker, headset); never on the ringer stream. `startTone` (`.line` 471-483) checks **no ringer mode, no quiet setting**: Silent/Vibrate do not affect ringback. |

## 2. What the tone is (stock `libaudioclient.so`, `/system/lib`)

`ToneGenerator::ToneGenerator` (C2 @0x614d4), region selection 0x615c0..0x616a6, strings resolved from the literal
pool: `property_get("gsm.operator.iso-country")`; if empty, `"gsm.sim.operator.iso-country"`; if the value is one
character and contains ',' (dual SIM, unregistered) the SIM property again. Then `strstr` in this order: `us` or
`ca` → 0 ANSI, `jp` → 1, `gb` → 2, `au` → 3, `sg` → 4, `hk` → 5, `ie` → 6, `in` → 7, otherwise 8 (CEPT).
`sToneMappingTable` (@0x2ce94, 8 rows × 8 supervisory tones) column 7 (TONE_SUP_RINGTONE) and the
`sToneDescriptors` entries it names (@0x26444, 216 bytes each):

| Region (country) | Descriptor | Frequencies (Hz) | Cadence (ms) |
|---|---|---|---|
| ANSI (us, ca) | 103 | 440 + 480 | 2000 on, 4000 off |
| Japan (jp) | 23 (the CEPT one) | 425 | 1000 on, 4000 off |
| GB (gb) | 109 | 400 + 450 | 400 on, 200 off, 400 on, 2000 off |
| Australia (au) | 111 | 400 + 450 | 400 on, 200 off, 400 on, 2000 off |
| Singapore (sg) | 116 | 401 + 425 + 449 | 400 on, 200 off, 400 on, 2000 off |
| Hong Kong (hk) | 118 | 440 + 480 | 400 on, 200 off, 400 on, 3000 off |
| Ireland (ie) | 119 | 400 + 450 | 400 on, 200 off, 400 on, 2000 off |
| India (in) | 125 | 375 + 400 + 425 | 400 on, 200 off, 400 on, 2000 off |
| CEPT (everything else, unknown) | 23 | 425 | 1000 on, 4000 off |

All repeat forever (`repeatCnt` 0xffffffff). Not traced in this firmware: the JNI volume conversion of 80
(AOSP: `AudioSystem::linearToLog(80)` ≈ −10 dB) and the per-wave gain (AOSP `TONEGEN_GAIN` 0.9 / number of waves);
both are used as the AOSP values and labelled so.

## 3. Where the samples go on this HAL (`audio.primary.mt6739.so`)

`AudioALSAStreamManager::createPlaybackHandler` @0x1a4af4: while the phone call is open (virtual check
0x1a4d60..0x1a4d7c) every output stream except HDMI (device 0x400) gets `AudioALSAPlaybackHandlerVoice`
(0x1a4dc4..0x1a4dd4). `AudioALSAPlaybackHandlerVoice::open` @0x140aa4 takes `SpeechPcmMixerBGSPlayer` (background
sound mixed by the speech driver into the call downlink; `SpeechPcmMixerTelephonyTx` only if
`persist.vendor.audiohal.force_telephonytx` = 1, 0x140b7c..0x140b94). So the stock ToneGenerator track on
STREAM_VOICE_CALL reaches the earpiece/loudspeaker/headset through the call's own speech path. flip-audiod already
keeps one output stream open on the call device for the whole call (`call_stream`, opened before `set_mode(2)`,
never written); its first write after speech opens therefore creates the same Voice/BGS handler.

## 4. Carrier configuration (all carriers)

`tools/telephony/carrierconfig/stock`: 538 stock carrier files and the 514 platform defaults contain **no ringback
or early-media key** (tone-related keys present: DTMF delays, `allow_local_dtmf_tones_bool`,
`always_play_remote_hold_tone_bool`, `disconnect_cause_play_busytone_int_array`, `play_call_recording_tone_bool`,
MTK video-ringtone keys). Nothing in `build/logs/{ims,ims-res,carrier,rilop,stock-etc}` mentions ringback or
P-Early-Media. Stock behaviour is therefore identical for every operator: the **network** decides (ECPI in-band
bit), and the **serving country** picks the cadence. The design below needs no per-carrier data and no SIM-specific
branch.

## 5. Decision

One rule, the stock one: **local ringback plays iff the network's latest 1029 is 1, it was raised for the call
that is now dialing/alerting, and speech is open; it plays on the call route at the serving country's cadence;
ringer mode and ringtone settings never affect it.**

- **flip-rild** (indication owner): 1029 is attributed to the outgoing call in setup (state 2/3); the flag is
  cleared when no call is in setup (answer, end, busy, failure, a held call does not keep it); flag publication is
  ordered under its own lock; every change spawns `flip-call-event`. It publishes the serving MCC it already learns
  for NITZ (`serving-mcc` next to `ringback`, removed at backend start) so the cadence follows the network
  country like `gsm.operator.iso-country`.
- **flip-call-event** (latest-state owner, unchanged role): after speech is open, `ringback <mcc>` when wanted,
  `ringback-stop` when not wanted and the daemon reports one; MCC = serving, else the SIM operator's
  (`/etc/flip/carrier.json`), else 0 (CEPT), as stock falls back from the network to the SIM property.
- **flip-audiod** (the one HAL owner): a ringback worker of its own class writes the stock cadence into the call's
  existing `call_stream` (no new stream, no new device). It cannot run without speech; `call-idle`/`idle`/exit stop
  it before the stream closes; a route change (`call receiver|speaker|headset`) stops it, moves the
  call and resumes it at the same cadence position on the new route; media routes, `ring-stop`, `media-stop`,
  `alert-stop`, `stop` and other owners never touch it; a HAL failure ends it and `status` says so
  (`ringback=0|1`). Under the quiet-test marker it never plays on the loudspeaker.

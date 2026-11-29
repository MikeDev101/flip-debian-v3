# Bluetooth audio: calls (HFP) and media (A2DP)

Everything below comes from offline traces of the stock binaries plus host tests. **Nothing here has run on the phone
with a headset.** Related notes are in
[tools/platform/bt-audio/DESIGN.md](../../tools/platform/bt-audio/DESIGN.md) (chip init, HFP AG core) and
[tools/platform/bt-chip/README.md](../../tools/platform/bt-chip/README.md) (stock vendor-library init, shipped).

## 1. How stock carries a call to a Bluetooth headset

### 1.1 The chip: SCO goes to the audio side, not to the Bluetooth stack

| Fact | Evidence |
|---|---|
| The per-chip audio config of the connectivity chip is `{hw_if, sample_rate, sync_format, bit_len}`. For 0x6739 it is `{3, 0, 0, 0}`, which in MediaTek's public `AUDIO_IF` enum is `CVSD_REMOVAL` (SoC connsys, the CVSD codec is not in the BT core), 8 kHz, short frame. Only the discrete 6628/6630/6632 entries differ. | `vendor/lib/libbluetooth_mtk_pure.so`: `audio_conf_map` (.data 0x8224, 740 bytes, 37 entries of 20 bytes); `mtk_bt_op(0 = BT_MTK_OP_AUDIO_GET_CONFIG)` at 0x45cd looks the chip id up in it (property `persist.vendor.connsys.chipid`) and copies 16 bytes |
| The chip's voice routing is set once, during firmware config, by `GORM_Init`: `Write_Voice_Setting` 0x0C26 = 0x0060 (CVSD, 16-bit linear) and vendor 0xFC72 (PCM) = `23 10 00 00`, both from the NVRAM defaults. | DESIGN.md section 1; `flip-bt-chip` already runs this through stock `libbt-vendor.so` `FW_CFG` (shipped) |
| The AOSP vendor ops for SCO do nothing on this chip: `BT_VND_OP_SCO_CFG` (op 2) only logs and returns 0; `BT_VND_OP_SET_AUDIO_STATE` (op 8) falls into the unknown-op branch (returns -1). Nothing about SCO is sent per call. | `vendor/lib/libbt-vendor.so` `mtk_bt_op` 0x1668, `tbb` table at 0x1676: op 2 -> 0x16aa (log, 0), op 8 -> 0x1728 (unknown op, -1) |
| The kernel's `mtk-btcvsd-snd` is a window into the BT core's SCO SRAM (0x18080000, IRQ 232). It carries already-coded CVSD/mSBC packets: the AP side encodes and decodes in software (`libcvsd_mtk.so`, `libmsbc_mtk.so`). | `kernel-4.14/sound/soc/mediatek/common/mtk-btcvsd.c`, `arch/arm/boot/dts/mt6739.dts` `btcvsd_snd`; phone ALSA list: card 0 device 28 `BTCVSD` |

### 1.2 The audio HAL (audio.primary.mt6739.so)

**The modem call.** `AudioALSASpeechPhoneCallController::open` (0xf2930) checks the output device. If it is one of
`AUDIO_DEVICE_OUT_BLUETOOTH_SCO` 0x10, `_HEADSET` 0x20 or `_CARKIT` 0x40 (binary search at 0xf2e80), the speech rate
is 16000 when WBS is on and 8000 otherwise. It then asks `WCNChipController::IsBTMergeInterfaceSupported()` (vtable
+0x20, at 0xf1520). That returns `mPlatformSupportFM && hw_if == 2`, which is false here. Only on true would it open
`keypcmVoiceMD1BT` (`Voice_MD1_BT_Playback`, card 0 device 10) at 1 channel, period 4096 x 2. On false, the case for
this phone, the branch at 0xf302c **opens no PCM**. It sets `Speech_MD_USAGE` and starts speech like any other
device. The HAL has no bridge thread for an internal modem: `AudioExtMDCVSDThread` exists for an external modem
only, and `SpeechDriverNormal::processModemDataMessage` has no BT data message. The HAL only tells the modem that
the call is on Bluetooth:
- `SpeechDriverNormal::SetSpeechMode(input, output)` with the SCO devices;
- `switchBTMode(sample_rate)` (0xbebf4) / `setBTMode`, the NB/WB rate;
- `SetBtHeadsetNrecOn` (0xbef44), whether the headset does its own noise reduction and echo cancelling;
- `getBtDelayTime(name)`, the AEC delay looked up by the headset's name.

So on this chip **the modem exchanges the call's voice with the BT core itself**. The AP's BTCVSD path
(`AudioALSAPlaybackHandlerBTCVSD`, `AudioALSACaptureDataProviderBTCVSD`) is for sounds the AP plays to the headset
(ringback, tones, VoIP). This is the strongest offline reading; acceptance E1 (section 4) proves it on the phone.

**Microphone.** `getInputDeviceForPhoneCall` (0xf25a0) maps 0x10/0x20/0x40 to
`AUDIO_DEVICE_IN_BLUETOOTH_SCO_HEADSET` 0x80000008 (jump table, entries 15/31/63 -> 0xf26c4).

**Parameters** (`AudioALSAHardware::setParameters`, 0x119c80; keys created in `createMTKAudioHardware`):

| Key | Effect (address) |
|---|---|
| `BT_SCO=on` / `off` | mixer `BTCVSD Bypass Switch` = 0 / 1 (0x11b7b8). The AP's BTCVSD interrupt handler touches the SRAM only when bypass is 0 and a BTCVSD stream runs. A flag in the hardware object (+1030) is set to match. |
| `bt_wbs=on` / `off` | HAL mixctrl `vendor.streamout.btscowb` 1/0; `WCNChipController::SetBTCurrentSamplingRateNumber(16000/8000)`; `AudioBTCVSDControl::BT_SCO_SetMode(1/0)`; the stream manager's BT mode, which reaches `SpeechPhoneCallController::setBTMode` (0x11b900-0x11ba28) |
| `bt_headset_nrec=on` / `off` | `AudioALSAStreamManager::SetBtHeadsetNrec(true/false)` -> `SpeechEnhancementController::SetBtHeadsetNrecOnToAllModem` (persisted as `persist.vendor.audiohal.bt_headset_nrec_on`) |
| `bt_headset_name=<name>` | `SetBtHeadsetName`, and copied to the speech driver (the per-headset AEC delay) |
| `bt_headset_vgs=on` / `off` | `AudioMTKGainController::setBtVolumeCapability`, stored inverted. With the headset doing its own volume (+VGS), the modem DL gain is 0 dB; without it, the 16-step SCO table applies (`setVoiceVolume(int,int,mode)` 0xd2514, "audio_is_bluetooth_sco_device = %d, mSupportBtVol is %d"). Which stock component sends this key is not traced (Bluetooth.apk is not in the decompiled set). |

`setParameters` returns 0 when every key was taken, and -22 when keys are left over (0x11d4cc).

**Volume.** `AudioALSAStreamManager::setVolumeIndex` takes stream 0 (`VOICE_CALL`) or 6 (`BLUETOOTH_SCO`) only.
The gain controller clamps a SCO device's index to 0..15, and 0 mutes. In stock framework smali,
`MAX_STREAM_VOLUME[BLUETOOTH_SCO]` is 15, `MIN` is 1 and `DEFAULT_STREAM_VOLUME` is 7 (`AudioService`,
`AudioSystem`). Voice call is 1..7, default 4.

### 1.3 The framework order (AOSP R as shipped)
1. HFP connected (RFCOMM SLC). Codec negotiated: `bt_wbs=on|off` (HeadsetStateMachine).
2. SCO audio connected: `bt_headset_name=..;bt_headset_nrec=..` (HeadsetStateMachine AudioOn). Then
   `AudioDeviceBroker.setBluetoothScoOn(true)` sends `BT_SCO=on` and forces `FOR_COMMUNICATION = BT_SCO`
   (smali `AudioDeviceBroker.setBluetoothScoOn`, line 3547).
3. The policy reroutes the call. `BtHelper` picks the device from the headset's class: 0x404 and 0x408 ->
   `SCO_HEADSET` 0x20, 0x420 -> `SCO_CARKIT` 0x40, otherwise `SCO` 0x10 (smali `BtHelper`, lines 740-800). The HAL
   gets `routingOutputDevicePhoneCall(device)`.
4. SCO gone: `BT_SCO=off`. Telecom's `CallAudioRouteStateMachine` goes to the baseline without Bluetooth (wired
   headset, else earpiece). A wired plug takes the call from Bluetooth. A wired unplug goes to Bluetooth while its
   link is up. At call start the baseline prefers Bluetooth over the earpiece and the wired headset.

### 1.4 Media (A2DP)
Stock A2DP is the AOSP software path: SBC (or AAC) is encoded in the Bluetooth stack and fed by the
`bluetooth_audio_policy_configuration.xml` module (included from `audio_policy_configuration.xml`, line 266; that
file is not in our extraction). No A2DP offload library is in `vendor/lib/hw`.

## 2. What this OS has and lacks
- Has: the stock chip init with the SCO voice settings (`flip-bt-chip`), BlueZ 5.82 (`bluetoothd`, RFCOMM and SCO in
  our `bluetooth.ko`, `CONFIG_BT_BREDR=y`), an HCI bridge that passes every H4 type including SCO (`stpbt-vhci`), the
  HFP AG dialogue as pure logic (`tools/platform/bt-audio/hfp_ag.c`, 71 host checks), and now the audio service's
  side (section 3.2, host-tested).
- Lacks: any audio agent. BlueZ only delivers HFP as an external profile, and nothing registers one: no oFono,
  PipeWire, PulseAudio, hsphfpd or BlueALSA is installed (`tools/install/manifest.txt`: `bluez`, `alsa-utils` only).
  There is also no SBC encoder (`libsbc1` is not installed).

## 3. Design

### 3.1 Calls: `flip-hfp` (designed, not built; C, event-driven)
One small daemon around `hfp_ag.c`, polling and holding no timers while idle. Budget: under 1 MiB RSS, 0 wakeups
with nothing connected.
1. **Profile.** `ProfileManager1.RegisterProfile` for HFP AG (UUID 0x111F, channel and SDP features as stock),
   optionally HSP AG (0x1112). `NewConnection` hands over the RFCOMM fd, and `hfp_ag.c` runs the SLC. It runs as
   the `bluetooth` user, like bluetoothd.
2. **Calls.** State comes from the radio adapter's snapshot `/run/flip-modem.sock.calls` (inotify), the same one
   `flip-call-event` reads. It maps to `+CIEV` call/callsetup/callheld, RING with `+CLIP`, `+CCWA` and `+CLCC`.
   Actions run through `flip-call` (answer, hang up, dial, redial, DTMF), so a dial from the headset passes the
   same emergency and FDN guards as the keypad.
3. **SCO.** When a call needs audio (incoming in-band ring if negotiated, active, outgoing alerting), the AG
   connects a `BTPROTO_SCO` socket to the headset. `BT_VOICE` is 0x0060 (CVSD) by default, or transparent for mSBC
   after `+BCS:2`. It also listens for the headset's own SCO connect (the audio transfer button). The socket is held
   open for the link's life and nothing is read or written: the controller routes the voice by itself (1.1). Then
   it sends one line to the audio service:
   `sco headset|carkit|sco nb|wb nrec|no-nrec [NAME]` (class from BlueZ `Device1.Class` as `BtHelper`, NREC from
   `AT+NREC`, NAME from `Device1.Alias`). When the socket closes, it sends `sco off`.
4. **User routes.** The call screen's route choice drops or reconnects SCO through the AG, as Telecom does with
   `BluetoothHeadset.disconnectAudio/connectAudio`. The audio service follows the link (3.2). The GUI needs a
   "Bluetooth" route entry (not drawn yet).
5. **Volume.** `+VGS`/`+VGM` from the headset go to the audio service's `volume`. A volume key during a Bluetooth
   call sends `+VGS` (stock `AudioService` syncs the SCO stream with the headset).

### 3.2 Built (host-tested): the audio service's `sco` command (build/tools/flip-audiod.c)
- `sco KIND BAND NREC [NAME]` sends, in the stock order, `bt_wbs=on|off`, then
  `[bt_headset_name=NAME;]bt_headset_nrec=on|off`, then `BT_SCO=on`, through the stock
  `AudioALSAHardware::setParameters(String8)` (with libutils' `String8`). After that a running call moves to the
  SCO device (stock BT_AUDIO_CONNECTED, from any route).
- `sco off` sends `BT_SCO=off`. A call on the headset goes to the baseline without Bluetooth: wired, else earpiece.
- If any parameter is refused, the link is treated as unusable: `BT_SCO=off`, and the call comes off the headset.
  The reply is `ERROR bluetooth audio failed`. A malformed command or a name with `;`, `=`, a control character
  or more than 64 bytes is refused before anything reaches the HAL.
- The baseline (`call receiver`, wired unplug) prefers the headset while its link is up. A wired plug takes a
  Bluetooth call, and a wired unplug leaves a Bluetooth call where it is.
- The call level on a SCO device is stream 6 at 1..15, with default 7 when no volume is stored. The modem is told
  again when only the stream changes.
- The status line gains ` sco=N` (before ` jack=`).
- Tests: `tools/platform/bt-audio/test_sco_route.py`, 19 checks on the fake stock HAL. The fake refuses a SCO route
  without `BT_SCO=on`, flags a wrong stream or an index outside the table, and answers -22 to an unknown key.
  `run_mutations.py` holds 19 mutants; run it only in a copy of the tree.

### 3.3 Media: BlueALSA as A2DP source (designed, not built)
`bluez-alsa-utils` (C) runs as `bluealsa -p a2dp-source` (SBC; AAC off, as no stock AAC licence path is mapped). It
starts with `flip-bt up` only when an A2DP sink is paired. `flip-audiod` gains one output: while a sink is
connected, media and the media part of sonification go to the BlueALSA PCM instead of the HAL. Stock policy
(`Engine::getDevicesForStrategyInt`) puts media on A2DP, and ring/alarm/notification on the loudspeaker plus A2DP.
When the sink disconnects mid-song, playback pauses (the wired-unplug rule, AUDIO_BECOMING_NOISY). AVRCP
play/pause/next from the headset goes to Music through BlueZ `MediaPlayer1`/uinput keys. Budget: about 2-4 MiB
RSS while connected, nothing while no sink is connected.

## 4. Acceptance on the phone (needs a person with a Bluetooth headset; the Voice far end for calls)
- **E1, where call voice flows.** Pair a headset, then a far-end call. Run `sco headset nb nrec` by hand with an
  SCO socket open (until `flip-hfp` exists, `tools/platform/bt-audio` test helper or `btmgmt`/a 10-line SCO
  connector). Then check that
  (a) speech is heard both ways;
  (b) the HCI bridge carries no H4 type 3 (SCO data) packets (`stpbt-vhci -v` counts);
  (c) `BTCVSD Rx Irq Received Switch` stays 0 (the modem, not the AP, carries the voice);
  (d) the HAL log shows `BT_SCO=on`, `setBTMode`, `routingOutputDevicePhoneCall 0x20`, and no AUD_ASSERT.
  If (b) or (c) is false, the design changes: section 5, R1.
- **Calls with flip-hfp.** Incoming: the headset rings with the caller's number, and answer from the headset works
  with speech both ways. Reject from the headset. Hang up from either side. Dial and last-number redial from the
  headset go through the guard (an emergency number from the headset follows the phone's emergency path).
  Headset volume +/- reaches the far end's level. Waiting call: `+CCWA`, and the headset's 2-key swap works.
- **Route changes mid-call:** headset off mid-call puts the voice on the earpiece and the call continues. Headset
  back on, the audio transfer button returns it to the headset. A wired headset plugged during a BT call takes it,
  and unplugging returns it to BT. Speaker from the call screen drops SCO; Bluetooth brings it back.
- **WBS:** an mSBC headset negotiates codec 2. `bt_wbs=on` is in the HAL log and the speech is 16 kHz: the far end
  hears the wider band (Voice tooling spectrum above 4 kHz).
- **Media:** play from Music to an A2DP headset, then pause/next from the headset. Disconnect mid-song: Music pauses
  and nothing sounds on the loudspeaker. A ring while on A2DP sounds on the loudspeaker and the headset.
- **Budgets:** idle RAM still at most 160 MiB with flip-hfp running. Screen-off wakeups unchanged while a headset
  is paired but asleep. Standby measured with a headset connected for an hour.

## 5. Risks and open points
- **R1, the modem path is inferred.** No stock trace was run on a phone; Debian only. If E1 shows SCO data on HCI
  or BTCVSD interrupts during a call, an AP bridge is needed: modem voice through `Voice_MD1` capture/playback in
  place of the speech path, encoded with stock `libcvsd_mtk`/`libmsbc_mtk`. That is a large and lean-budget-heavy
  change.
- **R2, mSBC with BlueZ.** Kernel 4.14 sets up mSBC with the legacy `Setup_Synchronous_Connection` and a
  transparent air mode. Stock bluedroid may use the enhanced command with a PCM data path. If the controller needs
  the enhanced form for the modem path, WBS fails while CVSD works. Narrowband comes first; wideband is proven
  separately.
- **R3, `bt_headset_vgs`.** Who sends it on stock, and its default in the HAL, are not traced. A headset without
  volume control could be too loud or too quiet until it is.
- **R4, ring and in-band ringing.** Stock's in-band ring needs SCO before answer. Until it is proven, the AG uses
  RING only (out-of-band).
- **R5, coexistence.** SCO and Wi-Fi share the radio. The stock PTA settings come with the chip init, but
  throughput during a BT call with Wi-Fi up is not measured.
- **R6, ringback over BT.** A local ringback during a SCO call is written to the call stream on the SCO device. The
  HAL then plays it through BTCVSD on the AP while the modem holds the call (as stock does). E1 includes an
  outgoing call with ringback.

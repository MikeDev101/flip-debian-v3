# Bluetooth audio: design (2026-11-17; offline evidence, nothing run on the phone)

The daemon described here was built on 2026-12-30 for the Vortex V3 as `flip_hfp.c`; its state is in
[BT-CALL-AUDIO.md](../../../docs/platform/vortex-v3/BT-CALL-AUDIO.md).

Goal: headsets and car kits work as on stock: media (A2DP), calls in both directions (HFP), call control from the
headset buttons, and a pairing flow from Settings.

## 1. What stock does (evidence)

| Piece | Stock | Evidence |
|---|---|---|
| Chip init when BT is enabled | `libbluetooth_mtk_pure.so` `GORM_Init` sends a per-chip HCI init sequence: BD address, radio, TX power offset, sleep timeout, PTA (Wi-Fi/BT coexistence), link key type, **`Write_Voice_Setting` 0x0C26** and **vendor 0xFC72 (PCM)**, among about 20 commands | `vendor/lib/libbluetooth_mtk_pure.so`: strings `GORMcmd_HCC_Set_*` at .rodata 0xd89–0x1485; builders at 0x5280 (`movw #0xc26`, 2 bytes from config +18) and 0x52d8 (`movw #0xfc72`, 4 bytes from config +20); per-chip function lists in .data 0x8508–0x85e0 |
| Where those values come from | NVRAM record `/mnt/vendor/nvdata/APCFG/APRDEB/BT_Addr` (`bt_read_nvram`); defaults in `libcustom_nvram.so` | defaults at 0xf6c6 (6 copies): `… 60 00 23 10 00 00 07 80 00 06 05 07 03 40 1f 40 1f 00 04 80 00 …` → voice **0x0060**, PCM **23 10 00 00**, radio `07 80 00 06 05 07`, sleep `03 40 1f 40 1f 00 04` |
| A2DP | Software path in the Bluetooth stack (SBC); no A2DP offload module in vendor | `a2dp_audio_policy_configuration.xml` (PCM 16-bit 44.1 kHz stereo), no `audio.a2dp.*`/offload HAL in `vendor/lib/hw` |
| Call audio (SCO) | The **primary audio HAL** carries it over MediaTek's BTCVSD path: CVSD and mSBC coded on the CPU, exchanged with the BT core through the `mtk-btcvsd-snd` ALSA device, not over HCI | `audio.primary.mt6739.so`: `AudioBTCVSDControl`, `AudioALSAPlaybackHandlerBTCVSD`, `initCvsdLib`/`initMsbcLib`, keys `BT_SCO`, `bt_wbs`, `bt_headset_nrec`; kernel `CONFIG_SND_SOC_MTK_BTCVSD=y`; DT `mtk-btcvsd-snd@18000000` |
| Call routing | `AUDIO_DEVICE_OUT_BLUETOOTH_SCO*` (0x10/0x20/0x40) and `IN_BLUETOOTH_SCO_HEADSET` in the primary module | `audio_policy_configuration.xml` lines 135–193 |

## 2. What this OS does today
`flip-bt up`: `bt_drv.ko`, BlueZ modules, `stpbt-vhci` bridges `/dev/stpbt` ⇄ `/dev/vhci`, `bluetoothd`. Radio
and discovery verified on the handset. **None of the stock `GORM_Init` sequence is sent.** The chip runs on its
own defaults: SCO routing (voice/PCM), the NVRAM BD address, radio and TX-power tables, and Wi-Fi/BT coexistence
(PTA) are unset. This is a defect for every Bluetooth use, not only audio: "BT chip init missing".

## 3. Design
1. **Chip init the stock way.** Before `stpbt-vhci` starts bridging, run the stock init on `/dev/stpbt` with the
   stock library (architecture rule: stock vendor binaries for hardware). `libbluetooth_mtk_pure.so` exports
   `bt_init`, `BT_InitDevice`, `GORM_Init`; above it the stock image has the **standard AOSP vendor library**
   `vendor/lib/libbt-vendor.so` (not yet in `build/android-rt`): export `BLUETOOTH_VENDOR_LIB_INTERFACE`, 16 bytes
   = `bt_vendor_interface_t {size, init(callbacks, bdaddr), op(opcode, param), cleanup}`; `mtk_bt_op` dispatches
   ops 0–9 (`tbb` at 0x1672) into `libbluetooth_mtk.so` (`set_callbacks`, `store_bdaddr`, `init_uart`,
   `mtk_fw_cfg`, `close_uart`, `mtk_prepare_off`, `clean_callbacks`). So `stpbt-vhci` (or a bionic helper that
   passes it the fd) does what the stock HAL service does: `init`, `op(POWER_CTRL, on)`, `op(USERIAL_OPEN)` →
   the `/dev/stpbt` fd, `op(FW_CFG)` → wait for `fwcfg_cb` (this runs `GORM_Init` with the phone's NVRAM values),
   then bridge **that** fd to `/dev/vhci`; `op(SCO_CFG)` when SCO is set up; `op(EPILOG)`, `USERIAL_CLOSE`,
   `POWER_CTRL off` on `flip-bt down`. Needs `libbt-vendor.so` and `libbluetooth_mtk.so` (+ their NEEDED:
   liblog, libc++, libnvram family) in the extracted runtime. Fallback if the library cannot run alone: replay
   the same commands from the NVRAM record ourselves (opcodes and offsets above), still the phone's own data.
2. **Media (A2DP):** BlueALSA (`bluez-alsa-utils` 4.3.1, C, 499 KB installed) as A2DP source only
   (`bluealsa -p a2dp-source`), SBC (mandatory) and AAC off. `flip-audiod` gets one more output: when an A2DP
   sink is connected, media streams go to the BlueALSA PCM instead of the stock HAL. Ringtone, alarm and
   notification follow the stock policy for A2DP (to be traced from the stock audio policy engine; until then:
   ring on the loudspeaker **and** the headset, never only the headset).
3. **Calls (HFP AG):** our own small C daemon around `hfp_ag.c` (this directory), registered with BlueZ as the HFP
   AG profile (Profile1, RFCOMM fd handed over). It talks to the telephony stack for call state and actions, so
   every dial from the headset goes through the same dial path and guard as the keypad. Audio: the gateway sets
   up the SCO link through BlueZ, and `flip-audiod` routes the call to `AUDIO_DEVICE_OUT_BLUETOOTH_SCO_HEADSET`
   with `BT_SCO=on`, `bt_wbs=on|off` (from the negotiated codec) and `bt_headset_nrec` (from `AT+NREC`), as the
   stock framework does. BlueALSA's own HFP stays disabled.
4. **Pairing UI** (Settings > Bluetooth & USB, shared components): device list with state, Pair (PIN/numeric
   comparison confirmation), Connect/Disconnect, Forget, Rename; status-bar headset mark; volume keys act on the
   headset during a call. Modelled on stock Settings, to be mapped from the stock APK strings.

Budget: BlueALSA about 2–4 MB RSS while a device is connected, our AG daemon under 1 MB; both idle in `poll()`.

## 4. Done here (host only)
`hfp_ag.c`/`hfp_ag.h`: the HFP 1.7 AG dialogue as pure logic: SLC (BRSF, BAC, CIND, CMER, CHLD), indicators in
the stock order with the HFP ordering rules (call before callsetup on connect, BIA can never hide
call/callsetup/callheld), RING/CLIP with number type, CCWA once, CLCC, ATA/CHUP/HSP button, ATD with syntax
checks and the phone's own refusal passed back as ERROR / +CME ERROR, BLDN, VTS, VGS/VGM both ways, NREC, COPS,
codec negotiation (BCS/BCC, mSBC only when both sides support it), overlong and split lines.
`make test`: 71/71 checks with ASan/UBSan; 32/32 mutants caught.

## 5. Not covered / open
- A clean local runtime extraction now includes `libbt-vendor.so`. The stock-image extraction resolved its
  14-module closure, including `libbluetooth_mtk.so` and the linker. An existing extended runtime can keep its
  existing files and receive the Bluetooth libraries at integration. The bridge has not started them on the handset.
- No radio, BlueZ, BlueALSA or audio HAL ran; the AG daemon wrapper (D-Bus Profile1, SCO socket) is not written.
- **Open question that decides call audio:** with the stock init sent, does a BlueZ-made SCO link carry its voice
  through BTCVSD (stock audio HAL path) or over HCI (`stpbt-vhci` H4 type 3)? Experiment E1 below.
- Ring/notification policy with A2DP, AAC/aptX (off), LE Audio (not on this chip's stock), multipoint.

## 6. On-phone acceptance
- **E0 init:** after `flip-bt-init`: `hciconfig -a` shows the NVRAM BD address (not the chip default); Wi-Fi
  throughput with BT scanning does not collapse (coexistence); no init command answered with an error status.
- **E1 SCO path:** pair a headset, connect SCO (`bluetoothctl` + a test SCO connect), and check where data flows:
  H4 type 3 packets in `stpbt-vhci` vs the `mtk-btcvsd-snd` card interrupts (`BTCVSD Rx Irq Received Switch`).
- **Media:** play from Music to the headset; pause/next from the headset; disconnect mid-song: playback pauses,
  never jumps to the loudspeaker at volume.
- **Calls:** incoming: headset rings with the caller's number, answer from the headset, audio both ways (far end
  via the Voice tooling), volume from the headset; reject from the headset; dial and redial from the headset go
  through the guard; turn the headset off mid-call: audio returns to the earpiece, call continues.

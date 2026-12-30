# Vortex V3 — Phase D: Modem & Audio Bring-Up Plan (Source-Level Audit)

Grounded in `~/Documents/VORTEXV3_LINUX/out/power-management/vendor-live.dts` and `~/Documents/VORTEXV3_LINUX/sources/mtk-vendor-4.14`.

## 1. Modem (MT6739 MD1 / CCCI)

- **Captured DTS nodes**:
  - `mediatek,ccci_tag_mem` (line 295): reserved-memory region for CCCI boot tags and shared memory layout.
  - `mediatek,md2md_md1_ccif0` (line 1912): Cross-Core Communication Interface (CCIF) hardware mailbox between AP and MD1.
- **Dependencies**:
  - Modem firmware image (`md1img` partition) and NVRAM/calibration partitions must remain strictly read-only and unmodified.
  - MD1 power domain (`scpsys` / `mtk-pm-domains`), modem clocks, and reserved-memory regions must be mapped in `vortex-v3.dts` before any modem power-on attempt.
  - Upstream Linux lacks a mainline MT6739 CCCI driver; bring-up requires either a minimal native CCIF/CLDMA transport exposing AT/MBIM/QMI-equivalent control channels or a clean port of the vendor `ccci_md_all` core.
- **Userspace target**: ModemManager + oFono / eg25-equivalent AT bridge for registration, SMS, and voice call control.

## 2. Audio (MT6739 AFE + MT6357 Codec)

- **Captured DTS nodes**:
  - `mediatek,audio` (`syscon`, line 2874) and `mediatek,audio_sram` (line 2899): MT6739 Audio Front End (AFE) registers and internal SRAM.
  - `mediatek,mt_soc_pcm_voice_md1` (line 2922) and `mediatek,mt_soc_pcm_voice_md1_bt` (line 2962): modem voice-call PCM DAI links.
- **Upstream Linux components**:
  - `sound/soc/codecs/mt6357.c` (mainline MT6357 PMIC audio codec driver — reusable directly with minimal DT binding!).
  - `sound/soc/mediatek/common/` (AFE framework — reusable as base for an MT6739 AFE platform + machine driver).
- **Bring-up order**:
  1. Enable MT6357 codec + MT6739 AFE playback/capture (speaker, earpiece, microphone, headset jack via `ACCDET` IRQ 133–135).
  2. Add MD1 voice PCM DAI link once modem control channel is operational.


## 3. Verified eMMC Modem, NVRAM, and SPM Firmware Partitions (Hardware, Kernel #71)

All partitions below are protected read-only (`ro=1`) by `vortex-arm64-emmc`:

- `md1img_a` (`mmcblk0p19`, 64M) / `md1img_b` (`mmcblk0p33`, 64M): MD1 modem firmware
- `md1dsp_a` (`mmcblk0p20`, 16M) / `md1dsp_b` (`mmcblk0p34`, 16M): MD1 DSP firmware
- `spmfw_a` (`mmcblk0p21`, 1M) / `spmfw_b` (`mmcblk0p35`, 1M): System Power Manager firmware
- `nvram` (`mmcblk0p14`, 5M), `nvdata` (`mmcblk0p6`, 32M), `nvcfg` (`mmcblk0p5`, 8M), `protect1` (`mmcblk0p9`, 8M), `protect2` (`mmcblk0p10`, 10.9M), `proinfo` (`mmcblk0p13`, 3M), `seccfg` (`mmcblk0p11`, 8M): calibration, identity, and security partitions (never modify)
- Stock DTS reserved-memory: `mblock-11-ccci_tag_mem` (`0x9fff0000`, size `0x10000`), `mblock-9-SPM-reserved` (`0x77ed0000`, size `0x10000`), `md2md_md1_ccif0@10211000`.


## 4. Verified Vortex V3 Audio Hardware Topology & Kernel #84 Codec Probe

- **MT6739 AFE**: `audio@11220000` (`reg = 0x11220000 0x1000`, `interrupts = <GIC_SPI 153 IRQ_TYPE_LEVEL_LOW>`) + `audio_sram@11221000` (36 KB).
- **MTKAIF Pinmux**:
  - `aud_dat_mosi`: GPIO 63 (`0x3f`) & GPIO 64 (`0x40`), func 1
  - `aud_dat_miso`: GPIO 67 (`0x43`) & GPIO 68 (`0x44`), func 1
- **External Loudspeaker Amplifier (`extamp`)**: **GPIO 24** (`0x18`, output-high to enable, output-low to mute/disable).
- **Kernel #84**: Enabled `CONFIG_SOUND`, `CONFIG_SND`, `CONFIG_SND_PCM`, `CONFIG_SND_SOC`, `CONFIG_SND_SOC_MT6357`. Mainline `mt6357-sound` probed and registered cleanly in `/sys/kernel/debug/asoc/components` (`flash84-audio-mt6357.log`).

## 5. Native audio milestone — 2026-12-14, kernel #102

APB3_SEL bit 14 in AUDIO_TOP_CON0 fixes DL1 interconnect writes. Owner confirmed
48 kHz PCM on speaker and earpiece, plus recognizable microphone recording
and playback after adding the missing ADDA uplink and I03/I04 → O09/O10 path.
Short duplex stop-order and interruption restoration checks passed. See
[AUDIO-DIGITAL-PATH.md](AUDIO-DIGITAL-PATH.md) for vendor evidence, image hashes,
logs and remaining rate/headset/call/stability validation. Modem bring-up is
still pending and must preserve firmware, calibration and NVRAM partitions.

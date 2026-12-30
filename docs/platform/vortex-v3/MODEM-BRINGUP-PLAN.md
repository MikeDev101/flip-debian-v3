# Vortex V3 — Phase D: Cellular Modem Bring-Up Plan

**Created:** December 15, 2026
**Branch:** `port/vortex-v3`
**Status:** Read-only firmware & DTS audit complete; sequenced after Phase G Wi-Fi bring-up.

---

## 1. Read-Only Hardware & Firmware Inventory

From `/home/user/Documents/VORTEXV3_LINUX/firmware/v3-magisk-full-dump/`, vendor `mt6739.dts`, and `drivers/misc/mediatek/eccci/`:

| Component | Verified Details |
|---|---|
| RF Transceiver | **MT6177M** (from supplied MT6739 reference schematic) |
| Modem Firmware (`md1img_a.img`) | `64 MiB` partition; MediaTek `mkimage` `0x58881688` containing `md1rom` (`22,408,164 B` = `21.4 MiB`) |
| Modem DSP (`md1dsp_a.img`) | `16 MiB` partition (`md1dsp_b.img` A/B mirror preserved) |
| Calibration & Identity | `nvram.img` (`5 MiB`), `nvdata.img` (`32 MiB`), `nvcfg.img` (`8 MiB`) — **strictly read-only; never overwrite** |
| Inter-Processor Transport | `md2md_md1_ccif0@10211000` (`mediatek,md2md_md1_ccif0`), ECCCI (`drivers/misc/mediatek/eccci/`) |
| Power & Clocks | `SCP_SYS_MD1` (`scp-sys-md1-main`) |
| SIM Hot-Plug | `md1_sim1_hot_plug_eint`, `md1_sim2_hot_plug_eint` |
| Voice Audio Routing | `mt_soc_voice_md1` (`mediatek,mt_soc_pcm_voice_md1`), `mt_soc_voice_md1_bt` (`mediatek,mt_soc_pcm_voice_md1_bt`) |

---

## 2. Architecture & Integration Audit Scope

1. **Reserved Memory & EMI Protection**:
   - Audit MD1 reserved-memory region, EMI MPU remapping, and protection boundaries so modem boot never corrupts Linux RAM or eMMC DMA buffers (preserving the Kernel #24 modem memory reservation fix).
2. **Modem Boot & Runtime Handshake**:
   - Port/adapt minimal ECCCI/CCCI transport (`CCIF0` + shared memory ring buffers) to load `md1rom`/`md1dsp` and complete the MD1 boot handshake.
3. **Control, SIM, SMS, and Data Ports**:
   - Do **not** assume standard AT, QMI, or MBIM support; audit actual ECCCI character ports (`/dev/ttyC*` / `port_char.c` / `port_proxy.c`) and `CCMNI` network interfaces.
   - Evaluate standard Linux **WWAN** subsystem and **ModemManager** integration (or thin userspace shim) without requiring Android RIL/IMS blobs.
4. **Voice Call Audio Routing**:
   - Integrate `mt_soc_voice_md1` / `mt_soc_voice_md1_bt` with the already-validated MT6739 AFE + MT6357 codec (`vortex-v3-audio-k102`, Kernel #103).

---

## 3. Safety & Sequencing Rules

- **Strictly read-only** during audit: preserve all `md1img_*`, `md1dsp_*`, `nvram`, `nvdata`, and `nvcfg` partitions.
- **Sequencing**: Prioritize Phase G (2.4 GHz Wi-Fi + wireless SSH) before full cellular telephony bring-up.

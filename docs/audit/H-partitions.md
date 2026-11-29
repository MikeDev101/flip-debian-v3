# Partitions: contents, readers, rules (from dump/)

Rule column: **R** = we must read it at runtime, **P** = preserve (never write), **N** = never touch,
**O** = ours (we write it). Identifiers redacted.

| Partition | Content (evidence) | Reader on stock | Rule / action |
|---|---|---|---|
| proinfo | product info: SKU **4058G-2A9CUS1**, camera sensor **GC02M1**, LCD **GC9307P**, eMMC Samsung, battery **VEKEN TLi017C7**, serials | factory/TCL apps, kernel | P; camera = GC02M1 driver/tuning; battery model for fuel-gauge checks |
| para | `ENV_v1`: `off-mode-charge=1` (**power-off charging expected**), `unlock_erase=pass` (bootloader unlocked), `md1_ccb_*` modem gears | LK, kernel | P; power-off charging is a required lifecycle state |
| seccfg | lock state (unlocked) | preloader/LK | N |
| nvram | NVRAM backup region: `APCFG/APRDEB/WIFI` (**Wi-Fi MAC**), `APRDEB/BT_Addr` (**BT address**), `APRDCL/MD_SBP`, AUXADC… | nvram_daemon restore | P; source of identities if nvdata is lost |
| nvdata (ext4) | live NVRAM: md, md3, APCFG (WIFI, BT_Addr, CXP_SBP…), media | nvram_daemon, ccci, wifi/bt | R (identities, SBP); write only CXP_SBP (backed up) |
| nvcfg (ext4) | `sensor` (cal), `fg` (**fuel-gauge parameters**) | fuelgauged, sensors | R/P |
| protect1/2 (ext4) | modem protected NVRAM (`md`): calibration, IMEI | modem | **N** |
| persist (ext4) | `cali.txt`, `mcRegistry` (TEE trustlets), `backup`, `simlock` (**empty**) | TEE, simlock HAL | P |
| oempersist (ext4) | TCL: `tct_call_data`, `apn_info`, `lostmode`, `omadm` (all empty) | TCL apps | P |
| md1img, md1dsp | modem firmware + DSP | ccci_mdinit | N (read-only analysis) |
| spmfw | **SPM firmware: pcm_suspend / pcm_deepidle / pcm_sodi (DVFS)** | generic rc names spm_loader, but executable absent from stock vendor.img | R/P: verify kernel/LK loading and live firmware state before adding any userspace loader; suspend/deep-idle acceptance remains open |
| mcupmfw | MCUPM firmware | kernel/LK | N |
| tee1/2, gz1/2 (empty) | Trustonic TEE / GenieZone | preloader | N |
| lk, lk2, loader_ext1/2, mmcblk0boot0/1, efuse, otp | bootloaders, eFuse, OTP | boot ROM | **N** (anti-rollback / brick risk) |
| boot, recovery, dtbo, vbmeta* | kernel + ramdisks (ours), DT overlays, AVB | LK | O (via tools/avb-footer.py rules) |
| logo | boot logo | LK | O (optional branding) |
| frp | factory reset protection (empty) | Android | N |
| expdb | crash dump DB (empty) | aee | P; could hold kernel and modem crash records |
| metadata (empty), otapkg (ext4), md_udc (ext4), swversion (`UPEJ`), oembin (`DISABLE_POWP`), flashinfo, sec1 | misc stock | stock | P |
| cache | ours: boot state | ours | O |
| super, userdata | golden / main Debian | ours | O |

## Bootloader anti-rollback rules (from lk / mmcblk0boot0 / loader_ext strings)

- LK passes `androidboot.antirollback=%d,%d,%d,%d,%d,%d` (six AVB rollback indexes) and `androidboot.efuse`;
  AVB rollback counters live in **eMMC RPMB** ("mmc rpmb key is already programmed").
- Preloader (boot0) checks image versions (`IMG_VER`, "Bypass antirollback") against **eFuses**
  (loader_ext: EFUSE blow flow).
- **Rules:** (1) never flash a preloader, LK, TEE, SPM or modem image older than the installed one; keep the
  installed versions as the floor (dump/ holds them). (2) Never write RPMB or blow eFuses (eFuse is permanent).
  (3) Our boot/recovery images keep the stock-signed vbmeta with its rollback index (tools/avb-footer.py); never
  substitute an older vbmeta. (4) Last resort if the preloader rejects an image: BROM download mode is reachable
  (mtkclient kamakiri) and can rewrite boot0/LK; so it is recoverable but must be treated as forbidden.

## SIM and network lock

A carrier-locked phone rejects other carriers' SIMs whatever the software does. The AP side is clean on the 4058G
dumped (`persist/simlock` and `oempersist/{lostmode,omadm}` are empty), though stock FPMessaging classes the 4058G as a
DISH device. The modem's own SIM-ME lock is read with `AT+ESMLCK?` (the stock RIL uses `AT+ESMLCK=...`) and `AT+CLCK`
with `"PN"`, `"PU"`, `"PP"`, `"PC"` and mode 2.

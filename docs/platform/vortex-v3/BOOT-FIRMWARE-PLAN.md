# Vortex V3 — Phase F: Open Boot Firmware and Boot Experience

**Created:** December 14, 2026
**Branch:** `port/vortex-v3`
**Status:** Read-only firmware audit complete (Phase F.1); offline logo tooling verified; Phase F.2–F.4 scoped.

---

## Phase F.1 — Stock Boot Logo Analysis (Read-Only Audit Complete)

### 1. Partition & Backup Inventory
- **Backup image**: `/home/user/Documents/VORTEXV3_LINUX/firmware/v3-magisk-full-dump/logo.img` (`8,388,608 bytes` = `8 MiB`).
- **Display owner**: MediaTek Little Kernel (`lk_a.img`) loads and renders the `logo` partition during early boot, charging-only boot, and verified-boot warning states (orange/red state).
- **Container format**:
  - 512-byte MediaTek `mkimage` header (`magic = 0x58881688`, `dsize = 161,315 bytes`, `name = "logo"`, extended header `0x58891689`, `hdr_size = 512`, `hdr_ver = 1`).
  - Payload at offset `0x200`: LK logo table (`u32 count = 42`, `u32 total_size = 161,315`, `u32 offsets[42]`) followed by 42 zlib-compressed raw **BGRA8888** (`32-bit`) bitmaps.
  - **Authentication / certificates**: Trailing MediaTek Verified Boot certificates immediately follow the 16-byte-aligned payload: `cert1` (`1,709 bytes` at `0x27830`) and `cert2` (`957 bytes` at `0x280e0`).

### 2. Asset Map (`42` Images)
- **`[0]` and `[38]`** (`240×320×4`, `307,200 B` raw, identical SHA `1f9178cc3c19`): Main LK/uboot boot splash (`[0]`) and kernel-handoff splash (`[38]`).
- **`[1]`–`[3]`** (`240×320×4`): Low-battery / charging base frames.
- **`[4]`–`[13]`** (`16×23×4`, `1,472 B` raw): Small charging percentage digits `0`–`9`.
- **`[14]`** (`20×23×4`, `1,840 B` raw): Small `%` glyph.
- **`[15]`–`[24]`** (`26×38×4`, `3,952 B` raw): Large charging percentage digits `0`–`9`.
- **`[25]`–`[35]`** (`240×320×4`): Battery charging animation frames, full-battery, and thermal/charger indicators.
- **`[36]`** (`19×4×4`, `304 B` raw): Charging progress bar segment.
- **`[37]`** (`240×320×4`): Charging / status graphic.
- **`[39]`–`[41]`** (`240×320×4`): Verified-boot / warning screens (orange/red state).
- **External LCD (`128×160`)**: No `128×160` assets are present in `logo.img`; all 42 assets target the `240×320` internal LCD.

### 3. Reusable Offline Tooling & Lossless Roundtrip Verification
- Implemented self-contained stdlib Python utility: [`scripts/vortex-mtk-logo.py`](../../../scripts/vortex-mtk-logo.py) (`inspect`, `unpack --png`, `pack`, `verify-roundtrip`).
- **Offline roundtrip test**:
  - Unpacked all 42 images + PNG previews to `artifacts/vortex-v3/logo-audit/unpacked/` (kept out of Git).
  - Repacked to `artifacts/vortex-v3/logo-audit/logo-repacked.img`.
  - `verify-roundtrip`: **PASS** — pixel-identical BGRA8888 across all 42 images (`orig_payload = 161,315 B`, `repacked_payload = 161,315 B`).
- **Offline splash replacement & automated non-target verification**:
  - Added `replace-splash` (modifies **only** entries `0` and `38`, preserving the other 40 compressed blobs verbatim) and `verify-non-target` (verifies all 40 non-target charging, battery %, and warning assets are pixel-identical).
  - Offline test: **PASS** (`all 40 non-target assets ... pixel-identical; changed indices=[0, 38]`).
- **Authentication audit (`lk_a.img`)**:
  - `lk_a.img` contains `logo verify`, `img_auth_stor`, `[avb] img_auth_required = %d`, `Orange State`, and `cert1`/`cert2` version checks.
  - Because `logo.img` carries `cert1`+`cert2` and LK invokes `logo verify`, no modified `logo.img` will be flashed until unlocked-mode `logo verify` and fastboot rollback behavior are explicitly confirmed.
- **Safety policy**: No modified `logo.img` has been flashed; charging graphics, low-battery indicators, and boot warnings are preserved verbatim.

---

## Phase F.2 — Linux Boot Experience (Internal LCD Console & Splash)

### Requirements
- Enable DRM fbdev emulation (`CONFIG_DRM_FBDEV_EMULATION`) + `CONFIG_FRAMEBUFFER_CONSOLE` over the existing MT6739 DRM/KMS internal LCD driver (`240×320`).
- Select a readable bitmap font for `240×320` (`FONT_6x11` or `FONT_8x8` giving `30–40` columns).
- Preserve serial kernel console (`ttyS0`) alongside `tty0` local display console, with a verbose boot toggle.
- Coordinate branding between firmware splash (Phase F.1) and Linux splash, with clean DRM master handoff to userspace GUI and zero dependency on the Debian root filesystem for recovery graphics.

---

## Phase F.3 — Open Boot Firmware Feasibility (Chainloaded U-Boot via `boot_a`)

### 1. Stock Boot Chain Audit (Read-Only)
From `/home/user/Documents/VORTEXV3_LINUX/firmware/v3-magisk-full-dump/`:
- `lk_a.img` (`1 MiB`): `lk` (`587,468 B`) + `cert1`/`cert2` + `lk_main_dtb` (`73,163 B`) + `cert1`/`cert2`.
- `tee_a.img` (`5 MiB`): `atf` (ARM Trusted Firmware BL31, `115,712 B`) + `cert1`/`cert2`.
- **Execution environment at Linux kernel entry (verified live on Kernel #110 `dmesg`)**:
  - **Architecture / EL**: AArch64 (`arm64`), **EL2** (`[    0.006011] CPU: All CPU(s) started at EL2`, Cortex-A53 `0x410fd034`), with ATF BL31 resident at EL3 providing `PSCIv1.0` via `SMC` (`SMCCC v1.1`).
  - **Android `boot_a` load addresses**: Kernel `0x40200000`, DTB `0x44000000`, Ramdisk `0x45000000`, Page size `2048 B`.
  - **Reserved memory**: `ramoops@44410000` sits between DTB (`0x44000000`) and ramdisk (`0x45000000`).
  - **Hardware initialized by LK**: DRAM, MT6739 UART (`ttyS0`), eMMC (`MSDC0` with `MSDCPLL`), internal LCD (`240×320`), PMIC MT6357, MediaTek watchdog.

### 2. Chainloaded U-Boot Feasibility Plan
Because `lk_a` and `tee_a` carry MediaTek `cert1`/`cert2` signatures, **chainloading U-Boot as an Android `boot_a` payload** avoids touching any authenticated early firmware while retaining instant fastboot rollback.

- **Milestone 1 (Minimal Chainloaded Payload)**:
  - Build a minimal AArch64 U-Boot (or tiny EL1 shim first) packaged as a standard `boot_a` image loaded at `0x40200000`.
  - Output diagnostic banner over existing MT6739 UART (`0x11002000`) with zero persistent storage writes.
  - Print verified RAM layout, exception level, timer frequency, and return reliably to fastboot/recovery.
- **Milestone 2 (Full Chainloaded U-Boot)**:
  - Load Linux `Image`, DTB, and external initramfs independently from eMMC (`ext4` read-only) or microSD.
  - Keypad-operated graphical boot menu on the `240×320` LCD (Normal Debian / Recovery / Fastboot).
  - USB fastboot gadget and optional EFI boot support.

---

## Phase F.4 — Longer-Term Firmware Replacement (Research Only)

- Replacing stock LK, ATF (`tee_a`), or Preloader (`mmcblk0boot0`) is a **separate long-term research milestone**.
- Unlocked Android bootloader (`seccfg` orange state) does **not** guarantee unsigned Preloader/ATF/LK execution; MediaTek SBC/SLA/DAA fuse configuration must be audited read-only first.
- **Hard rule**: Do **not** write to `preloader`, `lk`, `tee`, `seccfg`, `GPT`, `eMMC boot0/boot1`, or `RPMB` during feasibility work. Maintain verified full backups and an independent recovery path before any persistent firmware replacement is ever considered.

## Emergency Recovery Tooling & Original Firmware Backups

- **`~/mtkclient` virtual environment**: Available on the host at `/home/user/mtkclient`. **Reserved strictly for emergency recovery** when ordinary `fastboot` cannot restore a working `boot_a` image. Never use it to modify `preloader`, `lk`, `tee`, `seccfg`, `GPT`, or security partitions.
- **Verified original firmware backups** (`/home/user/Documents/VORTEXV3_LINUX/firmware/v3-magisk-full-dump/`):
  - `lk_a.img` (`1.0 MiB`): SHA-256 `9dc6c03dc56bfc25a80118b0209439e64a2ae27fa6f2a11c4597407e068d31aa`
  - `tee_a.img` (`5.0 MiB`): SHA-256 `db092423be1e766f42d9e6d693e4b6a2eabd032686c455379c357577a1374a47`
  - `logo.img` (`8.0 MiB`): SHA-256 `52446f4cc1795a9f64c24337ac7f050358959da49a6294a0c2d5d89c5eb0a02f`
  - `nvram.img` (`5.0 MiB`), `nvdata.img` (`32 MiB`), `nvcfg.img` (`8.0 MiB`): preserved read-only.
- **Phase C.2 recovery transport strategy**:
  - **Primary**: Reuse an established upstream lightweight `adbd` with RSA authentication and FunctionFS compatibility, keeping total `boot_a` size well below LK's `~12 MiB` `lk_crash` threshold.
  - **Fallback**: **USB Ethernet (`CDC-NCM`) + lightweight SSH (`dropbear`)** for authenticated shell access and file transfer if minimizing `adbd` proves impractical.

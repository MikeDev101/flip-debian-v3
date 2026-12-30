# Vortex V3 Complete Android Restoration Procedure

> **Validation Status**: **Theoretically supported & non-destructively validated** (not yet physically restoration-tested). Do not claim full restoration is verified until a physical restoration test is explicitly authorized and completed.

## 1. Android Encryption & Restoration Dependencies

Observed from `firmware/v3-magisk-full-dump/props.txt` and live eMMC inspection:

- **Encryption scheme**: Android File-Based Encryption (`ro.crypto.type=file`, `ro.crypto.state=encrypted`) with **Metadata Encryption** (`ro.crypto.metadata.enabled=true`, `ro.crypto.volume.filenames_mode=aes-256-cts`, `ro.crypto.uses_fs_ioc_add_encryption_key=true`).
- **Partition layout**: 46 GPT partitions on `/dev/mmcblk0` (15,758,000,128 bytes), A/B slots (`ro.build.ab_update=true`, active slot `_a`).
- **AVB / Verified Boot**: `ro.boot.avb_version=1.1`, `ro.boot.flash.locked=0`, `ro.boot.verifiedbootstate=orange`, `vbmeta` chain digest `bcab4a5da46dd32808ecf199dc96412c2ba81265e3363e64e1dc42f9b99fbea8`.
- **Critical dependencies for decrypting `userdata` (`/dev/mmcblk0p45`)**:
  1. `metadata` (`/dev/mmcblk0p8`, 32 MiB, `PARTUUID=d722c721-0dee-4cb8-8a83-2c63cd1393c7`) — stores metadata encryption key blobs. Backed up in `firmware/v3-magisk-full-dump/metadata.img`. **Never modify during Linux development.**
  2. `tee_a` (`/dev/mmcblk0p29`, 5 MiB) — TrustZone / TEE firmware backing Keymaster. Backed up in `firmware/v3-magisk-full-dump/tee_a.img`. **Never modify.**
  3. **eMMC RPMB (`/dev/mmcblk0rpmb`) & hardware-bound keys** — stores Keymaster rollback-protected key material. Not readable/writable from userspace; **must never be modified or wiped**.
  4. `seccfg` (`p11`), `sec1` (`p12`), `vbmeta_a` (`p16`), `vbmeta_system_a` (`p17`), `vbmeta_vendor_a` (`p18`), `super` (`p44`) — backed up in `firmware/v3-magisk-full-dump/`. **Never modify.**
  5. `boot_a` (`p26`, 24 MiB) — stock untouched (`boot_a_stock.img`) or Magisk-rooted (`boot_a_magisk.img` / `out/native/magisk-rollback.img`).
  6. `userdata` (`p45`, 11.54 GiB, `12,394,135,552` bytes, `PARTUUID=3645e6a3-a7e3-19b2-4941-172c10190eef`) — raw encrypted byte-for-byte backup at `firmware/v3-magisk-full-dump/userdata.img`.

### Remaining Limitations
- Because hardware-bound Keymaster keys and RPMB state live in secure hardware and cannot be dumped, a raw `userdata.img` backup is only restorable on **this exact physical device** while `metadata`, `tee_a`, `vbmeta_*`, `super`, and RPMB remain intact and unmodified.
- Restoring `boot_a` alone after `userdata` has been formatted for Linux will **not** restore the original Android installation; `userdata.img` must also be written back to `/dev/mmcblk0p45`.

## 2. Reproducible Restoration Procedure

Only the two partitions modified by Linux (`userdata` and `boot_a`) are rewritten. All other partitions remain untouched.

1. Boot the phone into the known-good **SD-based Linux recovery environment** (insert the original SD card; if `boot_a` has `vortex-emmc-boot.img` or `linux-boot-backup.img`, ensure `/` is mounted on the SD card, NOT `/dev/mmcblk0p45`!).
2. From the host, run:
   ```sh
   scripts/restore-android --confirm-restore-android [--magisk]
   ```
   - Verifies connected ADB device is `VORTEXV3-LINUX`.
   - Verifies `/dev/mmcblk0p45` (`PARTNAME=userdata`, `PARTUUID=3645e6a3-a7e3-19b2-4941-172c10190eef`, `24207296` sectors) is **not mounted**.
   - Verifies host SHA-256 of `firmware/v3-magisk-full-dump/userdata.img` and `boot_a_stock.img` (or `boot_a_magisk.img` with `--magisk`) against `firmware/v3-magisk-full-dump/SHA256SUMS`.
   - Streams `userdata.img` back to `/dev/mmcblk0p45` and verifies the on-device `sha256sum /dev/mmcblk0p45` matches `userdata.img`.
   - Reboots to Fastboot, flashes `boot_a`, and reboots into Android.
3. Confirm Android boots to the original unlocked user environment (`getprop sys.boot_completed` == `1`) with existing data intact.

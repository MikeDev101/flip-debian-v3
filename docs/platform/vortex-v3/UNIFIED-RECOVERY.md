# Vortex V3 — Phase C: Unified Native Recovery Design

## Operating Modes

A single native kernel + initramfs (`build/targets/vortex-v3/initramfs/init`) supports:

1. **Normal Debian boot** (`vortex.arm64_emmc=1`, default): mounts `/dev/mmcblk0p45` and `switch_root`s into Debian.
2. **Unified Native Recovery** (`vortex.recovery=1`, or automatic safe fallback if `/dev/mmcblk0p45` is missing/unmountable): stays entirely in initramfs without mounting persistent userdata.
3. **Charging-only mode**: works on the phone since #166. Selected only by LK's boot mode, never by `bootreason=usb` alone; see [CHARGING-ONLY-MODE.md](CHARGING-ONLY-MODE.md).

## Storage Protection Invariants

- Persistent Debian rootfs is `/dev/mmcblk0p45`; **never mounted automatically** in recovery mode.
- USB mass-storage export defaults to **read-only** (`ro=1`).
- **Mutual exclusion**: mass-storage LUN export is refused if `/dev/mmcblk0p45` is locally mounted; local mount/fsck is refused while the LUN `file` attribute is non-empty (must detach LUN first).
- Hardware write-protection is checked and never silently bypassed.
- Filesystem consistency checks run read-only (`e2fsck -n`) by default; repairs (`e2fsck -p`/`-y`) or writable exports require explicit operator authorization.
- Firmware, NVRAM, calibration, and identity partitions are never exported.

## Recovery Capabilities (Self-Contained in Initramfs)

- USB composite gadget: ACM serial console (`/dev/ttyGS0`) + ADB (`functionfs`) + optional read-only mass-storage (`mass_storage.0`).
- Read-only telemetry: `/sys/class/power_supply/battery/{capacity,voltage_now,temp,status}` and `/sys/bus/platform/devices/mt6357-battery/soc_diag`.
- Safe `reboot` and `poweroff`.
- Known-good vendor recovery (`vortex-emmc-4.14-known-good.img`) remains preserved as an independent fallback.


## Mandatory Graphical Recovery Menu (Phase C Acceptance Criterion)

- Packaged directly into the initramfs at `/bin/vortex-recovery-ui` (standalone statically linked aarch64 C binary, zero external library/Debian/microSD/network dependencies, built from `build/targets/vortex-v3/tools/vortex-recovery-ui.c`).
- Renders on the internal LCD (`/dev/dri/card0` + `inner-lcd-backlight`), navigates via physical keypad (`/dev/input/event*`), handles `SW_LID` blank/restore, and delegates all storage/power operations to `/bin/vortex-recovery` (single authoritative backend).
- USB serial shell (`/dev/ttyGS0`) remains active concurrently as an emergency fallback.


From Debian, `reboot recovery` enters recovery without a key (checked on #155).

### Battery information

Shows what the kernel's automatic charger reports. There is nothing to switch on: the manual charging authorization of earlier versions is gone (#155).

- Level, state and source. `charging` in the kernel only means that the charger is on, so the screen says "No current" after one 10 s average without
  current and "Not charging" after two minutes.
- The current is the average from the charge counter over the last 10 s, not a momentary reading, which can hit the charger's measuring pause.
- "To full, about" comes from the pace of this charge and the top-off measured on December 16. It shows "--" until three whole percent have passed.
- The graph is the level since the recovery started; recovery samples every 10 s on any screen, in memory only.
- On the phone ([capture](battery-status-screen.png), #155): charging and the 90 s start. The other states have only been drawn on the computer.
- Code: `tools/vortex-charge-view.h`, host test `tests/test-charge-view.c`. `tools/recovery-preview.sh` draws all screens into
  [vortex-recovery-v3-preview.png](vortex-recovery-v3-preview.png); `SIGUSR1` makes the recovery save its display to `/run/vortex-recovery-ui.ppm`.

### Restart notice

After a crash, a hang or a forced restart a notice comes before Debian and goes on by itself after 10 s: [BOOT-AND-CHARGE-SUMMARY-20261221.md](BOOT-AND-CHARGE-SUMMARY-20261221.md).

## Physical-Key Recovery Entry (`vortex-keycheck`, Kernel #75)

- Hold **Volume Up** (`KEY_VOLUMEUP`) or **D-Pad Up** (`KEY_UP`) during startup to enter unified graphical recovery without a computer or reflashing `boot_a` (~1 ms `EVIOCGKEY` check on normal boot).
- Verified standalone initramfs recovery matrix ([flash73-standalone-recovery.log](../../artifacts/vortex-v3/charging-mode/flash73-standalone-recovery.log)):
  - Running 100% from initramfs (`vortex.recovery=1`), `/dev/mmcblk0p45` unmounted, `vortex-recovery-ui` running (PID 174), live battery telemetry (`capacity=63`, `3.959 V`, `27.2°C`, `Not charging`).
  - All 8 storage-ownership transitions passed: `export-ro`, `mount-ro` rejected while exported, idempotent `export-ro`, `detach`, `mount-ro` (`ro,relatime,norecovery`), `export-ro` rejected while mounted, `umount`, idempotent `detach`.

## Future improvement: sleep in recovery

Found by reading the source, 2026-12-15 (not measured). Recovery never suspends. With the lid closed it turns the inner
backlight off at once and the outer one after 10 s, then keeps polling every 1 to 5 s at full wakefulness. Wanted: enter
s2idle once the outer display has timed out, and wake on lid, keys and power. Conditions: never while charging is authorized
(the battery driver switches the charger off on suspend) nor while USB storage, ADB or SSH is in use; verify suspend,
resume and current on the phone first.

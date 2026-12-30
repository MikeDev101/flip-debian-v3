# Charging-only boot mode — design (2026-12-21, charging-only mode runs on the phone since #166)

When the phone is off and a charger is plugged in, it should show the battery and charge, not start Debian. This
design builds that on the recovery's "very low battery" screen. The charging-only path crashed on #165 and works on #166; see below.

**Kernel #164 (2026-12-21, flashed to boot_a)** boots Debian normally, class `normal default`, after a restart from
fastboot. LK's `atag,boot` is there, but 12 bytes long (no `boottype`), and #164 wanted 16: it logs
`atag,boot absent (len=12)` and drops the value. So on #164 only `androidboot.mode=charger` can select the mode; that
token was not on this boot's command line. #165 takes 12 bytes.

**Kernel #165 (2026-12-21, flashed to boot_a)** logs `atag,boot len=12 size=00000003 tag=41000802 bootmode=0` after a
restart from fastboot, passes `vortex.lk_bootmode=0` and boots Debian, class `normal default`.

**First charger wake-up (2026-12-21, #165):** Mike shut Debian down and plugged in the charger. A charging screen showed,
then the phone restarted into Debian; no power or OK key was pressed. The kernel had started on USB serial only and
restarted after 13 s, Debian's journal has no such boot, and the next boot reports `last restart: panic`. Cause, reproduced
on the computer: `: > /tmp/recovery.ready` in the boot script. The initramfs has no `/tmp`; only `vortex-recovery` makes
it, and charging-only mode skips that (no SSH). A failed redirection on `:` ends the busybox shell, which is process 1.
That boot's command line was lost, so LK's mode 8 or 9 is inferred from the path taken, not read.

**#166** makes `/tmp` at the start; `tests/test-charger-init.sh` runs the boot script in both modes and fails on the old
one. Flashed to boot_a on 2026-12-21: normal boot into Debian checked.

**Second charger wake-up (2026-12-21, #166): works.** Read over USB serial during the mode: `bootmode=8`,
`bootreason=usb`, class `charger lk-bootmode-8`, no `androidboot.mode`. Still running about 100 s after the kernel
started; display off after its timeout and on again later; charging from 90 s, about 300 to 390 mA into the battery; no
eMMC partition mounted. LK passes no `smem_layout` tag on this boot, so the modem does not bind.

**Exits, #166, 2026-12-21.** Checked by Mike: a key wakes the display, the lid, OK opens recovery, "Power off" in
recovery with the cable in comes back to charging mode, and hold power starts Debian. That Debian boot was read:
`bootmode=0`, class `normal default`, `last restart: normal`, modem driver bound, no failed units.
Not checked: power-off on unplug, a wall charger.

**#167 (2026-12-21, flashed to boot_a):** Debian boots normally, no failed units; `systemctl poweroff` with the cable in
comes back in charging-only mode (`bootmode=8`), keypad light 0. The recovery menu's light has not been looked at.
**The saved battery level did not work on #167 (fixed in #168, see [BOOT-AND-CHARGE-SUMMARY-20261221.md](BOOT-AND-CHARGE-SUMMARY-20261221.md)):** the day byte does not survive a restart. Debian wrote it, the next boot
read 0x60 there; written again in that boot, the register reads back right (0x4d). So something between the two
kernels, probably LK, writes `RTC_AL_HOU[15:8]`, and the level is always refused as too old. The estimate then starts
from the voltage, as before #167. Whether the percent byte survives is not known: nothing but 0 has been saved so far.
What #167 contains:
- The battery level is kept over a restart.
  It was estimated anew at each boot from one voltage reading under load and fell from 22 to 5, 28 to 10, 28 to 12 and
  19 to 12 %. The percent goes to `RTC_AL_MTH[15:8]`, the vendor gauge's own byte (`RTC_FGSOC`), the day to
  `RTC_AL_HOU[15:8]` (`RTC_FG_INIT`). Used at the next boot when at most 3 days old, 15 points below to 25 above the
  voltage estimate, and the battery is at 3.5 V or more. The battery driver's `soc_diag` attribute has `saved_*` lines. The first boot of #167 finds nothing saved, so it still starts from the voltage.
- The recovery menu lights the keypad as Debian does: with the display and by every key, dark after 10 s without a key
  or with the lid closed (`tools/vortex-keypad-light.h`). Charging-only mode keeps it dark; OK to recovery lights it.
- `setup_usb` called `log` before it was defined (`log: not found` in the USB log on every boot since #118).

## Why not USB

The 2026-12-18 charging-origin boot ([LK-CHARGING-BOOT.md](LK-CHARGING-BOOT.md)) showed `androidboot.bootreason=usb`
and `androidboot.force_normal_boot=1`. `usb` is the *power-on reason*: a normal power-on with a cable attached can
carry it too, and it says nothing about whether LK wanted a full boot. So `usb` alone never selects this mode.

What LK uses for the decision is its boot mode. MediaTek LK passes it two ways, by the vendor sources' conventions:

| Source | Charging-only value | Reaches our initramfs today? |
| --- | --- | --- |
| `androidboot.mode=` in LK's bootargs | `charger` | No: setup.c copies only bootmode, bootreason, force_normal_boot |
| `/chosen` `atag,boot` (`struct tag_bootmode { size, tag, bootmode, boottype }`) | 8 or 9 | No: never read |

`KERNEL_POWER_OFF_CHARGING_BOOT=8` and `LOW_POWER_OFF_CHARGING_BOOT=9` come from vendor `mtk_boot_common.h`. Neither
source has been observed on this phone yet; the kernel change below makes the next boot show both.

## Parts

1. **Kernel** `kernel-patches/vortex-v3/boot/0001-vortex-v3-pass-lk-charging-boot-mode.patch`: also copies
   `androidboot.mode=` from LK's bootargs, and appends `vortex.lk_bootmode=<n>` from `atag,boot`. Logs the raw words as
   `V3BOOT: LK atag,boot ...` (or `absent`). Listed in `kernel-source.env`.
2. **Classifier** `initramfs/vortex-boot-class`, one place for the boot decision (it was an inline `if` before). First
   match wins:
   1. `vortex.recovery=1` / `androidboot.bootmode=recovery` → recovery
   2. recovery key held → recovery
   3. charging-only, unless `vortex.charger=0` or the boot reason is a crash (`kernel_panic`, `lk_crash`, `wdt`,
      `watchdog`): `vortex.charger=1` (manual test), `androidboot.mode=charger`, `vortex.lk_bootmode=8|9`,
      `androidboot.bootmode=8|9`
   4. a boot reason without `force_normal_boot=1` → recovery (unchanged)
   5. normal. `bootreason=usb` is logged as `normal usb-power-on-not-routed`.

   Every command line that does not carry one of the new tokens gets the same result as before.
3. **Boot script** `initramfs/vortex-arm64-emmc`: logs `VORTEX_HANDOFF: boot class ...`. In charging-only mode it
   starts `vortex-recovery-ui --charger` before USB setup, sets up USB serial only (no mass storage, no network, no SSH),
   never starts Debian, and leaves every eMMC block device read-only, as recovery does.
   On a Debian boot it writes `/run/vortex-boot-class` (`BOOT_CLASS=`, `BOOT_REASON=`, `LK_CHARGING=0|1`).
   `LK_CHARGING` is 1 whenever LK asked for charging, even with `vortex.charger=0`; `vortex-modem.service` uses it to
   stay off on such a boot, where LK's modem metadata is missing.
4. **Screen** `tools/vortex-charger-mode.h`, `vortex-recovery-ui --charger`. Reads only; the kernel's automatic
   charging does the charging, with all its protections, as in every other mode.
   - Battery with a level bar, percent, the charger state in the recovery's words (`charge_label`), and the time to
     full when known. Below 5 % it shows the original "The battery is very low. / Please wait." text.
   - **Hold power 2 s**: restart into Debian through `vortex-recovery reboot`. The kernel's restart sets the watchdog's
     bypass-power-key flag, which tells LK to boot normally rather than to charging mode (to be verified).
   - **OK** (screen on): the full recovery menu.
   - Any key, the lid or a plug change turns the display on for 15 s; closed lid uses the outer display ("Charging").
   - **Charger removed** for 10 s (fresh `no_usb` readings only): power off, with a countdown.
   - Preview: `vortex-recovery-ui --dump-ppm DIR` writes `17_charger` to `20_charger_unplugged`; on the phone,
     `vortex-recovery-ui --demo charger` draws it with made-up numbers.

## Host checks done

- `tests/test-boot-class.sh`: 20 command lines, including the 2026-12-18 one (→ normal), PASS with `sh` (dash).
- `vortex-recovery-ui.c` builds with `gcc -Wall` and no new warnings; the charger screens render in `--dump-ppm`.
- Kernel patch: `git apply --check` against the post-bring-up `setup.c` lines only. **Not compiled**; no kernel tree.

## On-phone validation, when the battery is above 30 % and Mike approves each flash

1. Build a new candidate with this change and `vortex.charger=0` on the boot image command line, so nothing is routed
   yet. Record `/proc/cmdline` and the `V3BOOT` lines for: power key without USB, power key with USB, and plugging
   the charger into the switched-off phone. Write down whether LK draws its own charging screen first.
2. If `androidboot.mode=charger` or bootmode 8/9 shows up only in the charging-origin boot, drop `vortex.charger=0`.
   If it never shows up, stop: the mode stays inert, and the next question is how LK decides (no USB heuristic).
3. On the phone: hold power → normal boot (not back into charging mode); unplug → power-off after 10 s; OK → menu;
   lid and display timeout. Check charging current is the same as in Debian.

## Open questions

- Whether the 2026-12-18 boot was LK starting the kernel by itself, or a power-key press from LK's own charging screen.
  In the second case it *should* boot Debian, which is what the classifier does.
- If the UI cannot start (no DRM), charging-only mode has no display; USB serial is the way in, and holding power
  until the PMIC resets the phone.
- Recovery's "sleep" improvement (UNIFIED-RECOVERY.md) would help here too; the screen loop wakes once a second.

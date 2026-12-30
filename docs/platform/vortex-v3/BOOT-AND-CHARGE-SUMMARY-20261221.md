# Battery level, fast charging, lk_crash and restart notice (2026-12-21, kernel #172)

On the phone: #173, `artifacts/vortex-v3-charging-mode/k173.img`, sha256
`cf2767efbdbc1273aa4b4817544abe3066c1ee04f8835ddd72ba7381bd30b0bb`: #172 plus patch 0011, same modules. To go back, flash `k172.img`, sha256
`5ed9e34817b2419a7e885a787331e497b8b453645e7e0060c69501283c5b8f50`. It also contains the modem's packet data driver and network options
([MODEM-KERNEL-INTEGRATION.md](MODEM-KERNEL-INTEGRATION.md)), so its modules had to be replaced with it. #171 was the same without the notice text for a hang.

**Rollback to #166:** first `/var/backups/vortex-kernel-modules-20261221T123613Z/rollback.sh` on the phone (restores the old modules), then flash `k166.img`.

## Battery level over a restart (patch 0008)

The day stamp of #167 was lost between the kernels, so the saved percent was always refused. The stamp is gone. The saved percent is used when it is at
most 15 points below and 25 above what the voltage says and the battery is at 3.5 V or more; otherwise the lower of the two counts. `soc_diag` has
`settled`, and `scripts/vortex-flash-boot.sh` waits for it (at most 10 minutes) before it applies the 25% rule.

Phone: every one of the restarts and power-offs (#168 to #172, clean and forced) began with the level it had before, 92 to 96%, while the voltage said
4 to 7 points less. A low battery (near 25% or below) has only been tested on the computer.

## Charging at once (patch 0009)

| | Before (#167) | Now |
|---|---|---|
| Kernel start to current, Debian | 90.5 s | 0.96 to 1.0 s |
| Kernel start to current, charging-only mode | 90 s | 0.97 to 0.98 s |
| USB power to current while running | up to 15 s without a computer | 35 to 43 ms (simulated, see below) |

The kernel starts some seconds after the key or the cable; that time belongs to the boot loader, which charges the battery itself for a moment.
The plug-in numbers come from running the kernel's plug-in interrupt handler on the phone with the cable in, nine times with the computer's USB on or
off. The cable was not moved, so the supply's rise is not in them. A wall charger has not been tried.

No check was removed. Tested again on #171: the loop stalled at 0.39 A, hardware cut after 30.0 s; temperature limit lowered to 20 C, switch set within
6 s, clearing refused, a plug-in did not start it again, an orderly restart cleared it. Before the charger goes on, the limits are written and read back as before.

- A computer that has not set the phone up yet is now drawn from at up to 450 mA; the USB rules allow 100 mA. Stock does the same.
- The first pass after boot logs `fault_pause` for about 15 ms: a fault bit the boot loader left, cleared by the first switch-off.

## lk_crash (patch 0010)

`androidboot.bootreason` comes from the boot loader's SRAM console. At every start the boot loader copies an older record of that console from the `expdb`
partition over it. The record held a boot loader crash from our own bring-up, so every restart said `lk_crash`. Stock Android empties that partition; Debian
does not.

The kernel now clears the crash type in the live console and tells a copied record from a new crash (`/sys/kernel/vortex_reset/boot_loader_crash`:
`none`, `old_record`, `new`). When the watchdog reset the phone in a test, the boot loader stored the cleaned console as its new record. Since then
the reason is `reboot` after a restart and `usb` after a power-off with the cable in, on every start so far.
We wrote nothing to `expdb`. On another phone with an old record, `lk_crash` stays on the command line until such a reset, but Linux reports `old_record` and
shows no notice.

- A new boot loader crash cannot be made safely; only the computer tests cover it. One that comes before this kernel's first start after a power loss is taken for old.
- **Open:** the copy also covers the RAM that keeps the kernel's last messages, so after the panic test the log of the panic was not in
  `/var/lib/systemd/pstore`. What is there can be from an earlier crash.

## Restart notice

![Kernel panic and hang, as saved by the phone](restart-notice-phone.png)

Shown before Debian starts, in the recovery's look, from the kernel's record and not from `bootreason`. "Continue booting Debian" is chosen and starts by
itself after 10 s (60 s after a key). `tools/vortex-restart-notice.h`; all screens in [vortex-recovery-v3-preview.png](vortex-recovery-v3-preview.png).

| Phone test | Reason | Notice |
|---|---|---|
| Clean restart, power-off, leaving charging-only mode, flash | `normal` | none |
| Kernel panic (SysRq-C) | `panic` | Unexpected restart, Kernel panic; Debian after 10 s |
| Forced restart (SysRq-B) | `forced_restart` | Forced restart; Debian after 10 s |
| Power key held until the phone resets (Mike) | `watchdog` | Unexpected restart, Watchdog reset: wrong, fixed in #173 (below) |
| Hang until the watchdog resets, three times | `unknown_forced` | Unexpected restart, Hang or loss of power (#172; on #171 it still said Forced restart); Debian after 10 s |

After a hang the watchdog now resets the power chip too, and the note that would say `watchdog` is gone afterwards. The preloader clears the power chip's own
record, so a hang cannot be told from a loss of power. Mike tried the notice's three choices on the phone: Debian, filesystem check and recovery all work.

### Power key held until the phone resets (patch 0011, #173: on the phone, the key hold not tried yet)

#172 called it a watchdog reset. The power chip does record a long press (`STRUP_CON4` bit 14, `JUST_PWRKEY_RST`), but LK looks at it first: when it is
set, LK clears it by writing bit 4 (`CLR_JUST_RST`) and leaves bit 4 set ("detecting pmic just reset", LK file offset 0x33f8). The kernel looked at bit 14
only. RAM outlives a long press, so the note "running" was all that was left, and that means watchdog.

| Restart, as the phone reported it | State | Note | `STRUP_CON4` | `bootreason` |
|---|---|---|---|---|
| Power key held | `0xa5` running | 1 running | `0x0010` | `PowerKey` |
| Hang, on #171 and #172 | `0xa5` running | 0 none | `0x0000` | `reboot` |
| Panic | `0xa5` running | 2 panic | `0x0000` | `usb`, `lk_crash` |
| Clean restart, power-off | `0x5a` orderly | 3 or 0 | `0x0000` | `reboot`, `usb`, `lk_crash` |

#173 takes either bit for a long press and clears both, so that the next restart is not taken for one. A panic, a forced restart or an orderly shutdown
before the key was held keeps its own name. A long press never clears the charging kill switch, as before. The notice needed no change: it already had
"Forced restart, Power key held" for `long_press`.

## Tests

Computer: `test-battery-soc`, `test-charge-policy`, `test-vendor-linear`, `test-charge-guard`, `test-charge-view`, `test-keypad-light`, `test-restart-notice`,
`test-boot-class.sh`, `test-charger-init.sh`, `test-ccci-boot.sh`, `test-vortex-modem.sh`: all pass.
Phone, end state: Debian on #172, no failed units, Wi-Fi and Bluetooth up, no module errors. The modem was not started: its autostart service is in the
image's files but not installed on the phone.

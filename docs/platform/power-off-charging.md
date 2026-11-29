# Power-off charging and the power-off alarm

`para` has `off-mode-charge=1`: plugging the charger into a powered-off phone makes the bootloader boot the kernel
in charger mode.

## Stock (vendor/system rc + /system/bin/kpoc_charger strings)
- Mode: `androidboot.mode=charger` → init `on charger` → `class_start charger`. kpoc_charger reads the MTK boot
  tag `/proc/device-tree/chosen/atag,boot` (`{size, tag, mode}`; mode **8** = KERNEL_POWER_OFF_CHARGING,
  **9** = LOW_POWER_OFF_CHARGING; 0 = normal, as read on a normal boot).
- Service: `kpoc_charger` (class charger, group system wakelock, caps BLOCK_SUSPEND SYS_ADMIN SYS_BOOT) +
  health HAL 2.1 (`class hal charger`) + lights HAL. Also `on charger` in init.mt6739.rc releases the boot pins
  (`boot_freq "-1 -1"`, `KIR_BOOTUP -1`) and init.mt6739.usb.rc sets up the gadget; `fuelgauged_nvram` and
  `vendor.light-default` run in charger mode.
- Behaviour: draws the charging animation on fb0 (blank/unblank around it), battery % from health; charger
  presence from `/sys/devices/platform/charger/ADC_Charger_Voltage` ("charging source not available for N ms at
  KPOC startup" → exits/powers off); over/under-temperature and error logos from
  `/sys/devices/platform/charger/BatteryNotify` and `BatJeitaStatus`; LED states `lights_chgon` / `lights_chgfull`
  / `lights_chgexit`; autosuspend between redraws (libsuspend), woken by power-supply uevents and keys;
  power key long press on `pmic-keys`/`gpio_keys`/`keypad` "reaches boot condition" → exit → `reboot` (normal boot).

## Stock's drawing, read from its binaries

`kpoc_charger` draws through `/system/lib/libshowlogo.so` (MediaTek, with TCL's `ShowExtScreen` for the outer
display); the pictures are the logo partition's (`logo.bin`: 56 zlib-compressed BGRA pictures, no dimensions).
- Layout for 240x320 (`init_charging_animation_ui_dimension`, table copied into `charg_anim_ui_dimen`): battery
  inside 82,122-158,239; first digit 92,67-108,90 (digits 16x23, the second one slot to the right); percent sign
  124,67-144,90 (20x23); top wave 82,160-158,173 (76x13).
- `fill_animation_battery_new`: 100 % and above: picture 37 (full battery with "100%"). 0-9 %: picture 26+n of a
  9-step cycle (orange low-battery wave), the one digit in the second slot, then the percent sign. 10-99 %:
  background 35, the fill (76x1 line, picture 36) from `239 - 117 * (level - 10) / 90` down to 239, two digits
  (pictures 4-13) and the percent sign (14), and up to 90 % the wave 16+n sitting on the fill. Pictures 15 and 25
  are not drawn.
- Outer display (`ShowExtScreen::showExtScreen`): 1 = hot: picture 55, 2 = cold: 54; 100 %: 53; else pictures
  `44 + max(level / 10 - 1, 0)` up to 53, one every 300 ms, repeated (the battery filling up from the level).
- Warnings: 3 = "Error! Please plug out charger!" (charger over-voltage), 42 cold, 43 hot, 39-41 low battery.
- kpoc's constants: 200 ms between frames, 6 s and 3 s timeouts, 100 ms steps; inputs `pmic-keys`, `gpio_keys`,
  `keypad`. This phone has no charging LED (`/sys/class/leds`: lcd-backlight, button-backlight, subbacklight,
  vibrator).

## What we run (build/tools/flip-charger.c)

1. The ramdisk (`build/initramfs/init`) reads the boot tag's mode; 8 or 9: no boot animation, no backlight, and
   `switch_root ... /sbin/init 4`. The mode is kept in `/run/flip-boot-mode`.
2. Runlevel 4 starts only what charging needs: flip-android, flip-nvram, flip-thermal, flip-battery (fuelgauged and
   the battery guard), flip-bootok, SSH and D-Bus. flip-radio, flip-mobile-data, flip-hotspot and flip-tee list
   only 2 3 5, and Debian's Bluetooth is held out by `/etc/insserv/overrides/bluetooth`. init runs
   `flip-charger` (inittab `CH:4`) instead of `flip-session` (`FT:235`).
3. flip-charger draws stock's pictures (`tools/extract-charger-images.py` takes them from the stock logo image when
   the runtime is extracted, into `/opt/android/media/charger`, each checked at the size stock draws it), exactly as
   above: main display while the lid is open, outer display while it is closed. Lit for 6 s after the start, a key,
   the lid, or a charger or warning change; then backlight off, panel powered down and its wake lock released.
   Hot, cold and over-voltage use the kernel's `BatteryNotify` bits (`mtk_charger_intf.h`: 1 VBUS over-voltage,
   2 battery over-temperature, 32 battery low temperature), not TCL's `BatJeitaStatus`, whose values are not in
   the kernel source we have.
4. The power key held more than 0.5 s: `reboot` (the bootloader then starts normally) **only when the battery is above
   3.45 V**; at or below it, stock's low-battery picture (logo 2: the empty battery with the bolt) stays until the next
   press, which checks again. Traced from `kpoc_charger`: its long-press thread waits 100 ms steps until
   more than 500 ms have passed (0x4fc8: microseconds against 500 × 1000), logs "pwr key reaches boot condition", reads
   `get_voltage` (the health HAL's batteryVoltage, mV, times 1000) and boots only when it is above the global at .data
   0xb170 = 3450000 µV; otherwise "VBAT <= %d" and `show_low_battery` = `anim_show_logo(2)`. An unreadable voltage is 0
   there (no boot). A tap clears the picture (stock clears its flag when the press ends before the condition). No charging source (`charger`, `usb` or
   `ac` online) for 3 s: `poweroff` (with no charger the kernel powers off for real). Without stock pictures it draws
   a plain battery outline filled to the level.
5. Event-driven: input devices and power-supply uevents; nothing runs on a timer while both displays are dark.

Verified on the phone (journey `power_off_charging`): switched off with the cable in, the bootloader
booted mode 8; runlevel 4 ran flip-charger, the fuel gauge and the battery guard, and none of the GUI, radio,
Bluetooth, hotspot, mobile data or Wi-Fi; the screen's digits and percent sign were stock's pictures pixel for pixel
(97 %); dark after 6 s, a key lit it, the lid closed showed a stock frame on the outer display and the main display
dark, the lid open brought it back; the power key held restarted into the normal system (mode 0, runlevel 2, GUI).
The shutdown out of a charging boot records that no radio was started (`/var/log/flip-radio-shutdown.log`), which
the regression check accepts only together with "radio already stopped". Host-tested only: the charger removed
(power-off after 3 s; needs a person to pull the cable), the hot, cold and over-voltage pictures, the low-battery
frames (the battery was at 97 %), and a charge rising over hours in this mode. Suspend between frames follows the
system's autosuspend setting, which is off on a development phone.

## Power-off alarm: what stock has

- The vendor init file declares `service poad /vendor/bin/poad` (class main), but **the binary is not in this
  product's vendor image** (`rc-services.tsv`: exists = NO; not in `/vendor/bin`, `/system/bin` or
  `/system_ext/bin`). `poad` is MediaTek's helper for playing the alarm on an encrypted phone before the user
  data is unlocked; this product does not ship it. So "stock `poad`" is not something to copy or run.
- What stock does have: the clock app (`FPDeskClock`) with the framework's power-off-alarm support, which rests
  on the PMIC real-time clock being able to **power the phone on at the alarm time**. The bootloader then
  reports an alarm boot in the same boot tag used for power-off charging
  (`/proc/device-tree/chosen/atag,boot`, field `mode`; MediaTek's value for alarm boot is 7, not confirmed on this
  phone).

### Power-off alarm on this port (verified on the phone with the cable in)
- Facts from this phone: a plain RTC wake alarm (`wakealarm`) does not survive power-off (set, switched off into
  charging mode: nothing at its time). This kernel has MediaTek's power-on alarm: a timerfd on
  `CLOCK_POWER_OFF_ALARM` (12, `include/uapi/linux/time.h`; no capability needed) saves it in the RTC (`set al time
  ... (5)`, cleared with `(4)`); when it comes in charging mode the RTC handler restarts the kernel
  (`kernel_restart("kpoc")`), and the bootloader starts the normal system: boot mode 0, `androidboot.bootreason=rtc`
  (observed exactly at the time set).
- What we do: the GUI's clock sets the power-on alarm to its next deadline minus 2 minutes whenever it arms its wake
  timer (build/gui/clock.c `power_on_alarm`), and clears it when no alarm is set; the normal system is up in about
  30 s and rings the alarm on time. The GUI (flip-ui) has CAP_WAKE_ALARM and CAP_BLOCK_SUSPEND for its wake timer, as
  stock's system_server.
- Not proven: a phone truly off (no cable; the bootloader's alarm boot), and the ring after such a start (audible).


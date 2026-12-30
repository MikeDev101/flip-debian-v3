# Automatic charging, kill switch and restart detection (Kernels #151 to #155)

**Automatic, unsupervised charging is approved** (owner, 2026-12-16, on condition that the charge on #153 validates; it did the same day). It rests on
the full charge below, the hardware cutoff with the safety loop stalled (30.2 s), the unplug test, and the kill switch tests on #151.
It is the kernel's default: patches 0003 to 0006 are in every kernel `build-kernel.sh` builds, and nothing in the image changes it.

Source: `kernel-patches/vortex-v3/charging/0003-vortex-v3-automatic-charging-kill-switch.patch`, then 0004 to 0006.
Files below are in `/sys/bus/platform/devices/mt6357-battery/` unless a full path is given.

## Use

| Task | Command or file |
|---|---|
| Read the state | `cat charge_status` |
| Stop all charging until the next orderly restart | `echo 1 > charge_kill` |
| Clear that | `systemctl reboot`; nothing else is accepted |
| Pause charging for this boot only | `echo 0 > charge_auto` |
| Why the phone last restarted | `cat /sys/kernel/vortex_reset/reason` |

Losing USB power, reconnecting it and a sagging supply only pause charging. They never set the kill switch.

## Power sources

- Since #168 (patch 0009) charging starts within about a second of the kernel or of USB power, from any source; the 90 s after boot and the 15 s below
  are gone. Numbers and tests: [BOOT-AND-CHARGE-SUMMARY-20261221.md](BOOT-AND-CHARGE-SUMMARY-20261221.md).
- Computer: charging started once it granted 500 mA (up to #167). If it goes to sleep or drops the phone and leaves the power on, charging goes on after 15 s at the
  same 450 mA limit (#155, patch 0006). Up to #154 it stopped until USB power went away; see [below](#computer-asleep).
- Plain charger or battery pack (#152, patch 0004): USB power for 15 s without a bus reset from a host. Same 450 mA limit. Stock also draws from such
  sources. The data lines are not measured (no BC1.2), so a computer that never starts USB counts as a plain charger.
- Once a host was seen, the source is shown as a computer until USB power goes away. Up to #154 that also kept it from counting as a plain charger.

## What trips the kill switch

| Trip | Condition |
|---|---|
| Temperature | 50 C or more, three passes, while charging or within 10 minutes after |
| Voltage | above 4.45 V, three passes |
| Current | gauge above 520 mA three times, or charger path above 600 mA five times |
| Current while off | charger still on, or above 60 mA, after it was switched off |
| Time | charge timer, or top-off that ends with more than 150 mA still flowing |
| Sensors and control | failed or frozen readings, failed register writes, charger watchdog expiry |

## Hardware and software protection

- In hardware: the charger's 32 s watchdog (measured cut 29.4 s), its voltage regulation and its overvoltage detectors.
- In kernel software only: battery temperature, every gauge-based current check, the timers and the current-while-off check. If the kernel hangs these stop, and the
  hardware watchdog ends the charge.
- Battery temperature has no hardware cutoff that we have verified.

## Restart detection

A byte in a battery-backed PMIC register holds the running, orderly and killed marks; a note in reserved RAM tells panics and
forced restarts apart. Both survived the boot chain in every test below.

- Removing the battery loses the byte, and with it the kill switch. The next boot reports `power_loss_or_first_boot`.
- `reboot -f` counts as orderly.
- Long press is read from what LK leaves of a PMIC flag (since #173, not tried on the phone yet; #172 reports it as a watchdog reset, see BOOT-AND-CHARGE-SUMMARY-20261221.md).

## Results on the phone, December 16

| Test | Result |
|---|---|
| Safety loop stalled while charging at 0.39 A | Hardware cut at 29.4 s; current gone, USB still 5.05 V |
| Automatic start | Charging by 98 s after boot without a command |
| Temperature trip, limit lowered to 20 C | Charger off within 5 s |
| Clearing attempts from userspace | All refused |
| SysRq-B | `forced_restart`, still killed, also after the 90 s boot hold |
| Panic | `panic`, still killed |
| SoC watchdog reset | `watchdog`, still killed |
| `systemctl reboot` | `normal`, cleared, charging resumed |
| Unplug and replug | Charging resumed, switch clear |
| #152: stall test | Hardware cut at 29.9 s |
| #152: power without USB data, simulated | `source=charger`, 390 mA after 15 s; back to `computer` on reconnect |
| #152: real battery pack | Recognised after 15 s; 42% to 44% in 4 minutes, same pace as on the computer |
| Logger's own trip at 20 C, silent | Switch set, charger off |
| #153: charge to full on the computer | 61% to full in 91 min, ended by itself on low current at 4.39 V; no trip, 23.4 C at most |
| #155: stall test | Hardware cut at 29.8 s; charging resumed, switch clear |
| #153: after full | Charger stayed off for 10 min, kill switch clear, both charger settings present |

Not run on the phone: a wall charger, long press, battery removal, poweroff and power on, recharge, cold and warm limits, the other trips.

## Charger on, no current

Seen on #150 (December 16, about 12:01) and on #152 (the same day at 60%, after 28 minutes of charging). Every enable bit is set, USB is at 5.05 V, no
fault is reported, and the battery discharges at about 80 mA. The charge counter confirms it. It is not dangerous, but the phone does not charge.
The kernel still reports `charging` and does not act on it.

What is known:
- On #152 the last current flowed up to a one-second measuring pause; after it the charger was switched on again and nothing followed. The #150 samples
  are too coarse and some fell on the pauses, so they fit this but do not prove it.
- The kernel switches the charger off and on again about every 10 s, and that does not end the fault. On #150 a restart did. Unplugging during the fault is untested.
- 12 charger registers (0a88, 0b88 to 0b9a) were compared with 25 samples from a normal charge on the same kernel. Only the current comparator differs: it
  never trips in the fault. So the state that blocks the current is inside the charger and not readable.
- Two settings that the stock driver makes are missing: `RG_USBDL_RST` (0b94, stock 02aa, here 02a8) and `RG_BC11_RST`/`BB_CTRL` (0b98, stock 0600, here 0000).
  They were right in the December 10 captures, so the boot loader probably sets them and they are lost with USB power. Normal charging has been
  captured without them too, so on their own they do not explain the fault.
- The kernel's pause clears only `CHR_EN`; so does stock's.

Test on the live fault (`tests/charge-evaluation/stall-test/`, a temporary module that never switches the charger on):

| Step | Result |
|---|---|
| Nothing changed | -93 mA over 25 s; the current comparator does not respond after a switch-on |
| The two missing settings written | 340 mA at once, 389 mA after; the comparator responds 3.9 ms after each switch-on |

So the missing settings are what keeps it stuck, and probably what lets it happen. The two were written together, so which one matters is not known.
The earlier idea that the charger's unplug detection fires during the rise after a pause is refuted: 3.9 ms is far inside its 64 ms. Clearing all enable
bits was not needed and not tried.

Fix, patch 0005 (Kernel #153): both settings are written and read back on every charging pass.
If less than 50 mA flows through the charger for 30 s, `charge_status` says `state=stalled` and the power supply "Not charging"; not a reason for the kill
switch. On the phone, with the registers sampled five times a second while the cable was pulled for 15 s:

| | 0b94 | 0b98 |
|---|---|---|
| After boot, before the kernel's first charge | 02aa | 0600 |
| USB returns | 02a8 | 0000 |
| 0.3 s later, charging starts | 02aa | 0600 |

So the boot loader makes both settings, they are lost with USB power, and #153 restores them. The hardware cutoff with the loop stalled still passes (30.2 s).
A charge of 91 minutes to full then ran without the fault, which had taken 28 minutes to appear. The `stalled` state itself has not been seen on the phone.

## Computer asleep

Found on December 17 on #154, from the kernel log of the phone in recovery. The battery was full at 54 minutes. At 70 minutes the state went from `full` to
`usb_not_ready` with USB still at 5.06 V: the computer had most likely gone to sleep, which suspends the USB bus. The phone then had no allowance to draw
current, and because it had seen a computer before, it did not count the source as a plain charger either. Nine hours later, when the computer woke
up, the battery was at 3.68 V and 16%. The recharge check at 4.15 V never ran, because it only runs while the source may be used.

Stock does not stop either: with `CONFIG_USBIF_COMPLIANCE` off, its driver ignores that the bus is suspended. Fix, patch 0006 (#155): 15 s without a computer that
has set the phone up count as a usable source, whatever was seen before. Also, a recharge that begins after such a pause starts its own 12-hour timer
instead of going on with the one of the finished charge. This is in the kernel, so Debian and recovery behave the same.

On the phone (#155, in Debian, USB connection taken down by the phone for 60 s with the power left on): `usb_not_ready` at once, `charging` again after 15 s at about
390 mA, no break when the computer came back. A computer that really sleeps has not been tried.

## At full

The charge ends after six readings in a row at or below 120 mA, 10 s apart. The readings are noisy, so it took until about 70 mA into the battery.
With the charger off the phone runs on the battery even with USB connected (70 to 95 mA), and the level falls: 96% after 10 minutes. Charging starts again at
4.15 V; that has not been observed. So a phone left on USB moves between full and that level, and the power supply says "Full" meanwhile.

## On the phone's display

The recovery's *Battery information* shows level, state, source, average current into the battery, voltages, temperature, charge time, time to full, kill
switch (with the reason once tripped) and a graph of the level since the start: [UNIFIED-RECOVERY.md](UNIFIED-RECOVERY.md).

## Temporary logger and alarm

**Removed from the phone on December 16 after the charge to full** (`install.sh off`); the logs stay. They are test tools and not in the image: the logger
wakes up every 10 s, and the kernel reports the same state in `charge_status` and its log. Their status screen is gone; the recovery took over its
features.

`build/targets/vortex-v3/tests/charge-evaluation/install.sh on|status|off` (from the computer).

- Logs on the phone: `/var/log/vortex-charge/summary`, `events.log`, `samples.csv`.
- The alarm is a 1 kHz beep from the speaker and a flashing main backlight. It starts only after a fault has set the kill switch or
  when the battery stays abnormal after the cut. Any key silences it, or `touch /run/vortex-charge-alert-ack`.
- The sound, the flashing and the key have not been tested on the phone; only the silent dry run was.

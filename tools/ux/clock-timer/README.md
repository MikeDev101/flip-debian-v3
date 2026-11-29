# Clock: Timer and Stopwatch

Status 2026-11-23: built and host-tested (rules, journeys light and dark, captures 440-459); on the phone next
(`tools/acceptance/phone-journey/journeys/timer.py`, silent).

## Stock evidence (FPDeskClock, versionName 11, from the stock system image; disassembled privately with baksmali)
- **Tabs**: Alarm, World clock, Timer, Stopwatch (`menu_alarm`, `menu_clock`, `menu_timer`, `menu_stopwatch`).
- **Timer** (`TimerFragment.updateMenuBar`, source 1100-1164): setting it up: `Set` / `Start` (only with a time) /
  `Settings`; running: `Reset` / `Pause` / (nothing, or `+1Min` once past its end); paused: `Reset` / `Resume`;
  run out: `ExpiredTimersActivity`, `""` / `Stop` / `""`, title "Time's up" (`timer_times_up`). Digits are typed
  into `NewTimerSetupView` from the right, up to 99:59:59; shown `"%d:%02d:%02d"` (`hours_minutes_seconds`).
- **Stopwatch** (`StopwatchFragment.flashMenubar`, 877-891): reset: `""` / `Start` / `""`; running: `Reset` /
  `Pause` / `Lap`; paused: `Reset` / `Resume` / `""`. Laps `Lap %d` (`lap_number_single_digit`), newest first, at
  most 98 (AOSP `canAddMoreLaps`).
- **Settings** (`res/xml/settings_dish.xml`): a TIMER section with Vibrate (`timer_vibrate`, AOSP default off), Sound
  (`timer_ringtone`, stock's own `timer_expire.ogg`), Gradually increase volume.
- **After a restart of the phone** AOSP's `Timer.updateAfterReboot` and `Stopwatch.updateAfterReboot` carry a running
  one on by the wall clock.

## Ours
- Clock's three tabs: Alarm, Timer, Stopwatch (no world clock: one zone, the phone's). Left and Right move between
  them (`page_tabs`, a shared component: a strip under the title, the current one in the accent). Clock opens on
  the tab it was left on. One title, "Clock".
- Soft keys as stock within the standard (C4: right is Back, or Erase while digits are typed): Timer set-up
  `Settings` / `Start` / `Erase`-`Back`; running `Reset` / `Pause` / `Back`; paused `Reset` / `Resume` / `Back`.
  Stopwatch `""` / `Start`, `Lap` / `Pause`, `Reset` / `Resume`. The laps under the time, newest first, the lap time
  and the total.
- Time's up is the alarm's ringing page (shared: wake lock, both displays, the outer card, volume keys, the lid,
  a call), with `Stop` alone. Every way out stops it (OK, Back, End, the lid, a volume key set to Stop or Snooze);
  a call that starts takes its sound, the page stays. An alarm rings over it; the timer's Time's up comes after.
- Sound: Clock Settings › Timer sound (Silent or a licensed tone; Kitchen Bell by default: stock's own sound is not
  ours to ship) and Timer vibrate (Off by default, as AOSP).
- Time: a running timer or stopwatch is an instant of the boot clock (counts suspend; a wall-clock change does not
  move it) with the same instant on the wall clock for a restart of the phone (as AOSP). The timer's end is a
  wake-up timer on `CLOCK_BOOTTIME_ALARM` (shared helper `plat_wake_timer`, the alarm's too), armed with what is
  left, so it rings from suspend. Stores `timer` and `stopwatch` in the settings directory, written at each change
  of phase, never while counting. A tab redraws only while it is on top and the screen is on.
- Rules without LVGL or I/O: `timer_rules.c` (host test `test_timer_rules.c`, in tools/test-all.sh). Journeys:
  `tools/ux/clock-alarm/journeys.py` (`timer-*`, `stopwatch-*`, `tabs`; in the host suite since 2026-11-23 through
  `test_clock_journeys.py`). Captures: `tools/ui-previews-all.sh` 440-459.

## Not covered
- Its sound on the phone (the rule: the phone stays silent) and its wake from suspend (a development phone
  does not suspend: the suspend test planned in docs/platform/wakeups.md covers both alarms and the timer).
- Stock's world clock tab, the stopwatch's Share of laps, more than one timer, `+1Min`, gradually increasing volume.

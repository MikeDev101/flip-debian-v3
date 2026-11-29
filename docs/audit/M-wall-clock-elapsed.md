# Elapsed time and the wall clock

The system clock jumps: on this phone it went from 2010 to 2026 when the network time arrived, and a watchdog that
compared wall-clock timestamps rebooted the phone. The RTC keeps the time across reboots now, so a jump is rarer but
still possible (first boot, a lost or wrong RTC, a manual date change, a network sending a bad time).

**Rule:** durations and deadlines use `CLOCK_MONOTONIC` (awake time) or `CLOCK_BOOTTIME` (including suspend);
calendar values (what the user reads, file dates) use the wall clock. Anything kept across a reboot can only be a wall
time and needs a sanity rule for jumps (the boot id plus a boot-time stamp, as the alert store does).

Scope read: `build/gui/*.c`, `build/tools/*.c|h`, `build/input`, everything under `build/rootfs-overlay/usr/local`
and `etc`, and the installed parts of `tools/telephony` and `tools/ux`.

## Following the rule

| Where | Clock |
|---|---|
| `plat_now_ms()` in the GUI, the LVGL tick, key repeat and long press, the screen timeout, jobs, media position, the in-call timer and the "call ended" auto-close | `CLOCK_MONOTONIC` |
| Call duration (`call_store.py`) | `CLOCK_BOOTTIME` at connect and end, with the boot id to discard stamps from another boot |
| Alert duplicate suppression and multi-page reassembly (`alerts.py`) | boot id and `CLOCK_BOOTTIME` within a boot, a checked calendar age across boots ([D](../telephony/D-emergency-alerts.md)) |
| `android-init-services.h` (stop deadlines, crash backoff, recovery wait) | `CLOCK_MONOTONIC` (it does not advance in suspend: waits stretch, never fire early) |
| The RIL bridge's request timeouts, `flip-radio-shutdown.c`, `flip-ims-watch.c`, `flip-camera.c`, `flip-audiod.c` | `CLOCK_MONOTONIC` |
| `rild-nitz.h` signal age and spacing; `flip-battery-guard.c` | `CLOCK_BOOTTIME` |
| `rild-nitz.h`, `flip-nitz.c` comparing the system clock with the network's | `CLOCK_REALTIME`, on purpose |
| `flip-deadman` | `/proc/uptime` |
| `flip-audio-native`, `flip-message` | `time.monotonic()` |
| `flip-suspendd`, `flip-radio-restore`, `flip-modem` loops | `sleep` / `timeout` / `flock -w` (kernel timers) |
| Alarms | a `CLOCK_REALTIME_ALARM` timerfd armed with `TFD_TIMER_ABSTIME | TFD_TIMER_CANCEL_ON_SET`, so a clock change re-evaluates instead of firing years early or late |
| Timer and stopwatch | boot time (they count through suspend) |
| Status-bar and outer clock, Details dates, Gallery captions, export file names, STK "provide local information", contact export names | the wall clock, as they should be |

## Still on the wall clock for an elapsed time

| Where | What a jump does | Change |
|---|---|---|
| `build/tools/flip-bootanim.c` (the animation's timeout) | the clock is often set during boot: a forward jump ends the animation at once; a backward jump disables the timeout | `CLOCK_MONOTONIC` |
| `build/rootfs-overlay/usr/local/bin/flip-session` (the GUI's crash-loop detection, "ran less than 30 s" from `date +%s`) | backward: a GUI that ran for hours counts as a fast failure; forward: a real crash loop is not counted | the first field of `/proc/uptime` |
| `build/tools/fbkeys.c` (a development capture tool's run time) | the tool ends early or runs long | `CLOCK_MONOTONIC` |

## Stored calendar times

- **Incoming SMS time**: stamped with the phone's clock at reception, so a text received before the clock was set is
  filed under 2010; the PDU's service-centre timestamp is what stock shows ([sms-timestamps](../messages/sms-timestamps.md)).
- **SMS and CB spool file names** (`<wall seconds>-<monotonic ms>-<n>`): consumers process names in sorted order, so
  a backward jump makes later messages sort first (processing order only; the parts of one message are written in one
  pass). Putting the monotonic value first would make the order jump-proof.
- **Alert received time, call start, draft and outgoing message times, event-log stamps**: calendar values, right to
  keep on the wall clock; they are wrong only if recorded while the clock was.

## Kernel: USB boost

The GPL `usb_boost/usb_boost.c` `update_time`/`check_timeout` use `do_gettimeofday` and an integer difference of
seconds. A backward correction during an active hold extends the hold until traffic refreshes the reference or time
catches up (each USB request updates the reference, even while its work item runs). The normal 5 s expiry was measured
on the phone; the jump case was not reproduced. The right fix is elapsed time in the kernel, not a userspace poller
([power-boot-votes](../platform/power-boot-votes.md)).

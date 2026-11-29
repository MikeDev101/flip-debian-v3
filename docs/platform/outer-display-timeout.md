# Outer display timeout

Stock behaviour traced from the decompiled stock framework (citations only), and what this port does.

## Stock
- **The timeout.** `services/smali/com/android/server/power/PowerManagerService.smali` (decompiled under
  `build/logs/smali`) has three constants: `DEFAULT_SUB_SCREEN_OFF_TIMEOUT` = 10000, `_GC` = 30000 and
  `_TMO` = 6000 (`.field` lines 48–52). When the device is covered (`mIsCovered`, `.line 2618`), the screen-off
  timeout becomes 30 s if `ro.product.device` is `Gflip6_GC`, 6 s if it is `Gflip6_TMO`, and 10 s otherwise
  (`.line 2619–2624`, smali 7036–7084). The result is then capped by the other limits (`Math.min`, `.line 2629`).
- **Opening the flip.** "Skip sub lcd sleep for timeout when the main lcd just opens" (smali 9815–9822): the
  timeout never turns the outer display off just as the main one comes on.
- **What lights the outer display.** `JoySystemUI` `com/tcl/keyguard/KeyguardSmallScreen.smali`,
  `lightUpScreen()` (smali 89–155), calls `PowerManager.wakeUp(uptime, 2, "systemui.active.subscreen")`.
  `addNotification` calls it for notifications that may show on the cover (smali 183–242). User activity and key
  presses restart the power timeout as everywhere in Android. A ringing or active call holds the screen through
  InCallUI's wake lock (AOSP behaviour; the TCL classes add nothing to this).
- **This device** is neither the GC nor the TMO build, so the timeout is **10 s**.

## Ours (build/gui/shell.c)
- **When it goes dark:** with the flip closed, the outer display goes dark 10 s after the last activity
  (`OUTER_TIMEOUT_MS`), timed with the monotonic clock, so a wall-clock change cannot shorten or extend it.
- **What counts as activity:** closing the lid, any key, and anything that calls `shell_wake_for_notice()`
  (incoming call, message, low battery, emergency alert).
- **Calls:** during a call the outer display stays lit; the 10 s count from the call's end.
- **The loop:** `main.c`'s `tick_deadline` wakes once, at the moment the outer display is due to go dark; with both
  displays dark it sleeps without a timer ([gui-wake-sources.md](gui-wake-sources.md)).
- **Test diagnostics:** the state dump has `displays: {main, outer, lid_closed}`.

Host-tested; not yet verified on the phone.

## Not covered
- Real panel timing and power draw, and whether the hall sensor reports a closed lid during a call.
- The open-lid "just opened" race: ours turns the outer display off on opening, so it cannot apply.
- Brightness: stock has no outer-display brightness override in the classes traced; ours writes a fixed 120 to
  `subbacklight`.

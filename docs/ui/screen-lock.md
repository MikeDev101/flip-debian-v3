# Phone lock (screen lock)

A PIN or password lock with stock's wrong-try waits, emergency calls from the lock, calls and alarms over it, and
stock's lock-screen notification settings. Verified on the phone (journey `screen_lock`, and the checks listed under
Tests). The stock trace is in [phone-lock.md](phone-lock.md).

- Credential backend: `flip-lock` (`tools/platform/screen-lock/`): PIN or password, PBKDF2 with a salt, the secret
  never stored; AOSP GateKeeper's wrong-try waits (`ComputeRetryTimeout`), which survive a reboot.
- Lock screen and Settings › Security › Screen lock: `build/gui/sim_lock.c` and `settings.c`.

## Stock reference (traced offline)
- Settings: TctSettings `res/xml/security_fragment.xml`: Security = Screen lock, Encrypt phone, Certificates, SIM card
  lock. "Choose screen lock" (`security_settings_picker.xml`): None, Swipe, Pattern, PIN, Password; none hidden in
  code (`ChooseLockGenericController.isScreenLockVisible` reads only `config_hide_none_security_option` and
  `config_hide_swipe_security_option`, both false) nor by the product overlay.
- Keyguard: JoySystemUI (`com.tcl.keyguard`, the same package as the SIM PIN view this phone uses). Its texts
  (default locale): `kg_pin_enter` "Enter your Lock Code", `kg_wrong_pin` "Wrong PIN", `kg_wrong_password` "Wrong
  password", `kg_too_many_failed_attempts_countdown` "Try again in %d seconds." (one: "Try again in 1 second"),
  `kg_emergency_call_label` "Emergency"; after a restart `kg_prompt_reason_restart_pin` "PIN required after device
  restarts" (an instruction line: not shown here).
- Wrong tries: AOSP `system/gatekeeper` `ComputeRetryTimeout`.
- Lengths: PIN 4-16 digits, password 4-16 printable characters with a letter (stock `LockPatternUtils`).

## One keyguard, two reasons
The phone lock is the `SCREEN_UNLOCK` purpose of `sim_lock.c`'s code flow: the same floor page of the page stack,
Emergency key, wiped buffers and code sent once on standard input as the SIM unlock screen. When both apply the SIM is
asked first (`guard_purpose`; stock shows the SIM view before the device lock). Settings' set, change and remove are
three more purposes of the same flow (current secret, new, confirm). Everything [sim-pin.md](sim-pin.md) says about a
code applies to the lock's secret: on standard input to `flip-lock check`, never in argv, an event, a log, a toast or
a setting; buffers wiped on submit, page close, Home, screen off and lid close.

## When it locks
- At start when a credential file exists (before `flip-lock status` answers), and whenever the main display went
  dark outside a call (the platform counts dark spells, so the lid, the screen timeout and the power key are one
  path).
- Not while a call rings or is in progress: an incoming call is answered and ended over the lock (stock), and the lock
  is there again when the call ends.
- An alarm ringing and an emergency alert show over the lock (stock); dismissing them returns to the lock.
- The Emergency key opens the emergency dialer (as from the SIM screen).

## The screen
| State | Title | Content | Left | Centre | Right |
|---|---|---|---|---|---|
| PIN set | Lock code | masked field, digits only | Emergency | OK | Erase / nothing |
| Password set | Lock code | masked field, starting on letters (# switches to digits, as in any text field) | Emergency | OK | Erase / nothing |
| Waiting after wrong tries | same | "Try again in N seconds." counting down ("1 second"; from `flip-lock` "wait N") | Emergency | | |

A wrong try says "Wrong PIN" / "Wrong password" once and empties the field. The unlock check is a job (0.6 s on the
phone); the field and keys wait for its answer and a second OK is ignored meanwhile. The title is stock's
`kg_pin_enter` shortened to fit the title bar. If `flip-lock status` fails, the lock stays (nothing can be typed,
Emergency works) and it is asked again every 5 s.

## Privacy while locked
Settings › Notifications: "On the lock screen" (a switch; stock's "alerting only" choice would act as "show all"
here) and "Sensitive notifications", both on by default (AOSP `lock_screen_allow_private_notifications` 1). While
locked (lid closed included), "On the lock screen" off hides notices, outer cards and counts (calls, alarms and alerts
still show); "Sensitive notifications" off shows "Messages / New message" and "Missed call" without content. A
notice's Open while locked asks for the unlock, then opens it (stock); a dark spell forgets it. No app opens over the
lock except the emergency dialer, a ringing or active call, an alarm and an alert.

## Settings
Settings › Security › Screen lock: None, PIN, Password. Each change asks for the current secret first (stock), the new
one twice (stock "Confirm your PIN"), then runs `flip-lock set`; None clears the lock after the current secret. A wrong
current secret is said ("Wrong PIN" / "Wrong password") and the page stays for another try, as stock's
`ConfirmLockPassword`; only when wrong tries impose a wait does the page close, saying how long. Swipe (any key
unlocks) and Pattern (a 3x3 grid by the navigation keys) are stock entries too and are not built.

## Tests
- Host: `tools/platform/screen-lock/test_lock_screen.py` (the ARM interface under qemu, 13 cases); captures 73,
  778-785.
- On the phone, with a synthetic PIN removed afterwards: set a PIN in Settings (credential 0600 in a 0700
  directory); the lid closed and opened locks; Messages and Contacts refused; a wrong PIN said; Emergency opened the
  emergency dialer (nothing dialled); the right PIN returned to the page that was open; locked after an interface
  restart; five wrong tries gave the countdown, a right PIN typed meanwhile was ignored and accepted after the wait;
  None removed the lock after the PIN; neither code in any log on the phone. The same with a password. The 15 s
  screen timeout locked it; a reboot 45 s into a wait locked at boot with the full 30 s wait again. A call over the
  lock (`tools/acceptance/incoming-call`: lock, "Incoming call", lock again). Notifications while locked with
  far-end texts, both settings; Open on a notice kept the lock and the PIN then opened the conversation. Journey
  `screen_lock` repeats the set, lid, wrong PIN, unlock and removal.
- Not run on the phone: an alarm over the lock.

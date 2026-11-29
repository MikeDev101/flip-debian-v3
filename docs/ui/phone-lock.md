# Phone lock: stock trace

How the stock firmware locks this phone, traced read-only from the stock images. What this system built (PIN or
password, salted PBKDF2, stock's wrong-try waits, emergency calls and alarms over the lock) is in
[screen-lock.md](screen-lock.md); it is verified on the phone.

The phone lock is **not** the SIM PIN ([sim-pin.md](sim-pin.md), [R-sim-pin-abi.md](../telephony/R-sim-pin-abi.md)):
the SIM PIN unlocks the subscriber card inside the modem (`AT+CPIN`); the phone lock gates the displays and keypad.
Both may be enabled at once and run independently.

## What stock Android does on this phone

Stock smali paths below are relative to the decompiled stock jars and APKs (`services/`, `framework/`,
`TctGcsTeleService/`, `tct-telephony-common/`, `FPMessaging/`).

- **PIN length, setup & storage**: Framework `CREDENTIAL_TYPE_PIN = 3` (`framework/smali_classes4/com/android/internal/widget/LockPatternUtils.smali:33`)
  enforces 4–16 ASCII digits (`MIN_LOCK_PASSWORD_SIZE = 4` at `LockPatternUtils.smali:78`; `MAX_PASSWORD_LENGTH = 16`
  at `framework/smali/android/app/admin/DevicePolicyManager.smali:399`; `nonNumeric` and `> 16` checks at
  `framework/smali/android/app/admin/PasswordMetrics.smali:1405-1443`). On this flip model, TCL's `TclKeyguardPINView`
  uses `ShapeCornerRectangleView` (`build/logs/takeover/JoySystemUI.apk` `res/layout/tcl_keyguard_pin_view.xml:21,57`)
  and `kg_invalid_pin_hint` is `"Type a PIN that is 4 numbers."` (`build/logs/takeover/firmware-ui/JoySystemUI-strings.xml:706`;
  contrast SIM PIN `"4 to 8 numbers"` at `:707` and MTK `"Input 4-8 digits."` at `:658`). PIN setup lives in
  `TctSettings` (`docs/audit/D-stock-apps.md:46`) via `LockSettingsService.setLockCredentialWithAuthTokenLocked`
  (`services/smali/com/android/server/locksettings/LockSettingsService.smali:5238`), storing a synthetic-password blob
  under `/data/system_de/<user>/spblob/` (`services/smali/com/android/server/locksettings/LockSettingsStorage.smali:43,1628-1642`,
  `services/smali/com/android/server/locksettings/SyntheticPasswordManager.smali:72`): **16-byte** random salt
  (`PASSWORD_SALT_LENGTH = 0x10`, `SyntheticPasswordManager.smali:30`, `SyntheticPasswordManager$PasswordData.smali:68-74`),
  `scrypt(N = 2^11, r = 3, p = 1)` (`SyntheticPasswordManager.smali:32-36`, `SyntheticPasswordManager$PasswordData.smali:50-62`),
  and enrollment via `IGateKeeperService` (`LockSettingsService.smali:1965-1970`).
- **When it locks**:
  - **Boot**: `STRONG_AUTH_REQUIRED_AFTER_BOOT = 0x1` (`framework/smali_classes4/com/android/internal/widget/LockPatternUtils$StrongAuthTracker.smali:31`,
    `JoySystemUI-strings.xml:726,1308`) requires the PIN before Home on every boot.
  - **Power / End screen-off**: `lockscreen.power_button_instantly_locks` defaults to `true` (`LockPatternUtils.smali:63,2297-2310`).
  - **Idle timeout**: screen blanks at `screen_off_timeout` (`services/smali/com/android/server/policy/PhoneWindowManager.smali:19984-19990`),
    then `Settings.Secure "lock_screen_lock_after_timeout"` (`framework/smali_classes2/android/provider/Settings$Secure.smali:565`)
    delays keyguard lock in `JoySystemUI`.
  - **Lid close**: `PhoneWindowManager.notifyLidSwitchChanged` → `applyLidSwitchState` (`PhoneWindowManager.smali:18293-18367,1354-1425`)
    folds via `mLidControlsDisplayFold` (`:1365-1385`) or reads `Settings.Global "lid_behavior"` (`:2474-2492`: `1` =
    `goToSleep`, `2` = `lockDeviceNow()`); opening wakes with `"android.policy:LID"` (`:18337-18341`) onto the keyguard.
- **Wrong attempts, lockout & reboot survival**: `LockSettingsService.verifyCredential` calls
  `IGateKeeperService.verifyChallenge` (`LockSettingsService.smali:1828,5143-5171`), served by `vendor.gatekeeper-1-0`
  and Trustonic TEE (`docs/audit/stock-services.tsv:49,69,82`; trustlets in `persist/mcRegistry` and eMMC RPMB,
  `docs/audit/H-partitions.md:15,33`). A throttled failure returns `RESPONSE_RETRY = 1` with `mTimeout` ms
  (`framework/smali_classes2/android/service/gatekeeper/GateKeeperResponse.smali:26,36`); `LockPatternUtils` caches
  `elapsedRealtime() + timeoutMs` in RAM `mLockoutDeadlines` (`LockPatternUtils.smali:125,2160-2197,4055-4083`) and
  ticks every 1000 ms (`:41`, `JoySystemUI-strings.xml:748-750`). **Survives reboot**: `mLockoutDeadlines` is volatile,
  but the GateKeeper counter/timer persists in TEE RPMB, and `reportFailedPasswordAttempt` also saves
  `mFailedPasswordAttempts` to disk (`LockPatternUtils.smali:3442-3467`,
  `services/smali/com/android/server/devicepolicy/DevicePolicyManagerService.smali:46842,46900-46909`). Device-admin
  wipe uses `FAILED_ATTEMPTS_BEFORE_WIPE_GRACE = 5` (`LockPatternUtils.smali:39`, `JoySystemUI-strings.xml:700,703`).
- **Emergency calls while locked**: Keyguard `EmergencyButton` (`JoySystemUI.apk` `res/layout/keyguard_emergency_carrier_area.xml:42`,
  softkey `"Emergency"` at `JoySystemUI-strings.xml:695,799`) launches `EmergencyDialerGC`
  (`TctGcsTeleService/smali/com/android/phone/EmergencyDialerGC.smali:17,35`). `placeCall()` (`:1027-1183`) checks
  `EccShortcutAdapter`/`ShortcutViewUtils` (`:1061,1082`) and `TelephonyManager.isEmergencyNumber` (`:1114`); non-ECC
  numbers raise `BAD_EMERGENCY_NUMBER_DIALOG` (`:21,1160`), while matches dial with `IS_USER_INTENT_EMERGENCY_CALL=true`
  (`:1235-1280`). Allowed numbers (`tct-telephony-common/smali/com/tct/internal/telephony/emergency/TctEmergencyNumberTracker.smali:111-250`,
  `docs/telephony/M-emergency-routing-audit.md:19-25,101-120`, `tools/telephony/emergency/ecc.h:49-52`):
  3GPP defaults (`112`, `911` always; `000`, `08`, `110`, `118`, `119`, `999` without SIM,
  `build/android-rt/vendor/etc/ecc_list.xml:4-6`) united with PLMN/carrier/SIM/network additions (`ril.ecclist`, URC
  **1052**, SIM `EF_ECC`, `+CEN1`/`+CEN2`: US `310`/`311` `*911`, `#911` at `ecc_list.xml:33-36`; Verizon `OP12`
  `*911`, `#911`, `922`, `*272911` at `build/android-rt/vendor/etc/ecc_list_OP12.xml:29-32`), routed
  via RIL **151** with `routing = 0` (`docs/telephony/J-emergency-dial-abi.md:9-15`). `933` is **not** an emergency
  number (`docs/telephony/J-emergency-dial-abi.md:23-26`).
- **Outer display, calls, alarms & notifications while locked**: Outer 128×128 `KeyguardSmallScreenView`
  (`JoySystemUI.apk` `res/layout/keyguard_small_screen_view.xml:2-105`) shows clock, date, status bar
  (`res/layout/keyguard_small_status_bar_view.xml:2-59`), notification count (`SecondaryScreenNotificationNumberView`,
  `res/layout/keyguard_small_notification_view.xml:19`), and call/alarm/notice cards
  (`res/layout/keyguard_small_phone_view.xml:3`, `res/layout/keyguard_small_alarm_view.xml:3`,
  `res/layout/keyguard_small_notification.xml:2`). Incoming calls and firing alarms occlude the keyguard via
  `IKeyguardService.setOccluded(true, ...)` (`framework/smali_classes3/com/android/internal/policy/IKeyguardService.smali:163`,
  `PhoneWindowManager.smali:409,18429`): answer/decline/silence and snooze/dismiss work without the PIN, then the
  keyguard returns. Lock-screen notifications are controlled by `Settings.Secure "lock_screen_show_notifications"` and
  `"lock_screen_allow_private_notifications"` (`Settings$Secure.smali:546,577`); `FPMessaging/` smali has no separate
  lock-screen preview toggle.
- **Forgotten PIN recovery**: Stock has no PIN bypass or reset prompt; recovery is a full `userdata` wipe from stock
  recovery (`Wipe data / factory reset`). Stock supports FRP on partition `frp` (`ro.frp.pst`,
  `services/smali/com/android/server/PersistentDataBlockService.smali:29,120`, `LockPatternUtils.smali:43,109`);
  `dump/frp.img` is empty on the reference unit (`docs/audit/H-partitions.md:24`).

## Not traced

- **Stock `JoySystemUI` DEX, `TctSettings` & `MtkSettingsProvider` code**: Only `JoySystemUI` XML/resources (`build/logs/takeover/`) are extracted; `KeyguardViewMediator`, `KeyguardUpdateMonitor`, `PasswordTextView`, `TclKeyguardPINView`, `TctSettings` PIN setup rules, and this model's default `lock_screen_lock_after_timeout` / `lid_behavior` values are not decompiled (`docs/audit/D-stock-apps.md:46-48`).
- **GateKeeper TEE timeout curve**: `vendor.gatekeeper-1-0` and Trustonic trustlets (`docs/audit/stock-services.tsv:49,69,82`, `docs/audit/H-partitions.md:15`) are not decompiled; stock's exact retry-timeout table is not verified from firmware.

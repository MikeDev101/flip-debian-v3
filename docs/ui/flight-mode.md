# Airplane mode

Settings › Network › Airplane mode turns the cellular radio, Wi-Fi and Bluetooth off and brings them back as they
were, as stock does; emergency numbers still dial. Verified on the phone; the emergency path is host-tested only
(against a fake RIL). Internal names keep "flight" (`flip-flight`, `/etc/flip/flight_mode`). Implementation, tests
and limits: [tools/platform/flight-mode/README.md](../../tools/platform/flight-mode/README.md).

Stock smali paths below are relative to the decompiled stock jars and APKs (`docs/audit/J-framework-ril-duties.md:5`).

## Stock

- **Global setting & broadcast**: `ConnectivityService.setAirplaneMode(boolean)` writes `Settings.Global`
  `"airplane_mode_on"` (`1`/`0`) and broadcasts `android.intent.action.AIRPLANE_MODE` with boolean extra `"state"`
  (`services/smali/com/android/server/ConnectivityService.smali:25339-25385`).
- **Radio-list defaults (stock image, read with `aapt`)**:
  `MtkSettingsProvider.apk` `def_airplane_mode_radios` = `"cell,bluetooth,wifi,nfc,wimax"`,
  `airplane_mode_toggleable_radios` = `"bluetooth,wifi,nfc"`, `def_airplane_mode_on` = false. Callers treat a null
  `"airplane_mode_radios"` as containing `"cell"` (`TctGcsTeleService/smali/com/android/phone/PhoneGlobals.smali:1357-1395`)
  and `"bluetooth"` (`services/smali/com/android/server/BluetoothManagerService.smali:665-683`). Power-menu code
  for `"airplane"` exists (`services/smali/com/android/server/policy/LegacyGlobalActions.smali:23,280`), but
  `framework-res.apk` `config_globalActionsList` = emergency, lockdown, power, restart, logout, bugreport (watch:
  power, restart), and the product overlay `framework-res-overlay.apk` does not override it: **no airplane item in
  the hold-End menu**.
- **Phone app & `RadioManager`**: `PhoneGlobals$PhoneAppBroadcastReceiver` (`TctGcsTeleService/smali/com/android/phone/PhoneGlobals$PhoneAppBroadcastReceiver.smali:52-90`)
  calls `maybeTurnCellOff` → `setRadioPowerOff` / `setRadioPowerOn`, writing `"cell_on"` (`2` off / `1` on),
  `"enable_cellular_on_boot"` (`0`/`1`), and `persist.radio.airplane_mode_on`, then calling
  `TctTelephonyManagerExt.setRadioPower` (`PhoneGlobals.smali:1543-1623,1814-1933`,
  `TctGcsTeleService/smali/com/android/phone/tctx/TctTelephonyManagerExt.smali:20-120`).
  `RadioManager.notifyAirplaneModeChange` (`mediatek-telephony-common/smali/com/mediatek/internal/telephony/RadioManager.smali:4690-5007`)
  sends `setVendorSetting(8, "1"/"0")` (`ImsService/smali/vendor/mediatek/hardware/mtkradioex/V2_0/VendorSetting.smali:25`),
  which writes `persist.vendor.radio.airplane.mode.on` = `"true"` or `"false"` in `MtkRadioExImpl::setVendorSetting`
  (`build/android-rt/vendor/lib/librilfusion.so` `0x4e230..0x4e25a`). Because `ro.vendor.mtk_flight_mode_power_off_md`
  is unset (`RadioManager.smali:285-334,1517-1654`, `build/android-rt/android-props.defaults`,
  `docs/audit/L-property-diff.md:3`) and `optr` is neither `OP01` nor `OP09`, stock keeps the modem booted and
  switches RF via `Phone.setRadioPower(power,false,false,false)` (`RadioManager.smali:4881-4945,7148`), not `AT+EPOF`.
- **`ServiceStateTracker` & `PhoneSwitcher`**: `MtkServiceStateTracker.setPowerStateToDesired` delays 3 s
  (`ACTION_RADIO_OFF`) when `mPowerOffDelayNeed && mImsRegistrationOnOff`, hangs up ringing/background/foreground
  CS and IMS calls, tears down data (`cleanUpAllConnections("radioTurnedOff")`, up to 30 s), and sends
  `setRadioPower(false)` (`mediatek-telephony-common/smali/com/mediatek/internal/telephony/MtkServiceStateTracker.smali:9271-9349,10146-10171,15367-15611`,
  `telephony-common/smali/com/android/internal/telephony/ServiceStateTracker.smali:15147-15355,18059-18145`).
  `PhoneSwitcher` and `MtkPhoneSwitcher` have **no** `airplane_mode_on` handler — only `EmergencyOverrideRequest`
  (`telephony-common/smali/com/android/internal/telephony/PhoneSwitcher.smali:2021-2146`,
  `mediatek-telephony-common/smali/com/mediatek/internal/telephony/MtkPhoneSwitcher.smali:1434-1472`).
- **`RIL_REQUEST_RADIO_POWER`, `AT+EFUN` / `AT+CFUN` & boot gate**: `RadioImpl::setRadioPower`
  (`librilfusion.so` `0x46300..0x4633e`) and `setRadioPower_1_5` (`0x4d900..0x4d952`) dispatch RIL **23**
  (`RFX_MSG_REQUEST_RADIO_POWER` / `56515`, `docs/audit/ril-request-map.json:92-95`) with **`int[3] = {on, forEcc, preEcc}`**
  (12 B). `RtcRadioController::requestRadioPower` (`build/android-rt/vendor/lib/libmtk-ril.so` `0x24ddec..0x24de62`)
  reads all 3 ints unconditionally, runs internal `56523` (`COMMAND_BEFORE_RADIO_POWER`), and
  `RmcRadioRequestHandler::requestRadioPower` (`0x24c1e8..0x24c37c`, `docs/telephony/stock-ril-at-extract.txt:77-81`)
  sends **`AT+EFUN=<sim_mode>`** (`AT+EFUN=1`) or **`AT+EFUN=0`**, keeping the SIM powered
  (`docs/telephony/Q-ril-first-boot-order.md:32`). `AT+CFUN` is queried (`AT+CFUN?`) only, never sent to toggle RF
  (`docs/telephony/stock-radio-sequence.md:9`). At boot and on every SIM-state change, `bootupSetRadioPower`
  (`libmtk-ril.so` `0x24c590..0x24c5f0`) reads `persist.vendor.radio.airplane.mode.on` with the default `"false"`
  (`rfx_property_get` @0x24c5cc, both literals resolved) and powers RF **only if the value is exactly `"false"`**
  (`memcmp(…, "false", 6)` @0x24c5d6) and the device is not under CryptKeeper; any other value, `"true"` included,
  leaves RF off. An **unset** property therefore counts as `"false"` (RF on). (`Q-ril-first-boot-order.md` finding 5
  says "unless … is `true`": the effect for `true` is the same, but the rule is "exactly false".)
- **Bluetooth & Wi-Fi**: `BluetoothAirplaneModeListener`
  keeps BT on (`bluetooth_on=2`) if A2DP or a Hearing Aid is connected; otherwise `BluetoothManagerService` stores
  `bluetooth_on=2` (if BT was on) and disables BT (`services/smali/com/android/server/BluetoothAirplaneModeListener.smali:68-158,194-244`,
  `BluetoothAirplaneModeListener$AirplaneModeHelper.smali:178-207`, `BluetoothManagerService.smali:8315-8518`).
  Re-enabling BT in airplane mode is allowed and writes `bluetooth_on=1`; manual off writes `0`; exit restores BT
  iff `bluetooth_on != 0` (`BluetoothManagerService.smali:2405,3373-3426,6014-6025,6899-7095`). `RadioManager.smali:4801-4806,6058-6108`
  and `ImsService/smali/com/mediatek/wfo/impl/WifiPdnHandler.smali:1789,5970-6001` confirm Wi-Fi turns off on entry
  and can be re-enabled by the user while `mAirplaneMode` stays true. The exit rules are in the stock image's
  flattened Wi-Fi APEX (`/system/apex/com.android.wifi/javalib/service-wifi.jar`, `WifiSettingsStore`, decompiled
  privately): one persisted state, 0 off, 1 on, 2 turned on in airplane mode, 3 on before it
  (`handleAirplaneModeToggled`: entering turns 1 into 3, leaving turns 2 or 3 into 1; `handleWifiToggled`: on = 2 in
  airplane mode, else 1; off = 0; `isWifiToggleEnabled`: in airplane mode only 2). So Wi-Fi turned on and back off
  during airplane mode **stays off** afterwards, exactly like Bluetooth.
- **Emergency calls, callbacks, SAR, SMS/MMS, alarms**: Entering airplane mode during an emergency call is
  refused and reverted (`PhoneGlobals.smali:1562-1598`, `RadioManager.smali:6702-6762`). Dialing an emergency
  number in airplane mode sets `"airplane_mode_on"=0`, broadcasts `AIRPLANE_MODE=false`, calls
  `setRadioPower(true, forEcc=true, isSelected=true, false)` (`TctGcsTeleService/smali/com/android/services/telephony/RadioOnHelper.smali:59-157`,
  `TelephonyConnectionService.smali:7480-7542`, `ImsService/smali/com/mediatek/ims/ImsCallSessionProxy.smali:8666-8715`),
  and dials via RIL **151** (`docs/telephony/J-emergency-dial-abi.md:9-18`). Entering during ECBM/SCBM prompts to
  exit callback mode (`docs/telephony/J-emergency-dial-abi.md:63`, `docs/telephony/N-sms-callback-mode.md:30-31`).
  SAR clears cell bit `0x01` (`com/tct/reducesar/CommonSarReceiver.smali:1444-1475,1752-1785`,
  `docs/telephony/F-sar.md:12-15`). Messaging blocks compose send without VoWiFi and retries MMS on exit
  (`FPMessaging/smali/com/android/mms/ui/ComposeMessageActivity.smali:19055,25535-25542`,
  `transaction/MmsSystemEventReceiver.smali:421-446`). `services/smali/com/android/server/AlarmManagerService.smali`
  never references `airplane_mode_on` (alarms unaffected).
- **Label and place**: `TctSettings.apk` has the strings `"Airplane mode"` and `"Airplane mode is on"` and no "Flight
  mode" string; the keypad layout `res/xml/tct_network_and_internet.xml` puts `airplane_mode` **first** (order -100,
  `com.tct.network.AirplaneModePicker`), before Wi-Fi and Bluetooth.
- **Status-bar icon**: `JoySystemUI.apk` `stat_sys_airplane_mode.xml` insets `ic_qs_airplane.xml`, a 24x24 vector
  (one path).
- **IMS deregistration**: nothing in the stock airplane path sends `deregisterIms`; the RIL's own `56523` runs inside
  RIL 23. No RIL 2082 before RF off (2082 belongs to the shutdown sequence).
- **Calls before RF off**: `MtkServiceStateTracker.hangupAndPowerOff` (`smali:9271-9321`) hangs up the ringing,
  background and foreground calls, CS and IMS.

Images read offline: `stock/system/system.img` with `debugfs`, the product partition from `dump/super.img`,
`aapt dump xmltree|resources`; nothing copied but names, values and call order.

## Ours

- **One saved choice, written first**: `/etc/flip/flight_mode` (1/0), as stock writes `airplane_mode_on` before
  anything moves. Writers: Settings, `flip-flight on|off`, and the radio adapter on an emergency dial. Every writer
  then runs `flip-flight apply`, which reads the choice under a lock, so the last writer wins and a cut-short apply
  is finished by the next one (boot, retry, toggle). A radio that cannot be switched leaves the choice as it is and is
  reported ("Could not turn off" / "Could not turn on"); only a refusal puts the choice back: an emergency call in
  progress (stock PhoneGlobals), or a callback mode the user does not leave.
- **Radio adapter** (`build/tools/rild-flight.h`): owns the vendor property `persist.vendor.radio.airplane.mode.on`
  (stock writes it in the RIL process) and mirrors the saved choice into it **before the vendor library starts**, so
  modem resets, adapter restarts and reboots keep RF off (`boot_radio` sends RIL 23 `{0,0,0}` instead of `{1,0,0}`).
  It refuses ordinary calls, texts, data, service codes and raw power-on from the moment airplane mode is saved or
  requested until RF is confirmed on again. `AT+FLIPRADIO?` answers `+FLIPRADIO: <rf>,<airplane>,<blocker>`;
  `AT+FLIPRADIO=0` hangs up any call with one RIL 2019 (HANGUP_ALL, as stock's `hangupAndPowerOff`), then sends
  RIL 23 `{0,0,0}`; `=0,1` leaves a callback mode first.
- **Emergency calls**: the adapter itself leaves airplane mode between the exact emergency classification and
  request 151 (choice off, property false, RIL 23 `{1,1,1}`), always attempts the dial, then runs `flip-flight
  apply` to bring Wi-Fi and Bluetooth back.
- **Wi-Fi and Bluetooth**, kept by `flip-wifi` and `flip-bt` themselves with stock's states:
  `/etc/flip/autostart-{wifi,bt}` (on, also when turned on during airplane mode) and
  `/etc/flip/airplane-resume-{wifi,bt}` (on before airplane mode). Entering pauses each radio that is on; leaving
  resumes it if either file exists. Turned on and off again during airplane mode, a radio stays off afterwards.
- **Boot**: the modem always starts (SIM and emergency list ready); in airplane mode Wi-Fi and Bluetooth start only
  if turned on there.
- **Interface**: "Airplane mode" is the first row of Settings › Network (the shared switch row with stock's icon);
  "Updating" while `flip-flight apply` runs; in a callback mode it asks "Exit callback mode?" first. The status bar
  shows stock's plane icon (rasterised to 12x12 by `tools/platform/flight-mode/airplane_icon.py`) and hides the
  signal bars and "No service" unless the radio is still registered. The dialler refuses ordinary numbers, codes and
  voicemail ("Airplane mode is on"); emergency numbers dial. Messages refuses Send and keeps the text. As stock, there
  is no airplane item in the Power menu.
- `flip-ims` is unchanged: its re-attach `AT+EFUN=1` is refused by the adapter in airplane mode.

Not covered: whether the modem registers in time for request 151 after `{1,1,1}` is not measured (the dial is never
withheld); stock keeps Bluetooth on when an A2DP sink or hearing aid is connected, and this system has no Bluetooth
audio profile yet for that rule to act on.

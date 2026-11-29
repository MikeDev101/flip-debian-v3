# L. Stock properties vs our runtime (`build/android-rt/android-props.defaults`)

Stock: every `build.prop`/`prop.default` in system, system_ext, product, vendor, odm (dump/super.img) = 667 keys.
Ours: 549. Missing 119, different 2. Most missing keys are Android runtime/build metadata (dalvik, dexopt,
fingerprints, adb/secure) and do not matter on Debian. These do:

| Key | Stock | Who reads it | Action |
|---|---|---|---|
| `ro.vendor.battery.dischargeVol` | **3200** | TCL BatteryService (low-voltage shutdown) | flip-battery-guard: use 3200 mV (not the 3400 fallback); read the property like stock |
| `persist.vendor.disab2G` | 3 | libmtk-ril `isDisable2G` (with optr) | add |
| `persist.vendor.pco5.radio.ctrl` | 0 | Verizon PCO handling (OP12ImsPco / RIL) | add |
| `persist.vendor.vzw_device_type` | 0 | vendor RIL/IMS (the OP12 carrier pack overrides with 3) | add as base value |
| `def.ecc.apn.type` | 1 | emergency APN type (data RIL) | add |
| `ro.vendor.tct.custom.testsim.sbpid` | 0 | TCL SBP for test SIMs (ccci path) | add |
| `ro.vendor.mtk_telephony_add_on_policy` | 0 | MTK telephony add-on policy | add |
| `persist.vendor.mtk.vilte.enable` | 1 | IMS video | keep gated off until video calling is implemented (deliberate) |
| `ro.vendor.have_aee_feature` | 1 | crash-dump (AEE) clients | leave unset: no AEE daemon on Debian, avoid clients waiting on it |
| `ro.com.android.dataroaming` | **true** | framework default for data roaming | stock's default is on (US domestic roaming partners); this port defaults Data roaming to off |
| `ro.config.ringtone` / `ro.config.alarm_alert` / `ro.config.notification_sound` | Fresh.ogg / **Ahead.ogg** | default tones | GUI defaults should match (ours: Alarm_Classic.ogg) |
| `ro.config.ring_vol_default` / `media_vol_default` | 11 / 11 | default volumes | audio defaults |
| `ro.default_ring_vibrate` | true | vibrate when ringing | settings default |
| `persist.sys.timezone` | America/New_York | default zone before NITZ | first-boot default |
| `ro.usa_child_rule`, `ro.vzw.alertoncall.func`, `ro.tmo.operator.common.func`, `ro.operator.*` | TCL feature flags | TCL apps | note only |

Different: `ro.build.sw_version` (UPEJ vs vPEJ, ours intentional), `ro.config.alarm_alert` (above).
Re-run: extract the prop files with debugfs (see this commit's message) and diff against android-props.defaults.

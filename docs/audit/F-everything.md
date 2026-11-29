# F: Stock data per subsystem

The working method for every subsystem:
1. Find the stock implementation or data; never guess (decompile the stock app or HAL, read its config). Tools: stock
   jars and apks to smali with apktool (about 34k classes) swept with grep; ARM libraries with capstone
   (`tools/telephony/strrefs.py`); the modem with the MDDB symbol database; dex methods with androguard.
2. Extract the general rule or data table behind the one case in front of us.
3. Apply it to every variant: all carriers, countries, languages, accessories and phone states.
4. Check what is already built against it.
5. Prove it with a sweep test over every variant, plus the unknown or fallback case.

## What this phone has

From the stock factory test list (`test_case_config_gflip6_na_om.xml`, 4058G): main and outer LCD, keypad, LCD and
keypad backlights, main camera, **hall sensor**, receiver, speaker, ringtone, **two microphones** (top and bottom
loopbacks), vibrator, **microSD card**, USB, charger, headset, **barometer**, **HAC (hearing-aid compatibility)**, SIM,
battery temperature, Bluetooth, Wi-Fi, GPS. There is **no FM test** (and no FM app). Other variants (vzw, att, tmo,
dish, tf, uscc, can, gc, ckt) have their own lists. `/sys/class/leds` has lcd-backlight, button-backlight,
subbacklight and vibrator only: no notification LED.

## Stock data by subsystem

| Subsystem | Stock data |
|---|---|
| **Audio routing and tuning** | `/vendor/etc/audio_param/` (98 files: microphone info, headphone impedance, playback ACF/HCF/DRC, analog volume gains per device), `audio_device.xml`, `aurisys_config.xml` and `aurisys_param/Speech_AudioParam.xml` (call AEC and noise reduction per band and device, dual microphone); loaded by the stock audio HAL ([stock-audio-debian](../telephony/stock-audio-debian.md)) |
| **Volume curves** | `audio_policy_volumes.xml`, `default_volume_tables.xml`, `audio_policy_engine_*_volumes.xml` (curves per stream and device: voice call, ring, alarm, media, notification; earpiece, speaker, headset, Bluetooth) |
| **Hearing aids (HAC)** | the factory HAC test, `hearing_aid_audio_policy_configuration.xml`, HAC speech parameters (`HACSetting`, [stock-audio-debian](../telephony/stock-audio-debian.md)) |
| **Audio effects and codecs** | `audio_effects.xml`, `media_codecs*.xml`, `mtk_omx_core.cfg`, `media_profiles_V1_0.xml` |
| **Sounds** | `/product/media/audio/{ringtones (15), notifications, alarms, ui, cb_ring, switch_on_off}`, boot and shutdown audio; `cb_ring` is the emergency alert tone |
| **Power scenarios** | `power_app_cfg.xml`, `powercontable.xml`, `powerscntbl.xml` (MTK power HAL boost and limit tables), `fstb.cfg` |
| **Thermal** | `/vendor/etc/.tp/` and `thermal_manager` ([thermal-charging](../platform/thermal-charging.md)) |
| **Lights and vibrator** | the lights HAL drives `/sys/class/leds/{red,green,blue}` (hardware blink) where a model has them, `lcd-backlight`, `subbacklight` (outer), `button-backlight`, `keyboard-backlight`; the vibrator HAL uses `/sys/class/leds/vibrator` (with a `timed_output` fallback) |
| **Display** | `ams_aal_config.xml` (AAL: content-adaptive backlight), `resolution_tuner_app_list.xml` |
| **Input and text** | `Generic.kl`, `Generic.kcm`, `qwerty*.kcm` (keys to characters and symbols); Kika IME (`KikaIME_TF`) dictionaries per language |
| **Fonts and scripts** | `fonts.xml` (fallback chain: Latin, Cyrillic, Greek, CJK, Arabic, Hebrew, Thai, Devanagari, emoji), ICU, hyphenation data |
| **Locale and time** | ICU; time and zone from NITZ |
| **Wi-Fi** | `wpa_supplicant.conf` and overlays, `WIFI_RAM_CODE`, `WMT_SOC.cfg`; Android sets the regulatory country from the MCC |
| **Bluetooth** | `bt_stack.conf`, `mtk_bt_stack.conf`, `bt_did.conf` (device id), `mtk_bt_fw.conf`, `BT_FW.cfg` |
| **GNSS** | `MNL_Config.xml`, `gnss/agps_profiles_conf2.xml` and `gnss/carrier` (A-GPS SUPL server per carrier), `slp_conf`, `gps_debug.conf` ([E](../telephony/E-gnss-e911.md)) |
| **Emergency** | `ecc_list*.xml`, `vendor-apns-conf.xml` (SOS APNs), `special_pws_channel.xml` (public-warning channels), `cb_ring` ([E-carrier-data](E-carrier-data.md)) |
| **Storage** | `fstab.mt6739` (mount options, microSD), `fstab.enableswap`, `mke2fs.conf` |
| **Sensors** | barometer (factory test), hall sensor |
| **USB** | `usb_audio_policy_configuration.xml` |
| **Factory and diagnostics** | `factory.ini`, `mmitest_config.xml`, `test_case_config_*` (per-variant tests), `Conf_MultipleTest.ini`, `test_sensor_0.ini` |
| **Carrier and telephony** | [E-carrier-data](E-carrier-data.md) |

# I: Android system-service duties: every service a phone relies on, and this port's equivalent

Source: the stock `services.jar` SystemServer start phases (177 `Start*`/`Make*Ready` tags) and `mediatek-services.jar`
(MtkAlarmManagerService, MtkStorageManagerService, PowerHalManager, MtkPplManager, display implementation,
AnrManager). App-platform services (accounts, packages, wallpaper, autofill, TV, Wear, VR, printing...) do not apply.
How far each area is proven: [FEATURES.md](../FEATURES.md).

| Service | Duty a phone needs | This port |
|---|---|---|
| **AlarmManager** (+MtkAlarmManager: power-off alarm) | timers that wake from suspend (RTC alarm), power-off alarm boot | the clock's alarm timer (`CLOCK_REALTIME_ALARM`) and the kernel's power-on alarm ([power-off-charging](../platform/power-off-charging.md)); wake from suspend not proven |
| **PowerManager** | screen and keypad-backlight timeouts, wake locks, lid → screen, user activity | the GUI's timeouts; flip-suspendd ([wakeups](../platform/wakeups.md)) |
| **BatteryService / health** | critical-level and over-temperature **shutdown**, charging state, low-battery warning | flip-battery-guard and the GUI's warnings ([thermal-charging](../platform/thermal-charging.md)) |
| **InputManagerService** | key layouts, key repeat, long press, **lid switch** | the GUI (evdev) |
| **GestureLauncher** | double press of power → camera, emergency gesture | not built |
| **LightsService / Vibrator** | backlights, keypad light, LED, vibration patterns | the GUI's sysfs writes; this phone has no notification LED |
| **DisplayManager / ColorDisplay / UiMode / Twilight** | brightness, night light, dark mode by time | brightness and light/dark appearance; no night light |
| **StatusBar / Notification / SystemUI** | status icons, notifications, do not disturb | the GUI's status bar, heads-ups and notification centre |
| **TelephonyRegistry / Telecom / Mms / Rtt / EmergencyAffordance** | registration and signal fan-out, call arbitration and audio, MMS, RTT, emergency affordance | the RIL bridge, the GUI and the MMS stack; no RTT |
| **ConnectivityService + NetworkStack** | Wi-Fi vs cellular, DHCP, **captive portal**, IPv6 provisioning, DNS, validation, fallback | `data_connection`, flip-mobiled and flip-wifi ([L](../telephony/L-mobile-data.md)); no captive-portal detection or network validation |
| **NetworkPolicy / NetworkStats** | **data roaming off by default**, metering, data limits, usage stats | roaming off by default; no metering or usage limits |
| **Tethering / NsdService / IpSec / Ethernet** | hotspot, mDNS, IPsec, USB Ethernet | hotspot (host-tested) |
| **NetworkTimeUpdate / TimeDetector / TimeZoneDetector** | NTP and NITZ time, automatic time zone | flip-nitz (NITZ, SNTP over Wi-Fi, zone from the serving country) |
| **CountryDetector** | the current country (network or location) → Wi-Fi regulatory domain, number formatting, emergency | the serving country for the zone and number formatting; no Wi-Fi regulatory domain |
| **LocationManager** | GNSS fixes for apps and E911 | GNSS sessions only; no fix yet ([E](../telephony/E-gnss-e911.md)) |
| **SensorService** | barometer, hall | hall through the GUI |
| **StorageManager (+Mtk) / DeviceStorageMonitor / DiskStats** | **microSD mount**, fsck, **fstrim maintenance**, low-storage warning | microSD in Files and Music; no fstrim maintenance |
| **UsbService** | charge-only by default, MTP and RNDIS modes, debug gating | RNDIS and ACM always on ([SECURITY.md](../SECURITY.md)) |
| **BluetoothService** | Bluetooth on and off, pairing, profiles | BlueZ with the stock chip setup; no audio profiles yet |
| **CameraServiceProxy** | camera access | the camera session owner ([camera](../platform/camera.md)) |
| **LockSettings / Trust / OemLock / PersistentDataBlock** | PIN lock, FRP | the phone lock (PIN or password); no FRP |
| **RecoverySystem / SystemUpdate / Rollback / Fota (TCL)** | updates with rollback | boot counter, golden root and rescue ([golden-promotion](../platform/golden-promotion.md)) |
| **DropBox / native-crash observer / Bugreport / ANR (Mtk)** | crash and hang logs | bounded logs ([logs-and-exposure](../platform/logs-and-exposure.md)); no crash collection |
| **JobScheduler** | idle maintenance (fstrim, log rotation, database vacuum) | each log is bounded by its writer; no idle-maintenance scheduler |
| **MtkPplManager** | MediaTek "phone privacy protection" (anti-theft lock) | not applicable |
| **VoiceWakeupBridge (Mtk)** | voice wake | not applicable |

# Date & time

Settings › System › Date & time, as stock's keypad page. Verified on the phone (journey `settings` changes the time
format; network time and the SNTP fallback were checked on the phone with `flip-nitz`). Backend details:
[tools/telephony/nitz/README.md](../../tools/telephony/nitz/README.md).

## Stock (TctSettings, decompiled privately; citations only)

The keypad Settings reach AOSP `DateTimeSettings` (`date_time_prefs.xml`) through "Phone settings". Its rows, in
order:

1. Automatic date & time (an On/Off page), `Settings.Global` `auto_time`, default 1;
2. Set date and 3. Set time, enabled only with automatic time off (`DatePreferenceController` offers 2007 to 2037);
4. Use network-provided time zone, `auto_time_zone`, default 1;
5. Select time zone: one flat list of 91 zones sorted by offset (not region, then zone), enabled only with automatic
   zone off;
6. Time format (12 hours / 24 hours), `time_12_24`.

Turning a switch on re-runs the detectors with the latest network suggestion
(`TimeDetectorStrategyImpl.handleAutoTimeDetectionChanged`,
`TimeZoneDetectorStrategyImpl.handleAutoTimeZoneDetectionChanged`). Neither "Use locale default" nor an NTP server
row is on the keypad page: NTP is hidden by `def_settings_hide_ntp_server` = true, which the product overlay does not
override (it shows only for four Mexican carrier IDs).

TCL's `TctDateTimeSettings` (with `AutoTimePreferenceController` / `TctAutoTimeFragment`,
`AutoTimeZonePreferenceController`, `DatePreferenceController` / `NewDatePickerView`, `TimePreferenceController` /
`NewTimePickerView` / `TimeSetPickerActivity`, `TimeZonePreferenceController` with a region-then-zone picker,
`AutoTimeFormatPreferenceController` "Use locale default" (`auto_24hour`), `TimeFormatPreferenceController` and
`NTPPreferenceController` with `ntp_server_list` and `ro.system.ntp.server`, default `pool.ntp.org`) is reached only
from the AOSP System dashboard, not from the keypad Settings. The setup wizard has its own copy
(`com/tct/datatime/SetupWizardDateTimeSettings`).

## Ours

`build/gui/settings.c`, section `DATETIME`, in stock's order on the shared rows:

| Row | Does |
|---|---|
| Automatic date & time | switch, `/etc/flip/auto_time` (missing or unreadable = on, as stock); turned on, it applies the last network time at once (`flip-nitz --apply --replay`) |
| Set date | three columns (month, day, year 2007-2037, days per month and leap years); only with automatic time off |
| Set time | only with automatic time off |
| Automatic time zone | switch, `/etc/flip/auto_time_zone` (missing = on); turned on, it applies the last network zone at once |
| Select time zone | the zones sorted by offset, as stock, the chosen one marked; only with automatic zone off |
| Use 24-hour format | 12- or 24-hour time across the interface |

- A manual date or time goes to `flip-nitz --set-time`: the hardware clock is written and read back first; a refused
  write, an unreadable clock or a readback that disagrees changes nothing ("Date not set", "Time not set"; "Time zone not set" for a zone); then the system clock is
  set, and if that is refused the hardware clock is given the system time back. The two clocks never disagree
  silently.
- A zone goes to `flip-nitz --set-zone`, written atomically like the network path (`/etc/localtime` and
  `/etc/timezone`); the interface re-reads it through its `/etc/localtime` watch.
- Network time: the carrier's time signal first; over Wi-Fi, SNTP to `pool.ntp.org` (stock's default) only when
  telephony has given no time in the last 24 hours, and only with Automatic date & time on.
- Wall-clock timers (alarms, the minute tick) re-arm on a clock change (`TFD_TIMER_CANCEL_ON_SET`).

## Tests and captures

- `tools/telephony/nitz`: `test_nitz.c` (manual date validation incl. leap days and range, switch defaults, the last
  signal), `test_rtc.c` (a manual set against a fake RTC and a fake system clock: order, failed write, readback
  mismatch, an unreadable or missing device, the system clock refused), `tool-test.sh` (both switches, replay,
  manual zone and time refusals, DST), `test_sntp.c`, `test_sntp_tool.py`.
- On the phone: journey `settings` (Use 24-hour format changed and put back, the store checked); network time and
  SNTP with `flip-nitz` (a clock set ten minutes back corrected from SNTP in airplane mode with Wi-Fi on).
- Captures 49 and 520-530: the page (automatic and manual), Set date, Set time, the zones, a refused set; light
  and dark.

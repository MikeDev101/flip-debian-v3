# Network time and time zone (NITZ)

`flip-nitz` is a small helper (22 KB dynamic, 563 KB static)
that turns the RIL's NITZ string and the network country into the clock and zone, following the stock
Android 11 `NitzStateMachineImpl` / `TimeZoneSuggesterImpl`. It runs only when a signal arrives; nothing resident.

## Stock source (libmtk-ril)
- The RIL enables `AT+CTZR=3` itself; `+CTZEU:` (or legacy `+CTZE:`/`+CIEV: 9`) → `RmcNetworkUrcHandler::handleNitzTzReceived`
  → **RIL URC 1008** `NITZ_TIME_RECEIVED`, one string: `yy/mm/dd,hh:mm:ss(+|-)tz,dst` (UTC; tz in quarter hours;
  dst in hours).
- When the network sends a zone but no time, the RIL fills the time from **its own system clock**; such a signal
  never moves the clock by more than the threshold, so it is harmless.

## Rules implemented (stock order)
1. Parse; reject malformed, before 2025, or yy ≥ 70 (unset modem clock).
2. Zone, with country (MCC → ISO from the stock `MccTable`, 241 entries, `gen-mcc.py`):
   first zone of that country (tz database `zone1970.tab` order) whose offset **and DST flag** match at that time
   (so −7 h in July is Los Angeles with DST, Phoenix without).
3. "Bogus" signal (UTC, no DST, in a country not on UTC): ignore its time and offset; country-only rule.
4. Country only (no NITZ, as on many MVNOs): set the zone only if every zone of the country has the same offset
   now (IL, GB, IN: yes; US, CA: no → keep the current zone).
5. No country (test network): first zone anywhere that matches.
6. Clock: NITZ time + age since receipt; set only if it differs from the system clock by more than 2 s
   (stock threshold). Signals older than 1 h are refused.

## In the radio adapter (`build/tools/rild-nitz.h`)

- flip-rild handles URC 1008 (validated character set and length, through the helper's own parser `nitz_parse.h`)
  and spawns `flip-nitz --apply --mcc <MCC> --age-ms <ms since the URC> "<string>"` with a sanitised environment.
- Serving MCC from the RIL 21 response, polled on every LTE registration change; a new country runs the
  country-only rule once.
- `flip-nitz` writes `/etc/localtime` (atomic symlink) and `/etc/timezone`. Running processes do not notice (glibc's
  `tzset()` does not re-read a changed link): the interface re-reads the zone through its `/etc/localtime` watch.

`make test`: 29 checks + tool test (host tz database). `./flip-nitz --mcc 311 "26/11/16,20:04:05-24,0"` →
`time=1794859445 zone=America/Chicago clock=kept tz=kept` (dry run without `--apply`).

## Zone choice with an unknown country (stock `TimeZoneSuggesterImpl`)

A zone is never guessed from the offset alone (UTC-5 could be `America/Eirunepe`, which the country alone would
never correct):
- Country unknown (no MCC): the clock is set; **no zone is chosen**, whatever zone is in use.
- Only MCC 001 (test network) may choose a zone from the offset alone.
- Bias to the zone in use: if it belongs to the serving country and fits the signal (offset and DST flag), it
  is kept (Detroit stays Detroit); a zone of another country that merely has the same offset is replaced, so a
  phone already set to Eirunepe is repaired on the next signal with a US country.
- The adapter keeps the last accepted signal and its arrival time on the **boot-time clock** (counts suspend);
  when the country becomes known it replays that signal once with its real age (`--age-ms`), provided it is
  under an hour old; otherwise the country-only rule runs.
- `flip-nitz` reads the zone in use from `<root>/etc/localtime`; its tests always pass `--root` so the host's
  own zone cannot influence them.

Tests: `test_nitz.c` (unknown country with/without a current zone, replay, bias, wrong-country zone, hostile
zone name, test network), `tool-test.sh` (the handset sequence as dry runs), `patches/test_rild_nitz.py` (signal
before country → replay with age; no earlier signal → country rule only). Sanitizer-clean; host and ARM builds.

## Hardware clock and repeat filtering

On the phone the RTC reads 2010 until it is set; `busybox hwclock -w -u -f /dev/rtc0` writes it.

- `nitz_rtc_sync(device, utc)` (nitz.c): read the RTC, write only when it differs from the accepted network
  time by more than the stock 2 s threshold, then read back; a driver that accepts the call but keeps another
  time is reported as a failure. RTC is kept in UTC.
- `flip-nitz --apply` calls it only when the decision accepted a network time (never country-only, a bogus UTC
  signal, a stale signal or a dry run). It writes the network time itself, so a failure to set one clock does
  not lose the other. Output gains `rtc=set|kept|failed|-`; a failed device write gives exit 1 with the reason
  on stderr while the zone and the other clock are still handled.
- `--root DIR` (fixtures) never touches the system clock or `/dev/rtc0`; `--rtc DEVICE` names another device.
- Tests: `test_rtc.c` drives the operation against a simulated driver (2010 → now, already right, within
  threshold, ahead, leap day, unreadable, write refused, accepted-but-not-kept, unverifiable); `tool-test.sh`
  covers error visibility and that untrusted input never opens the device. `tools/test-all.sh` runs the
  module's whole `make test` (suite `nitz-tool`).
- Not covered anywhere but the phone: the real MediaTek driver, reboot persistence, alarm/power-on fields.

**Repeat filtering in the adapter (rild-nitz.h).** Stock (`NewNitzSignalFilter`) drops a repeat inside the spacing only when it carries nothing new:
same offset/DST part **and** a time within 2 s of the previous signal carried forward. In addition a repeat is
never dropped while the system clock disagrees with it by more than 2 s, so a clock set wrong in between is
corrected by the next signal. The adapter uses the same parser as the helper (`nitz_parse.h`, header only), so
a string the helper would refuse never spawns it. Tests: identical repeat, 1 s repeat, system clock an hour
wrong, 30 s jump, offset change, DST change; each rule was removed in turn and the tests failed.

Year 2038: `flip-nitz` is built
with the Debian armhf toolchain, where `time_t` is 64-bit (checked: `sizeof(time_t)` = 8), so the helper and the
RTC write are not limited. The adapter side (`rild-nitz.h`, built against the vendor's bionic with a 32-bit
`time_t`) and the stock RIL itself are: see docs/SECURITY.md, "Year 2038".

Zone publication reports failures instead of saying "kept" on an I/O error.
The localtime link remains authoritative; publication is serialized, each file
is replaced and directory-synced, and an already-correct link does not prevent
repair of a missing/stale timezone description. The fixture-root test covers
missing /etc, a blocked metadata path and repair without touching host clocks.

## Settings > System > Date & time

Stock: `DateTimeSettings` (keypad page) with `Settings.Global` `auto_time` and `auto_time_zone`, both default 1;
the time and zone detectors re-run with the latest network suggestion when a switch is turned on
(`TimeDetectorStrategyImpl.handleAutoTimeDetectionChanged`, `TimeZoneDetectorStrategyImpl.handleAutoTimeZoneDetectionChanged`).

- **Switches.** `/etc/flip/auto_time` and `/etc/flip/auto_time_zone` (0/1; missing or unreadable = 1, as stock) gate
  `--apply`: automatic time off sets neither clock nor RTC (`clock=off`), automatic zone off applies no zone (`tz=off`).
  The decision itself is unchanged.
- **Last signal.** Every `--apply` keeps the signal (or `-`) and the MCC with its arrival on the boot-time clock in
  `/run/flip/nitz-last` (atomic rename). `--apply --replay` (run by Settings when a switch is turned on) applies it
  with its real age under the current switches; older than an hour it is not a time source (country rule only);
  nothing kept is not an error.
- **Manual set.** `--set-time "YYYY-MM-DD HH:MM:SS"` (local time in the zone of `/etc/localtime`; the stock picker's
  range 2007-01-01..2037-12-31, real calendar days only; a time skipped by DST moves forward like stock's lenient
  `Calendar`), refused while automatic time is on. Order (`nitz_manual_set`): the RTC is written and read back
  first; a refused write, an unreadable RTC or a readback that disagrees is exit 1 and **nothing** is changed;
  then `clock_settime`; if that is refused the RTC is given back the system time (`rtc=restored`), and if even that
  fails it is said on stderr. The two clocks never disagree silently.
- **Manual zone.** `--set-zone Area/City`: a plain name of a real tz database file (TZif), refused while automatic
  zone is on; written by the same serialized atomic `set_zone` as the network path. The interface re-reads the zone
  through its existing `/etc/localtime` watch.
- **Fixtures.** Under `--root` the switches, link and record live under the root, the system clock is never set,
  and `--boot-ms` stands for the boot-time clock.

Tests: `test_nitz.c` (manual date validation incl. leap days and range, switch defaults, record round trip and
errors), `test_rtc.c` (manual set against a fake RTC driver **and** a fake system clock: order, failed write,
readback mismatch, unreadable, missing device, clock refused with the RTC given back and not given back),
`tool-test.sh` (both switches, record and replay incl. age and staleness, manual zone and time refusals, DST, a
failed RTC write). Not covered: the real MediaTek RTC and `clock_settime` as root (phone only).

## Network time over Wi-Fi (SNTP)
The second source of "Automatic date & time", as stock (NtpTrustedTime asks the configured server when a network
comes up; the time detector's sources are telephony first, then network).

    flip-nitz [--apply] --sntp ADDRESS [--sntp ADDRESS ...]

- `sntp.c` (pure, `test_sntp.c`): the request is version 4, mode 3, with a random number as its transmit
  timestamp and nothing of the phone in it; an answer is believed only if it is a server's (mode 4), gives the
  number back, is synchronised (leap not 3, stratum 1-15), has receive and transmit times, and its time lies
  between 2024 and 2038. Offset = ((T2 - T1) + (T3 - T4)) / 2.
- The tool asks each address in turn (numeric only; it is static, flip-wifi resolves the name), 3 s each, on a
  connected UDP socket; an answer that is not believed does not end the wait.
- The time is used only when Automatic date & time is on (`clock=off` otherwise) and telephony has given no
  time in the last 24 hours on the boot clock (`clock=telephony` otherwise: `/run/flip/nitz-last`). Then the same
  path as a NITZ time: the system clock past stock's 2 s threshold, the hardware clock when due. The zone is
  never touched. Exit 3: no server gave a believable answer.
- `test_sntp_tool.py`: the tool against a server on the loopback (believed answer, telephony first, the
  switch, silence, forged and broken answers, the next address).


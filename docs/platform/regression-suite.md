# Regression suite

A suite run on the phone after every change, answering: does everything that worked still work? Host suites
(`tools/test-all.sh`) never touch the phone; this one runs on it. Scripted journeys
(`tools/acceptance/phone-journey/journey.py`) cover what needs keys, a far end or a store change.

## Runner and checks

`tools/acceptance/regress/`:
- `regress.py`: the runner (standard-library Python, on the phone). Runs every executable in `checks/` named
  `NN-name.TIER`, stores one result per item, and **compares with the previous run, printing `REGRESSION` for
  everything that was PASS and no longer is** (also when an item disappears). Tiers: `silent` (default; changes and
  sounds nothing), `audible`, `radio`. `TODO` means not checked by a machine and never counts as working. A check that
  prints nothing, hangs, or whose exit status contradicts its lines is `BROKEN` and fails the run. History per build in
  `history.tsv`. `checklib.sh` (one level above `checks/`) is shared by the shell checks.
- `tone_level.py`: is a tone of a given frequency in a recording (level and ratio to neighbouring frequencies; refuses
  clipped, short or non-PCM recordings).
- `test_regress.py` and `test_regress_checks.py`: host tests with fixtures and a pretend probe (heard, silent, room
  hum, a verdict its own numbers contradict, no verdict, garbage, missing) and misbehaving checks.

Every live deployment runs `tools/flip-regress.sh` (silent tier), which sends the committed check bundle and ties the
result to the running GUI binary; run it after a GUI-only publish too. A regression blocks the deployment. The audible
and radio tiers need explicit selection.

## Checks

| Check | What it holds |
|---|---|
| `10-runner.silent` | The suite's own needs: Python, the text tools the shell checks use, the state directory |
| `15-services.silent` | The services the phone needs are running, the boot was committed, the GUI did not exit abnormally; radio, IMS and modem daemons up with no failed backend recovery; `rild-oem` and `modem-thermal` ([thermal-charging.md](thermal-charging.md)); a controlled recovery recorded in `/run/flip-controlled-radio-recovery` passes only for the current boot id, backend pid and start time |
| `20-display.silent` | Both framebuffers present, both backlights readable, the inner backlight equal to the brightness setting when the published screen state is on and 0 when off |
| `25-battery.silent` | Kernel readings within the battery guard's bounds, status-bar files readable, the guard's state valid with no shutdown reason, the published charge flag agreeing with the kernel |
| `30-storage.silent` | Root, `/tmp`, `/state` and the five calibration partitions mounted as configured, state directories present, private files 0600/0700; NVRAM judged by `vendor.service.nvram_init=Ready` (nvram_daemon is a oneshot) |
| `32-stores.silent` | Media and store helpers, `/var/lib/flip/media` folders 0700, the contacts book 0600, read-only SQLite integrity and tables of `messages.sqlite` and `calls.sqlite`, the SMS spool, MMS attachments agreeing with `mms_parts`, wallpaper 0600 |
| `33-settings.silent` | The GUI settings and wallpaper, read only |
| `35-time.silent` | Clock set, RTC within 3 s, zone link and name agreeing, flip-nitz installed |
| `38-kernel.silent` | Debian's link protections; every key of `/etc/sysctl.d/6[01]-android-*.conf` read back from /proc/sys (a lower `kernel.perf_event_max_sample_rate` is the kernel's own, as on stock) |
| `40-network.silent` | Modem running, status from a live flip-rild, SIM ready, registered on LTE, 1-4 bars, `AT+CIREG?` registered; 911 and 112 answered as emergency numbers, the radio's list arrived, alert channel configuration applied |
| `42-access.silent` | SSH policy and root password as a from-scratch image has them ([logs-and-exposure.md](logs-and-exposure.md)); every process's identity ([privileges.md](privileges.md)); /run 1775 root:flip-run; stock kernel file owners |
| `45-shutdown.silent` | Installer status, journal 0600, the last earlier boot that left a record has request + stop, the last radio shutdown completed |
| `50-speaker.audible` | Runs the probe in `REGRESS_SPEAKER_PROBE` (`/etc/flip/regress.conf`) and gives PASS only when it says heard, its numbers agree (level at least 0.002 and 4x the room) and it exited 0; TODO when unconfigured or when the room already has the tone. Not configured on the phone: the loudspeaker is measured by the host-driven probe ([speaker-acoustic.md](speaker-acoustic.md)) |
| `55-camera.silent` | `flip-camera` 0755, producer, adapter, provider and tzdata files, lazy support binaries, Binder nodes, `hwservicemanager` with `libflip-hwservice.so`, no camera helper left running while idle, clean `/run` lock and result files, `DCIM/Camera` 0700 with valid 0600 JPEGs |
| `60-budgets.silent` | Boot to Home at most 25 s (the GUI's first-frame stamp), LTE+IMS ready at most 45 s, MemTotal - MemAvailable at most 160 MiB from 5 minutes after boot |

A recent full silent run on the phone: 105 PASS, 2 INFO, 7 TODO, 0 FAIL.

## Not checked by the suite

Reported as TODO, or covered only by journeys and one-off tools:
- what the outer display shows; restarts of vendor services; a shutdown that left no record; time compared with the
  network; wakeups, standby drain and key latency (measured separately: [wakeups.md](wakeups.md)); survival of the
  stores across a reboot; free space (reported, not judged: no threshold is set);
- sound actually heard from the earpiece, ringtone, alarm and notifications, the vibrator, volume steps by ear,
  a headset plug (needs an accessory);
- keys, lid and navigation (journeys and `check-keys.py`); calls, texts and picture messages with a far end (journeys);
  mobile data with traffic (the test line refuses data); camera frame rate (`camera-fps.c`, one-off).
- The thresholds of the speaker check (ratio 8, level 0.002, 4x the room) and whether the microphone can hear the
  earpiece are unmeasured on the phone.

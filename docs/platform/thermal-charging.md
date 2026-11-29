# Thermal policy and charging protection

## Stock thermal policy

Debian applies the phone's stock `/vendor/etc/.tp/thermal.conf` with the original `thermal_manager` and
`libmtcloader.so`; the manager is a boot-time oneshot, as in stock init. `thermalloadalgod` with its dynamically loaded
`libthermalalgo.so` is the kernel's adaptive thermal peer: it runs as stock's system:system, waits on kernel netlink
messages, and nothing else stays resident (no shell or Python).

`flip-thermal` starts after the property service. It bounds the loader to 10 s, checks the critical CPU and battery
cooling bindings and the charging limits, and never starts a daemon twice. Stopping it leaves the kernel's protection
bindings in place; the property service stays up until the thermal peer stops.

The extraction includes both dlopen libraries and their NEEDED closure (13 ELF files checked) and the hidden `.tp`
directory. No policy value, sensor reading, charging algorithm or calibration is patched. The configuration's SHA-256
is `45642466e1567b377af4eab6c6fe7f21f58ff59e4a15204c26f9f0780f37b522`.

| Policy | Configured behaviour (verified on the phone) |
| --- | --- |
| CPU | adaptive coolers at 50/49/48 °C; camera urgent 95 °C; emergency reset 117 °C |
| Battery | camera cooler 57 °C; emergency reset 60 °C |
| Board/AP | charging coolers 38/40/42 °C; the other camera and shutdown trips kept |
| Charging coolers | 850/650/550 mA limits for bcct00/01/02 |

The charging values are cooler limits, not measured current; the kernel and fuel gauge choose the current. Without
the stock policy the kernel's defaults apply (CPU adaptive trip 65 °C, battery trips 49/48/46 °C, charging limits
1000/500/0 mA).

The stock configuration names an FPS cooler and four `mtktz/mtkts1..4` entries this kernel does not expose; the loader
logs them as missing. The matching CPU sensor trip controls exist under `/proc/driver/thermal/tzts1..4`. No fake nodes
or substitute temperatures are created. Unused sensors report -127 °C, which means "no reading".

### Measured on the phone

- The loader exits 0 and the critical bindings match the stock configuration. The adaptive peer registers its pid
  through the kernel netlink protocol and sleeps in its receive path: PSS 539 to 666 KiB, one voluntary context switch
  in 5 s idle. A repeated start keeps the same pid; a restart recovers it with its identity. A cold reboot restores
  the policy and the peer.
- A 16 s four-worker CPU load activated adaptive cooler 0 at 53.6 °C and released it at 43.4 °C (peak CPU 65.7 °C,
  battery 29.9 °C, board 33 °C).
- Four low-priority workers for 120 s at full brightness, then cooldown: peak CPU 74.9 °C, board 39 °C, battery
  33.2 °C; the adaptive cooler active for 120 of 140 samples and released in cooldown; the kernel's budget 1191 against
  a table maximum of 1190; the CPU maximum stayed at 1495 MHz, so this load stabilised without a frequency cap. No
  service interruption, reboot or unsafe battery condition; charging stayed enabled with health Good.
- Not proven: forced throttling (a load that needs a frequency cap). USB boost holds the reported CPU maximum at
  1495 MHz.

## Modem RF temperature

Verified on the phone: the socket, the identities, a fresh reading after a sentinel write, recovery after a thermal
restart and a RIL reconfigure; about 0.6 context switches/s for `thermal` while awake. Not covered: throttling under
heat; screen-off wakeups and suspend unplugged.

The kernel's PA thermal zone (`mtk_ts_pa`, `CONFIG_MTK_THERMAL_PA_VIA_ATCMD=y` on the stock kernel) has no sensor of
its own. On stock, the vendor daemon `/vendor/bin/thermal` (init.thermal.rc, class main, system:system, no
capabilities) asks the RIL for the modem's RF temperature and TX power and writes them to
`/proc/driver/thermal/mdm_mdinfo` and `mdm_mdinfoex`:

- `thermal` connects to `/dev/socket/rild-oem` (`socket_local_client("rild-oem", RESERVED)`), sends `THERMAL,0,-1\n`
  (count, length, text, NUL), reads one reply (`rat,rf_temp,tx_power,sensor0..2` or `ERROR`) and writes it; it then
  waits 5 s on the socket and sleeps 5 s: one query about every 10 s, after a first 60 s sleep. It registers its pid
  in `clwmt_pid`, `tp_pid`, `clmutt_tm_pid` (and `/proc/amddulthro/tm_pid`).
- The RIL has the server: `libmtk-ril.so`'s OEM client (id 1001) takes the socket from
  `android_get_control_socket("rild-oem")`, which reads `ANDROID_SOCKET_rild_oem` (libcutils turns every character of
  the name that is not a letter or digit into `_`: vndk libcutils 0x970e-0x972e) and accepts the descriptor only if it
  is bound at `/dev/socket/rild-oem`. It turns THERMAL into `AT+ETHERMAL` on its own channels. Without the socket the
  RIL listens on an abstract fallback nobody uses, and the PA zone has no input.

What this port provides:

| Piece | What it does |
| --- | --- |
| native init (`build/tools/android-init-services.h`, android-shim) | Stock init's `socket rild-oem stream 660 radio system`, for `vendor.ril-daemon-mtk` only. Before each RIL generation it binds a fresh AF_UNIX stream socket at `/dev/socket/rild-oem` **without removing anything first** (any existing entry makes the bind fail), created 0600 under umask, then chowned 1001:1000 and moded 0660, re-checked on the same node; the RIL listens. The directory must be the owner's and not group/other-writable. The descriptor is 3 or more and close-on-exec in the owner; only the RIL's child clears the flag and gets its number as `ANDROID_SOCKET_rild_oem`. When the RIL exits, the owner removes the name only if it is still the node it bound (same device and inode, a socket). `flip.socket.rild-oem` says `passed`, `refused-directory`, `refused-occupied`, `refused-owner`, `refused-error`, `refused-fork` or `adopted` (a RIL found running after an owner restart: its socket is unknown). |
| `flip-stock-radio _run` | `ANDROID_SOCKET_rild_oem` is a valid shell name, so `_run`, `android-as` and `env` pass it on unchanged; the host test computes the key as libcutils does. |
| native init service `thermal` | `android-as thermal android-run --logged /vendor/bin/thermal`: stock's 1000:1000, no groups, no capabilities; restarted after a crash like stock's non-oneshot services (2 s, doubling to 60 s). Started by `flip-stock-radio start` (so never in power-off charging, where no RIL runs); a start failure is reported, never fatal to the radio. |
| extraction | `tools/extract-stock-thermal.py` takes `/bin/thermal` and its NEEDED closure (including `libifcutils_mtk.so`); `android-rt-check.py` refuses a runtime without either. It dlopens `/vendor/lib/libmtcloader.so`. `librpcril.so` is opened only for a C2K RAT, which this phone does not have. |
| silent check (`15-services`) | `rild-oem`: the owner did not refuse; the node is a socket 1001:1000 0660; `/proc/net/unix` has a listener at that path whose inode flip-rild holds; no abstract `@rild-oem` listener. `modem-thermal`: installed and running (its identity is judged by `42-access`). |

**Fail-safe.** Nothing in the radio's start waits for this socket. If it cannot be made exactly as stock (untrusted
directory, name taken, ownership or mode not applied, fork failure), the owner publishes the reason and starts the RIL
without it; the RIL uses its abstract fallback and `thermal` retries every 5 s. An existing entry is never removed or
replaced: after an owner crash that left the RIL's node behind, later RIL generations run without the socket until a
reboot (`refused-occupied`, a FAIL of the silent check).

**Trust.** As on stock, `/dev/socket/rild-oem` is the whole OEM command interface of the RIL, open to group system
(1000), which includes `flip-ui`. With `thermal` registered in `clmutt_tm_pid`, the kernel's modem cooler can signal it,
and stock's responses are live: `MDTM_TOG` turns the modem off at mutt level 1 and on again at 0, and the charge-policy
signal switches thermal policies through `libmtcloader`. None of these actuators has been exercised (no heat test, no
signal sent).

**Cost.** `thermal`'s timers are CLOCK_MONOTONIC: nothing runs in suspend and nothing wakes the phone. Each awake
cycle adds the RIL's accept, read and dispatch and one `AT+ETHERMAL` exchange through CMUX. Stock pays the same.

**Host tests.** `tests/test_init_services.py` (through the tracked `_run` and `android-as` with a recording setpriv),
`tools/acceptance/regress/test_regress_checks.py` (Services), `tools/platform/android-rt/test_android_rt.py -k
thermal` (against a runtime re-extracted from the stock super), and `tools/platform/modem-thermal/mutate.py` (each rule
broken once; every mutant must fail). Not covered on the host: the stock RIL and `thermal` themselves, the real
`setpriv` identity change, the path check in `android_get_control_socket()`, the `adopted` path, a fork failure, the
post-chmod re-check against a node swapped by root.

**Phone checks** (read-only except where said):
1. `stat -c '%F %u:%g %a' /dev/socket/rild-oem` = `socket 1001:1000 660`; the last `flip.socket.rild-oem` in
   /run/android-props = `passed`.
2. Only the RIL holds it: the inode of the `/dev/socket/rild-oem` listener in /proc/net/unix appears once among
   flip-rild's descriptors and not among android-shim's; the RIL's environment has only `ANDROID_SOCKET_rild_oem`; no
   `@rild-oem` in /proc/net/unix.
3. `thermal`: Uid, Gid 1000, no groups, all capability sets 0; the stock executable; `mdm_mdinfo`, `mdm_mdinfoex`,
   `tp_pid`, `clwmt_pid`, `clmutt_tm_pid` writable by group 1000.
4. A fresh reading after the first 60 s: at log level 3 the android-shim log shows `thermal_repeater`/`ETHERMAL`
   replies about every 10 s. The decisive (writing) step: `echo 0,1,32767,-127 > /proc/driver/thermal/mdm_mdinfo` (the
   kernel's own "no reading" value) and read it again after 15 s: the modem's values are back.
5. Recovery: after `android-shim --service reconfigure vendor.ril-daemon-mtk` (no call up) and after killing flip-rild
   once registered, steps 1-2 hold for the new RIL with a new inode and replies resume within 20 s; killing `thermal`
   gives a new pid within about 3 s and `flip.svc_crashes.thermal=1`.
6. Cost: lid closed, both displays dark, 60 s of `voluntary_ctxt_switches` for thermal, flip-rild and gsm0710muxd,
   with and without `thermal` ([wakeups.md](wakeups.md)).

## Battery safety guard

`flip-battery-guard` applies the stock BatteryService checks (`shouldShutdownLockedForLowPower`,
`shouldShutdownLockedForOverTemp` in the extracted services.jar):

| State | Clean shutdown condition |
| --- | --- |
| Charging | battery voltage strictly below `ro.vendor.battery.chargeVol` (fallback 3200 mV; unset on this product) |
| Other status | capacity 0 %, or voltage strictly below `ro.vendor.battery.dischargeVol` on three consecutive battery updates (fallback 3400 mV; the product partition's `/build.prop` sets 3200) |
| Temperature | at or below -20 °C, or at or above 60 °C |

The fallbacks are the stock class initializer's. The guard reads `/etc/android-props.defaults`, then the runtime
properties, once at startup; missing or malformed values keep the fallbacks, and voltages are bounded to 2500-4500 mV.
The factory/certification bypass is not enabled. Charging, recovery, an absent battery or an invalid sample resets the
low-voltage count; charger-only events rescan without counting as a battery update. No extra low-percentage cutoff is
invented. Missing or malformed data and the -127 °C sentinel are recorded as invalid, never a reason to shut down.

The guard reads one battery `uevent` snapshot and then waits on a kernel netlink socket with `EPOLLWAKEUP`. It
requires sender port 0 and kernel credentials and rejects truncated or unrelated events; a socket overflow triggers a
fresh read without counting extra updates. Idle, it has no timer and no wake lock. A critical condition holds
`flip-battery-shutdown`, saves one durable reason record and runs `/sbin/poweroff` through a bounded child; Debian then
runs the radio shutdown hook before stopping services. A successful request latches; a failed one retries after 5 s,
and a stuck child neither blocks the guard nor piles up replacements. A failed request's wake lock is released if a
valid reading recovers.

It starts with `flip-battery`, alongside the stock fuel gauge, and a repeated start keeps the same owner. Status:
`/run/flip-battery-guard.status` (replaced atomically); last shutdown: `/var/lib/flip/battery-last-shutdown.json`. PSS
368 KiB, no context switches in 5 s idle. Read-only inspection: `flip-battery-guard --check`, `flip-battery-guard
--observe 15`.

Tests: boundaries, consecutive samples and reset, charging an empty battery, absent or invalid input, missing or FIFO
files, forged or truncated events, child failure and timeouts, and the real watch loop with an isolated critical
fixture (every path, wake control and power-off command replaced at compile time). On the phone, an ARM fixture ran
the real watch loop: a simulated 60 °C and three consecutive 3399 mV updates (driven by real kernel notifications)
each gave one accepted stub power-off and the right durable reason, while the production guard kept reading the real
battery with no request. The reboot check requires the guard, valid telemetry, the thermal peer and the loaded policy.

Not proven: a real battery-triggered power-off (the battery has not been overheated or drained), charging current on
unplug and replug, low-battery boot, standby drain. The kernel's emergency limits are independent and unchanged.

## Battery level on the displays

The interface accepts a measured percentage from 0 to 100. Both displays share one compact battery indicator; when the
percentage cannot be read it shows no level (and keeps the charging icon if charging is reported), and the Battery page
shows Unavailable. Verified on the phone with an invalid capacity file in the test GUI's private mount namespace.

## Low-battery warning

Stock thresholds: 15 % and 5 %. Each warns once per discharge cycle; charging or recovery to 20 % re-arms them, so a
level moving between 15 % and 16 % does not repeat the notice. When the battery says Not charging, the warning checks
the charger's online flag; a confirmed charger clears the notice even when the percentage is unavailable.

The warning opens Battery settings and can be dismissed. It waits behind calls and emergency alerts, and the outer
display shows it with the lid closed. With Ringtone on, the stock chime plays when the audio service is free; otherwise
the notification vibration setting applies; quiet mode suppresses both. It reuses the status bar's battery sample and
the interface tick.

Verified on the phone with synthetic readings in a private mount namespace: the 15 % warning, the 5 % replacement,
charger clearing, re-arming and the outer display; deferral behind a call; the chime's quiet skip at volume zero (both
speaker amplifiers and every PCM stream off, no audio wake lock). Not proven: the audible chime, a physical discharge.

| 15% main display | 5% main display | 15% outer display |
| --- | --- | --- |
| !Low battery | !Critical battery | !Outer display battery warning |

Sources: stock vendor init.thermal_manager.rc, init.thermalloadalgod.rc, init.thermal.rc, libmtcloader.so/loadmtc,
libthermalalgo.so, thermal.conf; stock services.jar BatteryService.

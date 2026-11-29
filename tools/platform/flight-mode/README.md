# Airplane mode: radio adapter, `flip-flight`, Wi-Fi/Bluetooth choice, interface

| File | What |
|---|---|
| `test_flight_rild.py`, `test_flight_coordinator.py`, `test_radio_preference.py` | host tests: the adapter (fake RIL, ASan/UBSan), `flip-flight` with stub radios, the Wi-Fi/Bluetooth choice library (`flight_fixture.py`: tree = `FLIP_FLIGHT_TREE`, else this repository) |
| `run_mutations.py` | mutation pass: one breakage at a time in a private copy; the suites must fail |
| `airplane_icon.py` | stock status-bar icon (JoySystemUI `ic_qs_airplane` vector) as LVGL pixels |

The on-screen name is **"Airplane mode"** (stock TctSettings has no "Flight mode" string); internal names keep
"flight".

## Design (stock first; the trace is in docs/ui/flight-mode.md)

- **One saved choice, written first**: `/etc/flip/flight_mode` (`1`/`0`), as stock `Settings.Global.airplane_mode_on`.
  Writers: Settings (existing durable `settings_write_int`), `flip-flight on|off` (staging file, `sync`, rename,
  directory `sync`), the radio adapter on an emergency dial (`flip_write_file`). Every writer then runs
  `flip-flight apply`, which reads the choice when it starts under `flock /run/lock/flip-flight.lock`, so the last
  writer always wins and any cut-short apply is finished by the next one (boot, retry, toggle).
- **Radio adapter** (`build/tools/rild-flight.h`, hooks in `flip-rild.c`), stock RadioManager/RadioOnHelper:
  - `AT+FLIPRADIO?` → `+FLIPRADIO: <rf 1/0/2 unavailable>,<airplane>,<blocker 1 emergency call, 2 callback mode>`.
  - `AT+FLIPRADIO=0[,1]`: refused during an emergency call (dial pending, a dispatched 151 call until a later call
    list shows no call, or a listed call whose number is an emergency number) and in ECBM/SCBM unless `,1` (then RIL
    99 / 11013 first). Otherwise: fence up, `persist.vendor.radio.airplane.mode.on=true` (stock writes it in the RIL
    process), RIL 2019 if calls (stock `hangupAndPowerOff`), RIL 23 `{0,0,0}`, wait for the vendor state to read OFF
    (state-change URC wakes the wait, 15 s bound), registration/signal cleared.
  - `AT+FLIPRADIO=1`: property `false`, RIL 23 `{1,0,0}`, state ON confirmed, then the fence comes down. Existing
    URC 1000 handling re-runs registration refresh and cell-broadcast configuration.
  - Fence (from the moment the choice is saved or `=0` starts, until RF is confirmed on): ordinary `ATD` (any case),
    `AT+CMGS`, `AT+FLIPDATA=`, USSD sends, raw `AT+EFUN=`≠0 and `AT+CFUN=` other than 0/4 → `ERROR airplane mode`.
  - Emergency: unchanged exact classifier; in `ecc_dispatch`, between classification and request 151, if airplane
    mode is saved/held or RF is off: choice → 0, property → false, RIL 23 `{1,1,1}`, fence down, then 151 **always**
    attempted; afterwards `flip-flight apply` is spawned to bring Wi-Fi/Bluetooth back (stock airplane-off broadcast).
  - Backend start: the choice is mirrored into the property **before** `RIL_Init` (the vendor powers RF on a SIM
    state change only if the value is exactly `"false"`; unset counts as `"false"`), and `boot_radio` sends
    `{0,0,0}` instead of `{1,0,0}`. Modem reset, backend crash and reboot all pass through this.
  - Tokens are process-lifetime and never reused while the vendor still holds them (timeouts are reported, not
    `_exit`).
- **`flip-flight`** (`on|off|apply [--leave-callback-mode]|saved|status`): on = ask the adapter (no change at all if
  it reports a blocker), `flip-data down` for live bearers (stock tears data down first), `AT+FLIPRADIO=0`,
  `flip-wifi pause`, `flip-bt pause`; off = `AT+FLIPRADIO=1`, `flip-wifi resume`, `flip-bt resume`. A failing step
  does not stop the others. Exit 0 / 1 (a radio not where the choice puts it) / 2 / 3 (emergency call; `on` puts the
  choice back) / 4 (callback mode) / 75 (busy). Legacy AT frontend (flip-modemd) gets raw `AT+EFUN=0/1`. No
  adapter: "unavailable", not a failure (the next adapter start applies it before RF). Log bounded at 64 KiB.
- **Wi-Fi/Bluetooth choice** (`/usr/local/lib/flip/radio-preference`, sourced by both scripts; stock
  `WifiSettingsStore`/`BluetoothManagerService` states): `autostart-NAME` = on (also when turned on during
  airplane mode), `airplane-resume-NAME` = was on before it, neither = off. `up/reconnect/connect/join` save on,
  `down` saves off, `pause`
  moves on → resume marker (marker first), `resume` turns on iff either exists. Exit 3 = done, choice not saved.
- **Boot** (`/etc/init.d/flip-radio`): modem always starts (SIM, emergency list); in airplane mode Wi-Fi/Bluetooth
  start only if turned on there; a resume marker outside airplane mode (cut-short exit) runs `resume`. Legacy
  bootstrap sends `AT+EFUN=0` instead of `1` in airplane mode.
- **GUI**: "Airplane mode" first row of Settings › Network (stock `tct_network_and_internet.xml` order), shared switch
  row with a new shared `page_row_image_icon` (stock icon in the row's text colour); writes the choice, then
  `flip-flight apply` as an async job (finish-on-Home), "Updating" while it runs; ECBM/SCBM → shared `page_confirm`
  "Exit callback mode?" → `apply --leave-callback-mode`; exit 3/4 put the choice back and toast; exit 1 keeps it and
  toasts "Could not turn off"/"Could not turn on". Status bar: stock plane icon; bars and "No service" hidden unless
  the radio is still registered (a fault shows bars and plane together: never hides what is true). Summaries say
  "Airplane mode". Dialer: ordinary numbers/codes/voicemail refused ("Airplane mode is on"), emergency numbers dial.
  Messages: Send refused with the text kept. Wi-Fi/Bluetooth exit 3 → "Settings sync failed". No new polling: the
  status bar reads the choice on its existing 1 s tick.

Open questions answered (stock): label "Airplane mode"; **no** Power-menu item (`config_globalActionsList` has none,
no overlay); **no** RIL 2082 before RF off; Wi-Fi on→off during airplane mode stays off after it (as Bluetooth);
Bluetooth A2DP/hearing-aid keep-alive has nothing to act on yet (no audio profile) — see Not covered.

## Read and write paths

| Who | Reads | Writes |
|---|---|---|
| flip-rild | `/etc/flip/flight_mode` (each ordinary dispatch, emergency dial, start) | property `persist.vendor.radio.airplane.mode.on` (start, `=0/1`, emergency); `/etc/flip/flight_mode`=0 (emergency only); `/run/flip-modem.sock.status`, `/run/flip-modem.events` (existing); spawns `/usr/local/sbin/flip-flight apply` |
| flip-flight | `/etc/flip/flight_mode`, `/run/flip-data-{mms,default}.json`, `/run/flip-modem.sock.status`, `/proc/PID/comm`, `/sys/class/net/wlan0/flags`, `/sys/class/bluetooth/hci0` | `/etc/flip/flight_mode` (+ `.flight_mode.PID` staging) for `on/off`, `/run/lock/flip-flight.lock`, `/var/log/flip-flight.log(.1)`; runs `flip-modem at`, `flip-data down`, `flip-wifi pause/resume`, `flip-bt pause/resume` |
| flip-wifi, flip-bt | `/etc/flip/{autostart,airplane-resume}-{wifi,bt}` | the same files (+ `sync /etc/flip`) |
| flip-radio init, flip-modem | `flip-flight saved`, the preference files | — |
| GUI | `/etc/flip/flight_mode`, `/run/flip-device/{ecbm,scbm}`, modem status | `/etc/flip/flight_mode`; job `flip-flight apply [--leave-callback-mode]` |

Untouched: flip-ims (its re-attach `EFUN=1` is refused in airplane mode), flip-radio-restore (config only;
no RF work), shutdown (`AT+FLIPSHUTDOWN` unchanged; the choice survives it).

## Limits

1. Emergency in airplane mode is proven only against the fake RIL (`{1,1,1}` then 151). Whether the modem
   registers in time for 151 after `{1,1,1}` is not measured; the dial is never withheld.
2. Bluetooth A2DP/hearing-aid keep-alive (stock rule) is not implemented: no audio profile exists. When one does,
   `flip-bt pause` must skip the stop while an audio sink is connected.
3. The legacy `flip-modemd` frontend does not fence ordinary dials; with RF off they fail at the modem.
   Lower-case raw `ATd<emergency>` is fenced (it never reached the classifier before either).
4. A window remains between `flip-data down` and `=0` in which a new MMS bearer could come up (it is cut by RF
   off; the fence already refuses new `AT+FLIPDATA=` because the choice is saved first).
5. Durability of the preference/choice writes relies on `sync FILE|DIR` (coreutils) — not observable on the host.
6. The adapter writes `/etc/flip/flight_mode` as its own user (root assumed, as for the dial guard).
7. No Airplane quick toggle elsewhere (stock has none in the Power menu); no outer-display indicator (stock
   unknown).

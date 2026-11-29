# `persist.*` properties across reboots

On Android, `persist.*` properties set at runtime are saved (`/data/property/persistent_properties`) and loaded before
any service starts. Here the property store is `/run/android-props` (tmpfs), so android-shim keeps the persist set on
disk and `flip-android` loads it at boot.

## What the stock RIL saves

From libmtk-ril (`persist.*` strings loaded right before a property-set call):

| Property | Written by | Effect of losing it |
|---|---|---|
| `persist.vendor.radio.ls1icid` | `RtcImsController::onCardTypeChanged` | last SIM's ICCID: every boot would look like a **SIM change** to the IMS controller (it compares against "null") |
| `persist.vendor.radio.volte_state`, `...wfc_state` | `RtcImsController::setVolteStateProperty`, `RmcNetworkHandler::updateWfcState` | per-SIM VoLTE/WFC state re-derived from defaults each boot |
| `persist.vendor.radio.icc_cache`, `...nw_type_cache` | `RtcRatSwitchController` | preferred network type per SIM forgotten |
| `persist.vendor.radio.terminal-based.clir_n` / `clir_m` / `cw` | `RmcSuppServRequestBaseHandler` | caller-ID and terminal-based call-waiting choices forgotten ([S](../telephony/S-call-settings.md)) |
| `persist.vendor.radio.wm_state` | `RmcWpRequestHandler` (world mode) | world-mode state re-initialised each boot |
| `persist.vendor.radio.simswitch`, `...c_capability_slot`, `...pendcapswt` | capability switch | single SIM: the defaults are right |
| `persist.vendor.radio.nitz_oper_code/lname/sname` | `handleNitzOperNameReceived` | network-provided operator name cache; cosmetic until the first NITZ |
| `persist.vendor.radio.disable.2g`, `...mtk_data_type`, `...fd.off.counter`, `...nrslot`, `...mtk_hvolte_indicator`, `...apc.mode%d`, `persist.vendor.ss.modem_version` | various | minor or unused on this product |

Read but never written by the RIL (they come from this port): `persist.vendor.radio.airplane.mode.on` (the boot RF
gate, [Q](../telephony/Q-ril-first-boot-order.md)), `persist.vendor.radio.sim.mode`, the IMS enable flags
`persist.vendor.mtk.volte.enable` / `wfc.enable` / `vilte.enable`, `persist.vendor.operator.optr` and the other pack
values. Other stock daemons (IMS stack, connectivity, audio, nvram) persist values the same way.

## How it is kept

- `android-shim` mirrors a `persist.*` set to `/var/lib/flip/persist/props` **only when the value changed** (a daemon
  re-setting the same value writes nothing).
- The file is private (0600 in its own 0700 directory) and written atomically: temporary file, `fsync`, `rename`,
  directory `fsync`.
- Bounded: 64 keys, names up to 96 bytes, values up to 128 bytes (under 16 KiB). A key beyond the bound, or an
  oversize name or value, is not persisted and still works for the current boot. Debug and per-registration keys
  (`persist.vendor.radio.dump*`, `mtk_data_type`, `fd.off.counter`, `persist.vendor.logmuch`) are skipped.
- A value that cannot be kept (store not writable, bound exceeded) is reported in the runtime store as
  `flip.persist.unsaved=<count>` and `flip.persist.unsaved.last=<name>` (names only, never values; skipped debug keys
  are not counted). The setprop still succeeds, and reporting cannot itself fail.
- `flip-android` loads well-formed, in-bounds lines once per boot (marker `flip.persist.loaded=1`), after the defaults,
  before the operator pack (which keeps priority, as on Android where the pack rewrites them) and before any vendor
  service.
- The file holds the SIM's ICCID: it is never printed in logs or tests. The runtime store `/run/android-props` is
  world-readable, so a loaded value is readable there for the current boot, exactly as when the RIL writes it.

Tests: `tests/test_persist_props.py` (change-only writes, privacy, bounds, restart, unwritable store, loader, the
unsaved report). Verified on the phone: two cold boots kept the same last-SIM record, a bounded store and the pack's
precedence, with no unsaved value reported.

## Long names: `ro.property_service.version=2`

Stock init publishes `ro.property_service.version=2` when its property service starts, and android-shim does the
same before it listens (it refuses to start if it cannot). The stock bionic `__system_property_set` (libc.so,
Android 11) reads that key once per process; without "2" it logs `Using old property service protocol` and uses the
old fixed message, in which `strlen(name) > 31` or `strlen(value) > 91` fails inside the caller before connecting and
any refusal of a shorter one looks like success. Long keys such as `persist.vendor.radio.airplane.mode.on`,
`volte_state`, `nw_type_cache`, the CLIR and call-waiting keys, `vendor.ril.ecc.service.category.list*` and
wmt_launcher's `persist.vendor.connsys.*` depend on it. Each process picks its protocol at its first set, so only
processes started after android-shim benefit, which is every vendor process at boot.

Test: `tests/test_property_set_arm.py` runs the stock libc's own set and get under qemu-arm against the host-built
service (long name, refusal, value bound, `persist.*` across a restart, no store). Verified on the phone: the key
published, no old-protocol line in the boot, airplane mode stored and kept across a reboot. Not covered: stock init
refuses a second set of any `ro.*` key; android-shim does not (the carrier pack republishes some), so a local root
process could change the published version.

## Setting a property from a script

`printf 'VALUE\n' | android-shim --property NAME [SOCKET]` uses the acknowledged property-service framing, with the
value on stdin, not argv. Input is read and validated before connecting: empty input, embedded NUL/CR/LF, values over
91 bytes and names over 255 bytes are refused; one final newline is removed, and an explicit blank line sets an empty
value. Stalled input times out after 2 s; a broker failure is never reported as success. Tested under ASan/UBSan
(maximum framing, input faults, stalled input not blocking other requests, a failed store) and on the phone.

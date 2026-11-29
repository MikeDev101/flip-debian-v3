# Modem device-state policy

The GUI publishes display transitions and the battery guard publishes Charging/Full transitions under the private
`/run/flip-device`. Each input is an atomic two-byte file; an incomplete or malformed value cannot fabricate a state
change. The RIL bridge watches the directory with inotify: no daemon, resident interpreter or periodic poll.

The bridge applies typed request 139 (one integer, the indication filter) and request 138 (a type/state pair)
asynchronously. Each policy has at most one request in flight; rapid changes coalesce, transient errors get bounded
retries, and a callback hung for 10 s triggers the backend recovery ([radio-recovery](../telephony/radio-recovery.md)).
Calls and commands are not blocked while these are pending. Shutdown quiesces the policy work, and every new backend
replays the current inputs. `AT+FLIPDEVICESTATE` reports desired and applied values, unsupported hints and pending
work, without identifiers.

## Stock behaviour

From this phone's `DeviceStateMonitor.smali` and its MTK subclass:

| State | Request 139 mask |
| --- | --- |
| Screen on, or charging/full | `0x7F` |
| Screen off, on battery, no tether/car override | `0x20` |
| Tethering or car mode while screen off on battery | `0x7E` |
| Signal-only override while otherwise asleep | `0x21` |

Bit 0x20 (registration failure) is always kept. NR tracking overrides do not apply to this LTE hardware.
Low-data-expected follows the MTK properties `ro.vendor.mtk_fd_support`, `vendor.ril.fd.mode`,
`persist.vendor.fd.screen.off.only` and `persist.vendor.fd.on.charge`; it is never guessed from a carrier name. The
saver, tether and car inputs have no producer yet; their stock defaults are false.

The stock RIL supports request 138 type 2 (low-data-expected) but returns REQUEST_NOT_SUPPORTED (6) for types 0 and 1
(saver, charging): `RmcDcMiscHandler::handleSendDeviceStateRequest` at 0x1c8314 compares the type with 2 at 0x1c833e
and returns error 6 at 0x1c83ae, as the live RIL does. These hints are recorded as unsupported, never retried in that
backend generation and never reported as applied; the filter still uses the real charging state.

The GUI keeps the current lid state, so an incoming call does not light the main display under a closed lid; the
outer display shows the caller, and opening the lid keeps the answer action.

## Tested

- Host: the bridge and device-state tests; a closed-lid incoming-call regression.
- On the phone, an isolated ARM fixture: masks 32 (screen off) and 127 (on), the vendor low-data behaviour, the
  unsupported hints, no idle context switches.
- On the phone with the live stock RIL: charging with the screen off gives 127; a software input fixture gave 32
  plus low-data 1, and restoring the input gave 127 plus low-data 0. No charger control was written.
- Not tested: unplugged standby, the wakeup budget, a call or text waking the phone from suspend.

# The RIL's client-connection callback

The stock RIL's function table has **seven** entries, not six. `RIL_Init` returns it at 0x2f776c: `{version 15,
onRequest, onStateRequest, supports, onCancel, getVersion, +0x18 → rfx_update_connection_state}` (+0x18 holds 0x2a2f0f,
a `b.w` veneer at 0x2db0e4 to `rfx_update_connection_state`, so it is not pointer-identical to the named export).
librilfusion calls it:
- `sendPendedUrcCallback` (a timed callback queued by `android::onNewCommandConnect`, right after the framework
  attaches and pended URCs are flushed): `functions[+0x18](slot, 1)` @0x4185c;
- `onCommandDisconnect`: `functions[+0x18](slot, 0)` @0x41914.

So on stock the RIL runs with status key 0x6c ("connection state") true while the framework is attached. The key's
only writer is `rfx_update_connection_state` (export @0x15ab80, through `RfxDispatchThread::updateConnectionState`
@0x161c08); no other writer exists in the library.

| Observer of key 0x6c | On `(slot, 1)` (attach) | On `(slot, 0)` (detach) |
|---|---|---|
| RtcEccNumberController @0x1df804 | a 5 s timer (`delaySetFwkReady`), then the emergency list URC 1052 + 3104, and on every later change ([M](M-emergency-routing-audit.md)) | updates go back to "pending" |
| RtcGsmSmsController | its framework-ready delay path (`delaySetSmsFwkReady`) | |
| RtcCommSimController @0x195968 | replays a cached SIM-lock message and `ICCID_CHANGED` (URC 0xc798) if one was cached | |
| **RtcDataController @0x19d528** | re-notifies PLMN/MVNO data (`notifyPlmnMvnoData`); no bearer change | **`old == 1 && new == 0` → `RESET_ALL_CONNECTIONS` (0xcf22): every data connection torn down** |
| RtcMobileWifiController, RtcDataAllowController, RtcSuppServController | state refresh | |

`persist.vendor.ril.test_mode` not 0 also sets the emergency controller's flag at construction.

## What the bridge does

The bridge (build/tools/flip-rild.c) declares the seventh member and calls `connection(0, 1)` once per backend, after
its server and native policy are ready, as stock does after attach. It **never** reports `(0, 0)`: on stock that means
"the framework died", and the data controller drops all bearers. A restarted backend starts at "not connected" and
needs nothing more. A compile-time layout check and a runtime provider-mapping check cover the ABI.

The RIL's other ABI assumptions, checked against the same binaries: unsolicited string payloads (`RfxStringData(char
*)` @0x152c34) have length `strlen`; request strings are `strdup`ed and the length ignored; string arrays
(`RfxStringsData` @0x152d8c) have length count × 4; stock `mtkfusionrild` passes exactly four `RIL_Env` callbacks
(complete, unsolicited, timed callback, ack), the same four the bridge provides.

Verified on the phone: the RIL reports connected and URC 1052 arrives about 5 s later.

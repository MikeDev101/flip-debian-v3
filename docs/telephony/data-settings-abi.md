# Typed data-preference synchronization

The stock `MtkRIL.syncDataSettingsToMd(int[],Message)` uses request 2062 (0x80e); its log names three input values. The
native RFX registry maps `SYNC_DATA_SETTINGS_TO_MD` to 53014, dispatched with `RfxIntsData`, answered with
`RfxVoidData`. The bridge uses that internal id directly, as it does for the SMS-framework notification, bypassing only
the Android binder wrapper.

`RtcDataController::handleSyncDataSettingsToMD` (0x19e314) reads the third int when the length is at least 12, keeps it
for the sentinel -2, and otherwise updates the global default-data SIM status.
`RmcDcCommonReqHandler::requestSyncDataSettingsToMd` (0x1b08f4) stores the values in its per-slot arrays; its log
names them dataOn, dataRoaming, defaultDataSim, domestic roaming, international roaming. The first three are user data
enabled, roaming enabled and the default-data slot; slot 0 becomes mask 1 for `EDALLOW=2,1`, and the data and roaming
settings feed `ECNCFG`. Raw modem commands bypass these cached settings: with only raw commands the exported native
settings read dataOn 0.

`AT+FLIPDATASETTINGS=?` advertises JSON version 1. The setter takes exactly `0|1,0|1,0|-2` (a single-slot phone),
submits three 32-bit integers, waits for the RIL's completion and reports a rejection as an error. Invalid, extra,
overlong or injected values fail before the request. No APN, credential, SIM identity or address is involved. The data
helper uses the typed path when it is advertised (an advertised setter's failure does not fall back) and the raw
sequence with the bootstrap frontend.

Tests: the internal id, all three values, -2 kept, invalid input isolated, rejection and no fallback after it; deliberate
regressions fail them.

Verified on the phone: the acknowledged request sets the native settings and resend arrays to 1,0,0,0,0, with IMS
registered; MMS activates and releases. The default context is still refused (cause 33): the modem logs CME 0x85
(133), which the [modem trace](default-data-modem-refusal.md) identifies as the network's ESM #33 rejection rather than
a cached local refusal (1221).

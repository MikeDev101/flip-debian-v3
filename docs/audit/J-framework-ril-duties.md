# J: Every request the stock framework sends to the RIL (full smali sweep)

Source: all `CommandsInterface` / `MtkRIL` / `ImsRILAdapter` call sites in telephony-common, mediatek-telephony-*,
TctGcsTeleService, ImsService, OP12TeleService, MtkTelephonyAssist (≈300 distinct requests;
`build/logs/framework-ril-calls.json` → `framework-ril-calls.json` here).
User-triggered requests (dial, SS settings, PIN entry, manual network selection…) are implemented when the UI
feature is built. **The dangerous ones are the AUTOMATIC duties** below: issued by the framework on its own.
"Ours" = what the RIL bridge and the rest of this port do.

## Automatic duties

| Trigger | Request (stock caller) | Ours | Risk if missing |
|---|---|---|---|
| **Framework attaches** | **7th RIL function `connection(slot, 1)`** (librilfusion `sendPendedUrcCallback`; not a request; [native-client-connection](../telephony/native-client-connection.md)) | **yes** (never `(slot, 0)`) | without it the RIL withholds the emergency list and other framework-gated state |
| Boot / radio on | `setRadioPower` (MtkServiceStateTracker) | yes | — |
| Boot | `getBasebandVersion` (GsmCdmaPhone → `gsm.version.baseband`, read by libmtk-ril) | **no** | vendor reads empty baseband |
| Boot | `getDeviceIdentity`, `getHardwareConfig`, `getRadioCapability` | no | low (info) |
| Boot | `setCellInfoListRate`, `setLocationUpdates` (ServiceStateTracker) | no | cell-change URC rate; battery |
| Boot / SIM loaded | `getIccCardStatus` (UiccController) → app init | partial | SIM app state machine |
| SIM loaded | `setPhonebookReady` (MtkSIMRecords) | **no** | modem waits for phonebook-ready? (check) |
| SIM loaded | `reportStkServiceIsRunning` (CatService) | the headless agent answers every proactive command; the running report (103) exists as `AT+FLIPSTK=1` but is not sent at boot | SIM Toolkit commands queued |
| SIM loaded / settings | `setDataProfile`, `setInitialAttachApn` (MtkDcTracker) | via AT equivalents | — |
| Data SIM | `setDataAllowed` (PhoneSwitcher) | yes | — |
| Settings / roaming | **`setRoamingEnable`** (MtkGsmCdmaPhone: MTK data-roaming rules to the modem) | **no** | modem roaming policy undefined (cost!) |
| Service state | **`setServiceStateToModem`** (MtkServiceStateTracker) | **no** | modem-side service-state sync (MTK) |
| Invalid SIM | `setInvalidSimInfo` / `unSetInvalidSimInfo` (MtkSST, WorldPhoneOm) | no | rejected-SIM handling |
| LTE restrictions | `setRemoveRestrictEutranMode` (MtkDcTracker) | no | LTE may stay restricted after some rejects |
| World phone | `setResumeRegistration` (WorldPhoneOm), `reloadModemType`/`storeModemType` | no | world-mode registration pause never resumed (check if world phone active: `+ECSRA`) |
| Carrier pack | `setVendorSetting` (CarrierExpressFwkHandler, BipService), **`restartRILD`** (CarrierExpressFwkHandler) | CXP_SBP file | vendor setting sync after a pack switch |
| Screen/charging/power-save | **`sendDeviceState`, `setUnsolResponseFilter`** (DeviceStateMonitor) | **yes** (exact stock policy; [device-state](../platform/device-state.md)) | **battery**: modem keeps reporting signal/cell while screen off |
| Signal criteria | `setSignalStrengthReportingCriteria`, `setLinkCapacityReportingCriteria` | no | URC volume / battery |
| SMS storage | **`reportSmsMemoryStatus`** (MtkSmsStorageMonitor) | **yes** (request 102 with fault recovery) | network not told when storage is full/free → SMS loss or hold |
| SMS | `getSmscAddress` (on demand) | partial | — |
| Cell broadcast | `setGsmBroadcastConfig`/`Activation`, `setEtws`, `setGsmBroadcastLangs` | **yes** (requests 90/91 through `AT+FLIPCB`, ETWS primary 3010; [D](../telephony/D-emergency-alerts.md)) | no emergency alerts |
| Emergency | `setEmergencyCallbackMode`, `exitEmergencyCallbackMode`, `triggerModeSwitchByEcc`, `testingEmergencyCall` | **partly**: emergency dial through 151 (routing 0) and callback-mode state and exit; no real emergency call tested; SMS callback mode per [N](../telephony/N-sms-callback-mode.md) | emergency calls |
| TTY | `setTTYMode` / `queryTTYMode` | no | regulatory (RTT/TTY) |
| Shutdown | `requestShutdown` (ServiceStateTracker), `deregisterImsWithCause(1)` (ImsService), `setModemPower` (RadioManager) | **yes** (IMS dereg → radio off → SHUTDOWN, with deadlines) | modem state lost at power-off |
| IMS start | **`notifyImsServiceReady`**, **`setImsRegistrationReport`**, `turnOnIms`/`turnOnVolte…`, `setImsCfg`/`setModemImsCfg`, `setProvisionValue`, `setVoiceDomainPreference` (ImsService) | AT equivalents in flip-ims | IMS readiness handshake may be required for MT calls/SMS over IMS |
| IMS bearer | `setImsBearerNotification`, `responseBearerStateConfirm` | EIMSPDN 1 handled | — |
| IMS SS/XCAP | `setupXcapUserAgentString`, `runGbaAuthentication`, `getXcapStatus` | no | call forwarding/waiting settings over VoLTE fail (Gba) |
| IMS calls | `setCallIndication` (incoming approval) | yes (2016) | — |
| IMS SIP | `setSipHeader`, `setCallAdditionalInfo` | no | carrier-specific SIP headers (check OP12) |
| Data | `startNattKeepalive`, `pullLceData`, `getDataCallList` | partial | — |
| Modem crash | `notifyRegistrantsRilConnectionChanged`, `writeMetricsModemRestartEvent` (indications) | recovery through stock's reset path ([radio-recovery](../telephony/radio-recovery.md)) | a hung modem never recovered |

## Next for each "no"

For each remaining duty: the RIL request id (`docs/audit/rfx-ids.json`), the payload (the stock caller's arguments)
and the exact trigger from the smali, then the bridge sends it.

## Exact stock behaviour for the top "no" items (from smali + libmtk-ril.so)

| Duty | Stock trigger and payload | Modem form (stock RIL) |
|---|---|---|
| Device state / unsol filter (**battery**) | AOSP 11 `DeviceStateMonitor`: `sendDeviceState(type, state)` type 0 power-save, 1 charging, 2 low-data-expected (screen off, not tethering); `setUnsolResponseFilter(bits)` 1 signal strength, 2 full network state, 4 data dormancy, 8 link capacity, 16 physical channel config, 32 registration failure, 64 barring info → **0x20 (registration failure only) when the screen is off on battery**, all on when the screen is on or charging; on reset: charging, low-data, power-save sent + filter | RFX `SEND_DEVICE_STATE` 53030, `SET_UNSOLICITED_RESPONSE_FILTER` 51536 → `AT+ECSQ=0/1`, network-state URC reduction |
| SMS memory status | `MtkSmsStorageMonitor`: `reportSmsMemoryStatus(storageAvailable)` at SIM ready and on device-storage low/OK | `AT+EMEMS=1, <0|1>` |
| SIM Toolkit running | `CatService.updateIccAvailability`: when card state becomes PRESENT → `reportStkServiceIsRunning` | RFX 60026 |
| Service state to modem | `MtkServiceStateTracker.pollStateDone` after every poll: `setServiceStateToModem(voiceReg, dataReg, voiceRoamType, dataRoamType, rilVoiceReg, rilDataReg)` | `AT+ESRVSTATE=%d,%d,%d,%d,%d,%d` |
| Data roaming (**cost**) | `MtkGsmCdmaPhone.setRoamingEnable(int[])` from settings (no framework caller: UI-driven) | `AT+EROAMBAR=%d,%d,%d,%d,%d` / `AT+EROAMBAR?`; modem keeps per-APN-type barring flags (`wans_{default,mms,ims,supl,xcap,bip,ims_wlan}_roaming_barring_enable`). Action: query current, then bar default/supl data in roaming by default, keep IMS/MMS per carrier policy |
| Baseband version | `GsmCdmaPhone` boot → `getBasebandVersion` → `gsm.version.baseband` | `AT+CGMR` |

### IMS readiness (hidden buffering)

- `setImsRegistrationReport` → RFX `SET_IMS_REGISTRATION_REPORT` 53538 → `enableImsRegistrationReport` = `AT+CIREG=2`
  (flip-ims sends it: covered).
- **`notifyImsServiceReady`** (ImsService at start) → `librilfusion` `MtkRadioExImpl::notifyImsServiceReady` →
  **"Fire Pending indication"**: librilfusion buffers some IMS indications (external unsol ids 0xbe7=3047,
  0xc23=3107, 0xc24=3108, 0xc3b=3131) until the IMS client declares itself ready. If flip-rild's path delivers
  indications through librilfusion's HIDL layer, it must call the equivalent at IMS start, or those indications
  never arrive (same failure class as EAIC). **Mapped** (`ril-urc-map.json`): 3107 `TX_POWER_STATUS`,
  3108 `EMERGENCY_BEARER_SUPPORT_NOTIFY`, 3131 `VOPS_INDICATION` (3047 does not resolve in the main library).
  flip-rild receives URCs from libmtk-ril directly, not through librilfusion, so this buffering does not apply
  to it; what matters is that 3108 and 3131 are the network's "emergency calls over IMS supported" and "voice over
  PS supported" indications, the inputs stock uses to choose IMS or circuit-switched for an emergency call. The
  RIL makes that choice itself for request 151; they are worth logging (no payload interpretation needed).

## Exact request numbers and payloads (verified from the stock RIL)

`docs/audit/ril-request-map.json`: all 460 RIL number → RFX message pairs, obtained by executing the stock
`libmtk-ril.so` `RfxIdToMsgIdUtils::idToMsgId` under unicorn for 0..5999. Every number the bridge uses
matches (1, 23, 25, 27, 37, 41, 57, 60, 123, 129, 2016, 2082). AT forms below were read from the stock handlers.

| Duty | When (stock trigger, lean form) | Request: payload | What the stock RIL then does |
|---|---|---|---|
| **Unsol filter (battery)** | exact stock DeviceStateMonitor: base **0x20** (registration failure) always; signal 1 if screen on OR charging (OR always-signal); network 2/dormancy 4/LCE 8/phys-chan 16/barring 64 if screen on OR charging OR tethering OR car mode → screen off on battery = **0x20**, charging = 0x7F; MtkDeviceStateMonitor low-data follows `ro.vendor.mtk_fd_support`/`vendor.ril.fd.mode`/`persist.vendor.fd.*` | **139**: int[1] | off: `AT+ECSQ=0`, `AT+ECREG=0`/`ECGREG=0`/`ECEREG=0`, reduced `AT+EREG`/`EGREG`, `AT+PSBEARER=0`, `AT+EXLCE`, `AT+EBARRING=0`; on: the reverse (`AT+ECSQ=1`, `EREG=3`, `EGREG=3`, `ECREG=1`…, `PSBEARER=1`, `CEREG=3`). Without it the modem wakes the CPU for every signal/cell change in a pocket |
| Device state | screen off and not tethering: {2,1}, on: {2,0}; charger: {1,0/1}; battery saver: {0,0/1} | **138**: int[2] {type, state} | data side (fast dormancy) |
| Outer display signal bars | lid closed, filter 0: poll once when the outer clock refreshes | **19** SIGNAL_STRENGTH | – |
| SMS memory | at SIM ready, then on store free < 20 MiB → 0, > 50 MiB → 1 (hysteresis) | **102**: int[1] 1 = available | `AT+EMEMS=1,<0|1>` |
| Baseband version | boot, once | **51** → string | `AT+CGMR`; set `gsm.version.baseband` in the vendor property store (libmtk-ril reads it) and show in About |
| Service state to modem | after each registration change | **2130**: int[6] {voiceReg, dataReg, voiceRoamType, dataRoamType, rilVoiceReg, rilDataReg} (ServiceState 0 in/1 out/2 emergency/3 off; roam 0 none/1 unknown/2 domestic/3 international; ril* = CREG stat) | `AT+ESRVSTATE=%d,%d,%d,%d,%d,%d` |
| Data roaming bar | **only** when carrier config `mtk_key_roaming_bar_guard_bool` (stock: 310240 GID1 6230) | 2111: int[5] / get 2112 | `AT+EROAMBAR=…` / `AT+EROAMBAR?`. Normal "data roaming off" is ours: no data setup while roaming |
| SIM Toolkit running | only once a CAT handler answers every proactive command (1013) with a terminal response (70), otherwise the SIM waits | 103: none | – |
| Emergency numbers | listen | URC **1052** EMERGENCY_NUMBER_LIST (also `ril.ecclist*`) | – |
| ECBM | listen / exit | URC 1024 enter, 1033 exit; exit **99** | `AT+VMEMEXIT` |
| Cell broadcast (alerts) | SIM ready: config then activate | **90**: RIL_GSM_BroadcastSmsConfigInfo* [] {from, to, fromDcs, toDcs, selected}; **91**: int[1] 0 = activate; ETWS **2014**; language **2009**; URC **1021** new message, **3010** ETWS | per-country channel list ([D](../telephony/D-emergency-alerts.md)) |
| IMS registration report | IMS start (our supervisor) | 2097 | stock ImsService |
| Phonebook ready | after SIM records loaded | 2157 | low priority |


## Still not sent

Done: framework attach, device state and the unsolicited filter, SMS memory status, the shutdown sequence, emergency
dial and callback mode, cell broadcast, network time, VoLTE voicemail, SIM Toolkit answers. Not sent, in order of
value:
1. `setServiceStateToModem` (`AT+ESRVSTATE=...` after every service-state change): MediaTek keeps modem and host
   service state in step; the effect of its absence is unknown and it is cheap to send.
2. `getBasebandVersion` → the `gsm.version.baseband` property, which libmtk-ril itself reads.
3. `setPhonebookReady` at SIM loaded.
4. `setRemoveRestrictEutranMode`, `setSignalStrengthReportingCriteria` / `setLinkCapacityReportingCriteria` (URC
   volume), `setCellInfoListRate`, `setLocationUpdates`.
5. IMS extras: `setSipHeader` / `setCallAdditionalInfo` (carrier SIP headers), XCAP/GBA for supplementary services.
6. `setTTYMode` (regulatory, with RTT).
7. `setPreferredNetworkType` (73) and `setNetworkSelectionAutomatic` (46) at SIM load (below).
`setRoamingEnable` is not an automatic duty on this product (below).

### `setServiceStateToModem`, exact

`MtkServiceStateTracker.pollStateDone`, right after `notifyServiceStateChanged` (i.e. only when the service state
actually changed), calls `MtkRIL.setServiceStateToModem(a, b, c, d, e, f)`:

| # | Value | Scale |
|---|---|---|
| a | `mSS.getVoiceRegState()` | Android `ServiceState`: 0 in service, 1 out of service, 2 emergency only, 3 power off |
| b | `getCellularDataRegState()` | same scale, cellular data only (not Wi-Fi) |
| c | `mSS.getVoiceRoamingType()` | 0 not roaming, 1 unknown, 2 domestic, 3 international |
| d | `getCellularDataRoamingType()` | same |
| e | `getRilVoiceRegState()` | the raw registration value from the modem (0–5, 10–14 for emergency-capable variants) |
| f | `getRilCellularDataRegState()` | same, data domain |

Request **2130** `SET_SERVICE_STATE`, payload `int[6]` in that order → the RIL sends
`AT+ESRVSTATE=<a>,<b>,<c>,<d>,<e>,<f>`. The bridge has every input (registration polls for voice and data, roaming
from the registration value 5); it would be sent once per change, never periodically.

### `setPhonebookReady` and `getBasebandVersion`: low risk
- `setPhonebookReady` = request **2157**, `int[1]`. `RmcPhbRequestHandler::requestSetPhonebookReady` @0x245170
  sends **no modem command**: it only sets the property `vendor.gsm.sim.ril.phbready` to `true`/`false` and
  answers. Needed only when SIM phonebook access (ADN read/write through the RIL) is implemented.
- `getBasebandVersion` = request **51** → `AT+CGMR` (`RmcOemRequestHandler::requestBasebandVersion`); the
  framework then publishes the answer as `gsm.version.baseband`. Informational (About screen); the property can
  be set once from a single `AT+CGMR` at boot.
Numbers for the rest of the list, from `ril-request-map.json`: 76 SET_LOCATION_UPDATES, 110
SET_UNSOL_CELL_INFO_LIST_RATE, 148 SET_SIGNAL_STRENGTH_REPORTING_CRITERIA, 149
SET_LINK_CAPACITY_REPORTING_CRITERIA, 80/81 SET/QUERY_TTY_MODE, 2111/2112 SET/GET_ROAMING_ENABLE.

### `setRoamingEnable`: not an automatic duty on this product
- Request **2111**, payload `int[6]`: `{phone id, v1, v2, v3, v4, v5}` → `AT+EROAMBAR=<v1>,<v2>,<v3>,<v4>,<v5>`
  (`RmcNetworkRequestHandler::setRoamingEnable` @0x2113a8 rejects any other length); 2112 reads them back with
  `AT+EROAMBAR?`. These are the modem's per-category roaming bars (domestic/international voice, data, LTE
  data — the Sprint-style roaming menu).
- Callers in the decoded code: the pass-through wrappers (`MtkGsmCdmaPhone` → `MtkRIL`, `MtkTelephonyManagerEx`)
  and TCL's own `com.tct.telephony.roamguard.RoamingGuardManager` (a "roaming guard" that warns before roaming
  calls/data and exposes `setRoamingEnable` to the settings UI). That feature is gated by the carrier-config
  key `carrier_gcs_support_roaming_guard_bool`, which **no carrier file and no default in this firmware sets**
  (checked in the 532 stock carrier-config assets and the 514 defaults), so it is off for every carrier here,
  and no decoded component sends the request at boot.
- The data-roaming gate in force is the one flip-data sends
  (`AT+ECNCFG=<mobile data>,<data roaming>,…` with roaming 0) plus not setting up the default bearer while
  roaming. A read-only `AT+EROAMBAR?` on the phone shows whether the modem holds any additional bars.

### Preferred network type and selection mode after SIM load (not sent)
- Stock sends request **73 SET_PREFERRED_NETWORK_TYPE** once the SIM is loaded (value from settings, default
  `ro.telephony.default_network` = 9 here: LTE/GSM/WCDMA). The RIL stores it in `persist.vendor.radio.rilj_nw_type1`
  and `RtcRatSwitchController` replays it on every card-state change ("init RAT switch"). The bridge does not send 73,
  so the property is unset and the RIL uses its default RAF. Harmless on a cold boot with modem defaults; a
  candidate cause for "searching" after a mid-session SIM power cycle. Needs persistence to behave as
  stock across reboots.
- Stock sends **46 SET_NETWORK_SELECTION_AUTOMATIC** at SIM load when the mode is not automatic (45 queries it).
- Read-only checks on the phone: `AT+ERAT?`, `AT+COPS?` before and after a SIM power cycle.
- Evidence for 73 (stock framework, decompiled): `GsmCdmaPhone.handleRadioAvailable()` →
  `setPreferredNetworkTypeIfSimLoaded()` (telephony-common `GsmCdmaPhone.smali:1551`), and again from
  `MtkSubscriptionInfoUpdater` when the SIM records load; the value is the stored preferred mode, default
  `ro.telephony.default_network` (9). The RIL's handler returns early without a SIM ("setPreferredNetworkType:
  return directly because no sim"), so the right moment is SIM loaded, not radio power. Payload int[1]: one request
  in the bridge at SIM ready.

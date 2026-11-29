# B — Properties the framework used to set; C — IPC peers that don't exist

## B. Properties (offline pass; runtime trace required)

338 vendor-ish property names are referenced by the binaries/libraries we run (RIL, IMS, ccci, muxd, wmt,
fuelgauge, nvram); 280 are never set by stock build.prop, stock rc or our code. Many are set by the RIL
itself at runtime (fine). The dangerous ones are **set only by Android's Java framework** and read by
vendor code:

| Property | Reader | Android sets it from |
|---|---|---|
| `gsm.operator.numeric` | libmtkrilutils | ServiceStateTracker (current PLMN) |
| `gsm.sim.*` (state, num.pin/puk, preiccid_) | libmtk-ril | UiccController / SIM state |
| `persist.vendor.radio.airplane.mode.on` | libmtk-ril (`bootupSetRadioPower`) | airplane mode setting |
| `persist.vendor.radio.sim.mode` | libmtk-ril | SIM on/off setting (EFUN mask) |
| `vendor.ril.data.allow_data_slot`, `prefer_data_slot`, `preferred_data_mode` | libmtk-ril | default data SIM |
| `persist.vendor.radio.smsformat` | libmtk-ril | SMS settings |
| `ril.ecclist*`, `vendor.ril.ecc.service.category.*` | libmtk-ril | emergency number handling |
| `persist.vendor.radio.volte_state`, `wfc_state` | libmtk-ril | IMS settings |
| `persist.vendor.operator.subid` | ccci_mdinit | carrier pack (sbp_sub) |

Method (on the phone): run the propshim trace through boot, idle 5 min, call in/out, SMS in/out, MMS,
airplane on/off, modem reset; list every **get that returned empty/default**; set the framework-owned ones
from our stack.

## B resolved offline (full smali sweep)

Tool: stock jars/apks decompiled to smali (apktool, via AsenOsen/android-framework-jar-patching's
`jar_to_smali.sh` method): framework, services, telephony-common, mediatek-telephony-*, mediatek-services,
ims-common, mediatek-ims-common, TctGcsTeleService, ImsService, MtkTelephonyAssist, OP12TeleService (~34k
classes). Of the vendor-read properties, stock Java **references 75 and sets only 4**; the rest are set by the
vendor stack itself (Java only reads them). We must set exactly:

| Property | Stock setter | Our source |
|---|---|---|
| `gsm.operator.numeric` | framework TelephonyProperties (ServiceStateTracker) | registered PLMN from CEREG/COPS |
| `gsm.version.baseband` | framework TelephonyProperties | `AT+CGMR` / modem version |
| `ril.cdma.inecmmode` | framework TelephonyProperties | `false` (ECBM state; CDMA only) |
| `ro.vendor.mtk_external_sim_support` | mediatek ExternalSimManager | leave unset (feature off) |

Also: `ro.vendor.mtk_subsidy_lock_support` is not set on stock → MTK subsidy (carrier) lock feature off; with
`persist/simlock` empty, only the modem SIM-ME lock remains to check on the device ([H](H-partitions.md)).
Data: `java-vendor-props.json`.

## C. IPC peers (sockets / services) of the daemons we run

| Client | Wants | Status | Decision |
|---|---|---|---|
| `volte_ua` | `/dev/socket/volte_vt` (video-call service `vtservice_hidl`) | missing | video calling is off |
| `volte_ua` | `/dev/socket/wfca` (Wi-Fi calling agent `wfca`, stock class core) | missing | Wi-Fi calling is off |
| `gsm0710muxd` | `qemud` | emulator only | ignore |
| RIL HIDL (`mtkradioex@2.x`, `radio_op@3.0`) | clients (framework) | replaced by the RIL bridge | |
| audio HAL `IMTKPrimaryDevice` | client (AudioFlinger) | replaced by flip-audiod | |

The same scan applies to any daemon added later.

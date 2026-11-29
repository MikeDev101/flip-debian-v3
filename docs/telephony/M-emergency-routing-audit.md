# Emergency numbers and routing on the stock RIL

Read from the shipped binaries (`libmtk-ril.so`, `librilfusion.so`, `/vendor/etc/ecc_list*.xml`) and the stock
framework; addresses are in libmtk-ril unless noted. No emergency number has been dialled.

## How the RIL decides

| Question | Answer | Evidence |
|---|---|---|
| Who decides emergency vs normal for a "Condition 2" number? | **The RIL**, per number, at dial time: `RtcEccNumberController::getEmergencyCallRouting(number)` returns 0 not an emergency number, 1 emergency, 2 "special ECC" = **Condition 2 and SIM state ready (5)**. Without a ready SIM a Condition 2 number is routed as emergency | @0x1de8f0: walks its list (24-byte entries, number at +0, condition at +0x10), reads status key 0x25 (SIM state); `cmp r5,#5; cmpeq r4,#2` → return 2 ("is a special ECC"), else 1 |
| What does request 151 do with `routing`? | `isTesting` not 0 → **normal dial**. `routing` 1 → emergency. `routing` 2 → normal dial. `routing` **0 (unknown) → the RIL's own table decides**: emergency unless `getEmergencyCallRouting` says 2. Forcing 1 would override the Condition 2 rule (a 110/113/999-type number in China, Vietnam or Bangladesh with a SIM would go out as an emergency call); the Android 11 framework passes 0 for list entries, and so does this port | `RtcCallController::onHandleRequest` @0x27712e-0x27723a (log "isTesting=%d, eccRouting=%d, routing=%d, serviceCategory=%d..."); the normal path re-issues DIAL 52013 / IMS_DIAL 53541 with the same 12-byte RIL_Dial; the emergency path sends LOCAL_SET_ECC_SERVICE_CATEGORY 52042 then LOCAL_EMERGENCY_DIAL 52041 |
| Category | If the request carries category 0 the RIL fills it from its table (`getServiceCategory`) | @0x2773d0-0x2773ea |
| Does a plain DIAL of an emergency number become an emergency call? | Inside the RIL, for DIAL (10) and IMS_DIAL (2098), `handleDialAsEmergencyDial` checks the same routing: 1 → category set, re-issued as LOCAL_EMERGENCY_DIAL; 2 or 0 → ordinary dial. So only numbers in the RIL's own list are upgraded. **Raw `ATD` through request 60 bypasses all of this** (it never reaches RtcCallController) | @0x277c40 (ids 0xcb2d/0xd125, routing `cmp r7,#1`), caller @0x27708e |
| List sources and precedence | One merged list per slot, rebuilt on PLMN change, SIM state change, SIM recovery and the network ECC URC. Sources: network (`+CEN`), SIM (EF_ECC), `ecc_list.xml` + `ecc_list_<OP>.xml` filtered by PLMN, OEM property, framework-set, default (3GPP 22.101: 112, 911; without a SIM also 000, 08, 110, 118, 119, 999). `findAndMerge` merges same numbers; `removeNonEmergencyNumbers` @0x1e0a2c drops entries whose condition (+0x10) is 4 (log `[RtcEccNumberController] Remove <number>`) | `initEmergencyNumberSource`, `onPlmnChanged` @0x1df3c0, `onSimStateChanged`, `onSimRecovery`, `EccNumberSource::findAndMerge/getPriority` |
| Which operator file? | `XmlEccNumberSource::getConfigFilePath` reads `persist.vendor.operator.optr`; the carrier pack sets OP12 on Verizon-network SIMs, and the live list's four additions are exactly the four entries of `ecc_list_OP12.xml` | |
| Shipped Condition 2 entries | `ecc_list.xml`: 20 of 243 (for example 414 191/192/199; 452 113/114/115; 460 110/119/120/122/999; 466 01 110), OP01 8, OP02 5, OP09 5, OP18 3. **None for 310/311**: the US entries are `*911` and `#911`, Condition 1; OP12 (Verizon) has 4 entries, all Condition 1 | the XML files |
| When is URC 1052 sent? | `updateEmergencyNumber` always writes the properties `ril.ecclist<slot>` and `vendor.ril.special.ecclist`, but sends URC 52077 (= 1052) and the legacy string URC 52070 (= 3104 UNSOL_ECC_NUM) only once `mIsFwkReady` is set, i.e. 5 s after status key 0x6c ("connection state") turns true ([native-client-connection.md](native-client-connection.md)) | @0x1e020e-0x1e0234, property set @0x1e0224; `onConnectionStateChanged` @0x1df804 |
| What is exported? | `createEmergencyNumberListResponse` @0x1e0930 exports the controller's whole vector (`this+0xb4`, count `this+0xb8`) unfiltered, 24 bytes per entry, with the +0x10 word written as 0 (the Condition is **not** exported); `getEmergencyCallRouting` walks the same vector | `RfxEmergencyNumberListData` @0x19bec8 |

## Where the defaults come from

`DefaultEccNumberSource::update(bool simInserted)`, the only code that puts "112,911" (or the eight no-SIM numbers) into
the list, has one caller chain: `RtcEccNumberController::onCardTypeChanged` → `updateEmergencySourcesForAllSimStateChanges`
→ `updateForSimStateChanges` → `DefaultEccNumberSource::update`. So the defaults enter the list **only when the card
type changes after the controller is running**, as on a stock cold boot where the SIM is detected after the RIL is up.

A RIL started on a warm SIM (the bootstrap order) never sees that change: its list has only the four operator
additions (`*911`, `#911`, `922`, `*272911`; debug trace `[XML][0][update] START for plmn: 311480, isSimInsert: 0`),
and `getEmergencyCallRouting("911")` answers "not an emergency number". With the stock order
([Q](Q-ril-first-boot-order.md)) and recovery by modem reset ([radio-recovery](radio-recovery.md)), the list has all six
on this SIM (four additions plus 112 and 911).

On the stock framework (`TctEmergencyNumberTracker`, then the unmodified AOSP `EmergencyNumberTracker`): TCL's
`etc/tct_ecc_conf.xml` is not in any image, so every lookup falls through; once the radio list is non-empty, only the
radio list plus the `eccdata` database is consulted, and `TctGcsTeleService.apk` has no `eccdata` asset. So on stock
911 is an emergency number only because 1052 contains it.

## What this port does

`tools/telephony/emergency/ecc.c`, used by the RIL bridge:
- **Candidates = 3GPP defaults ∪ the RIL's additions.** 911 and 112 always, plus 000, 08, 110, 118, 119, 999 without
  a SIM; plus the 1052 list once it arrives (keeping network-provided categories), or, before that, the RIL's own
  `ril.ecclist` property, re-read at dial time. A candidate the RIL does not know is still sent as an emergency (routing
  0 and "not 2"), so candidates come only from the RIL and the 3GPP defaults, never from user or carrier text.
- A dialled candidate goes out as typed request 151 with **routing 0** and category 0; the RIL applies its own SIM,
  PLMN and Condition 2 rules and fills the category. Other numbers take the ordinary path.
- The bridge's own copy of the list lives in the backend process and starts empty after every backend restart; the
  RIL rewrites the property on each rebuild, so a SIM swap cannot leave stale candidates.
- Emergency callback mode state (URC 1024/1033) is reset when a backend starts (the modem repeats 1024 if the mode is
  still active).

Tests: the library's checks (addition-only lists, categories, no-SIM set) and the bridge's emergency tests against the
fake RIL. On the phone, read-only: 911, 112 and the carrier variants classified as emergency, 933 not; the radio's list
has 6 entries on this SIM; the RIL reports connected. Not proven: that the modem accepts LOCAL_EMERGENCY_DIAL issued
from this process, or anything about a real emergency call (it needs a carrier-arranged test). A 933 test call would
not prove emergency bearer routing and 933 is never added to the list.

To see the RIL's list sources on the phone without dialling: raise the vendor log level for `RtcEccNumberController` /
`EccNumberSource`, restart the backend once, and read `updateEmergencyNumber ... ecc list: ...`, the per-source
`[XML]...START for plmn: ..., isSimInsert: ...` lines and any `Remove <number>` lines; then restore level 5.

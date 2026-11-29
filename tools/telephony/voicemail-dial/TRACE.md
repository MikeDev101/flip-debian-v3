# Which number "hold 1" calls: the stock decision, traced

Queue item 12. Offline trace of the stock firmware decompiled under `build/logs/smali` (not in git;
see the stock-trace sources note) and the stock dialler `/system/priv-app/GcsDialer` (decompiled into the session
scratch directory; its English texts read with `aapt dump --values resources`). Only names, constants and call order
are recorded here. Line numbers are lines of the `.smali` files.

Abbreviations: `TCT` = `tct-telephony-common/smali/com/tct/internal/telephony/TctGsmCdmaPhone.smali`,
`SIMR` = `telephony-common/.../uicc/SIMRecords.smali`, `MTKSIMR` = `mediatek-telephony-common/.../uicc/MtkSIMRecords.smali`,
`CT` = `telephony-common/.../CallTracker.smali`, `DIAL` = GcsDialer `com/android/dialer/app/dialpad/DialpadFragment.smali`.

**Correction of the earlier draft of this file** (rechecked line by line
on 2026-11-17): it said the SIM number wins over the user's own setting. It is the reverse:
a number the user saved for this same SIM replaces the SIM's number (2.2). It also said the per-country
`voicemail-conf.xml` can lock the number; on this phone that file does not exist, so the step does nothing (3.3).
It had the BCD digits D and E wrong in its notes. Everything below was re-read from the code.

## 1. The user's side (GcsDialer)

- Long press on 1 (`DIAL` `onLongClick`, line 8040): acts only when the typed digits are empty or exactly "1"
  (line 8111). Then, if a voicemail number exists (`isVoicemailAvailable`, line 3078: the default outgoing account
  for `voicemail:` and `TelephonyManager.getVoiceMailNumber()` not empty) it calls voicemail (line 8254).
  Otherwise it shows a dialog:
  - airplane mode on: "To call voicemail, first turn off Airplane mode." (`dialog_voicemail_airplane_mode_message`,
    line 8214);
  - else: "To set up voicemail, go to Menu > Settings." (`dialog_voicemail_not_ready_message`, line 8233).
- Call key with the digits exactly "1" (`handleDialButtonPressed(Z)`, lines 2302-2335): if the voicemail number is
  not null it calls voicemail instead of dialling "1".
- How a held hardware 1 on the idle screen reaches the dialler (launcher) was not traced.

## 2. The number (TCT `getVoiceMailNumber`, line 751; GSM phone type, which LTE is)

1. **SIM**: `IccRecords.getVoiceMailNumber()` (line 807), the `mVoiceMailNum` of section 3. No SIM records: "".
2. **User setting, for this SIM only**: if the IMSI saved with the user's number (`getVmSimImsi`, line 818,
   preference `vm_sim_imsi_key`) equals the current IMSI, the preference `vm_number_key<phoneId>` (lines 851-876,
   default null) **replaces** the SIM's number, whatever the SIM had (also when the saved value is empty).
3. **Carrier config, only if still empty** (from line 1005): `default_vm_number_string` if non-empty; then, only while
   `ServiceState.getRoaming()` (line 1043): `default_vm_number_roaming_and_ims_unregistered_string` if non-empty
   and IMS is not registered (line 1059), else `default_vm_number_roaming_string` if non-empty. A roaming value
   replaces the default; it never replaces a SIM or user number.
4. **Own number, only if still empty**: `config_telephony_use_own_number_for_voicemail_bool` (line 1116) ->
   `getLine1Number()` (EF_MSISDN).
5. **Own number without country code (TCL), only if still empty**: `config_telephony_nocountry_number_for_voicemail_bool`
   (line 1163): the own number parsed with the country of `getCountryIso()`, or of the IMSI's MCC when that is empty;
   valid -> `NATIONAL` format without separators (line 1297); parsed but not valid -> ""; parse error -> the own
   number unchanged.
6. Nothing: "" (then the dialler shows the dialog of section 1).

The CDMA preference `vm_number_key_cdma` (line 944) is used only when the phone type is not GSM; not on this phone.

## 3. The SIM's number (`mVoiceMailNum`)

1. **EF_MBI** (0x6FC9) record 1 is read only for a USIM application whose service table offers MBDN
   (`MTKSIMR fetchMbiRecords`, lines 1606-1650). Byte 0 is the mailbox index; 0 and 0xFF mean none
   (`MTKSIMR` lines 8215-8245; base class `SIMR` around line 6048).
2. Valid index -> **EF_MBDN** (0x6FC7) record <index>, extension EF_EXT6 (0x6FC8) (`MTKSIMR` line 8269).
3. Invalid index -> the **CPHS mailbox** (0x6F17) record 1, extension EF_EXT1 (0x6F4A), only when
   `isCphsMailboxEnabled()`: EF_CPHS_INFO byte 1 has both bits 0x30 (`SIMR isCphsMailboxEnabled`; `MTKSIMR` after
   line 8290).
4. EF_MBDN unreadable or empty -> the CPHS mailbox is read next (`SIMR` lines 5870-5940: on the MBDN event, an
   error or an empty record loads 0x6F17 record 1).
5. Paths (corrected 2026-11-17 18:55: the MediaTek override wins on this phone). On a USIM the handler
   is `MtkUsimFileHandler`: its `getEFPath` maps 0x6F13-0x6F18 (CPHS, incl. CPHS_INFO 6F16 and the CPHS mailbox
   6F17) to **`3F007F20`** (`mediatek-telephony-common/.../MtkUsimFileHandler.smali`, Java line 75); ids it does not
   list fall through to `UsimFileHandler`, so 0x6FC5-0x6FCB (MBI, MBDN, EXT6) and 0x6F40 (MSISDN) are under
   `3F007FFF`. On a 2G SIM all of them are under `3F007F20` (`SIMFileHandler`).
6. Record format (ADN): alpha tag, then 14 bytes: number length (with the TON byte; 0xFF = empty; > 11 = empty),
   TON/NPI (international adds '+'), 10 BCD bytes, capability, extension record. BCD digits A-E are `*#,N;`
   (`PhoneNumberUtils.BCD_EF_ADN_EXTENDED`).

Not traced: whether MediaTek's handler of the MBDN-done event adds a CPHS-enabled condition to step 4; what a 2G
SIM or a USIM without the MBDN service reads instead of EF_MBI (the tests assume the CPHS mailbox, gated as in
step 3); the exact '+' placement for international numbers that start with `*` or `#`.

### 3.3 The per-country file
`SIMR onAllRecordsLoaded` (line 6851) calls `setVoiceMailByCountry` (line 7806): if `/system/etc/voicemail-conf.xml`
lists the operator, its number replaces the SIM's and is locked. **That file is not in this phone's system image**
(`debugfs ls /system/etc` on `stock/system/system.img`: no such file), so on this phone the step does nothing.

## 4. Dial-string replacement (every dialled string, not only voicemail)

`CT convertNumberIfNecessary` (line 257), called by `GsmCdmaCallTracker`, `MtkGsmCdmaCallTracker` and
`ImsPhoneCallTracker` for every dial: `dial_string_replace_string_array` (line 302) entries `from:to`, split with
Java's `split(":")` (trailing empty parts dropped; fewer than two parts: skipped). Only when the dialled string has
at least 3 characters (line 363). The first entry whose `from` equals the whole dialled string wins:
- empty `to`: nothing is replaced;
- `to` ending in `MDN` (line 442): the own number; if it starts with '+' it is used as-is (the prefix is dropped),
  else prefix + own number; with no own number nothing is replaced;
- otherwise `to`.
The log text in that method says "Roaming" but the method has no roaming condition.

## 5. Which carriers use what (stock carrier configuration, 532 files in `tools/telephony/carrierconfig/stock/assets`)

- `default_vm_number_string`: 17 files (for example Verizon and Xfinity `*86`, Telstra `+61101`).
- `config_telephony_use_own_number_for_voicemail_bool` true: Sprint, Virgin Mobile, Boost Mobile.
- Roaming variants and the TCL no-country key: no file sets them.
- `dial_string_replace_string_array`: Verizon and Xfinity (`*86:+1MDN`, `*611:<care number>`).
Every other carrier relies on the SIM (EF_MBDN or the CPHS mailbox). Values per SIM come from the existing exact
resolver `tools/telephony/carrierconfig/carrier_config.py`, which the carrier runtime already runs.

## 6. Voicemail waiting is not a destination

Voicemail-waiting state (IMS URC 3098 message-summary, SMS indication, EF_MWIS, CPHS 0x6F11; our
`/var/lib/flip/voicemail` from `tools/telephony/voicemail/`) says whether messages wait and how many. No stock path
above reads it, and the IMS body can carry the account URI of the mailbox, which is not the number stock dials.
So it must never select the number: `voicemail_number.py` takes no such input, and a test enforces that.

## 7. Reading the files: service bit, record length, CPHS fallback (checked 2026-11-17 18:55)
Files under `telephony-common/.../uicc/`.
- **MBDN service bit:** `UsimServiceTable.isAvailable(MBDN)` passes the enum ordinal (MBDN = 0x2e = 46,
  `UsimServiceTable$UsimService.smali:736`) to `IccServiceTable.isAvailable(int)`: byte `46/8 = 5`, bit
  `46%8 = 6`, mask **0x40** (service number 47 in 1-based spec terms). A table shorter than 6 bytes makes the
  service **unavailable** (logged "isAvailable for service ... fails"), not an error.
- **Linear-fixed read (`IccFileHandler.loadEFLinearFixed`, :1284):** GET RESPONSE (0xC0) with p3 = 15
  (`GET_RESPONSE_EF_SIZE_BYTES`, the legacy 2G response layout, which the vendor RIL must supply for USIM files
  too), on the file's path (`getEFPath`) and the application's AID. The response must have byte 6 = 4 (EF) and
  byte 13 = 1 (linear fixed), else `IccFileTypeMismatch` (:760-792). Record length = byte 14; record count =
  file size (bytes 2-3) / record length. Then READ RECORD (0xB2), p1 = record number, p2 = 4 (absolute),
  p3 = that record length (:820-850). A single-record read does not check the number against the count: an
  out-of-range mailbox index is refused by the card and arrives as an exception.
- **Failure on EF_MBDN = fallback, not "no mailbox":** any exception or an empty record on the MBDN event loads
  the CPHS mailbox next (`SIMRecords` 5870-5940, section 3). So a timeout or refusal reading 6FC7 must lead to the
  CPHS path, never to "the SIM has no mailbox".
- **CPHS path:** EF_CPHS_INFO 0x6F16 is transparent (GET RESPONSE, then READ BINARY of the file size);
  `isCphsMailboxEnabled` = byte 1 & 0x30 == 0x30. The CPHS mailbox is 0x6F17 record 1 (linear fixed, same
  record-length rule), extension EF_EXT1 0x6F4A. Both are under **3F007F20** on a USIM too: the MediaTek override
  `MtkUsimFileHandler.getEFPath` maps 0x6F13-0x6F18 there (Java line 75; corrected 18:52; my first
  version said 3F007FFF from the AOSP `UsimFileHandler`, which this phone does not use for these ids).
- **ADN record parsing (`AdnRecord`):** the record length from GET RESPONSE decides where the 14-byte footer
  starts (alpha tag = length - 14 bytes). `decode_adn()` in `voicemail_number.py` takes the whole record and
  uses its last 14 bytes, which is the same rule.

## 8. SIM_IO dispatch in the stock RIL

Offline trace, 2026-11-17, for the 19:02 trial (EF_UST GET RESPONSE answered in 165 ms; the READ BINARY that
followed on the same file got no callback in 2.4 s). Nothing was run on the phone. Framework citations are lines
of the `.smali` files (Java `.line` in brackets); vendor citations are virtual addresses in
`build/android-rt/vendor/lib/` (Thumb, disassembled with objdump's force-thumb mode, PLT and literal strings
resolved). Only names, constants and call order are recorded.

**Finding, in one line:** the stock HAL never hands the vendor a non-NULL empty `data` string, and the vendor's
READ BINARY / READ RECORD loop only terminates when `data` is NULL. With `data = ""` it resends the same
`AT+ECRLA` read forever and never sends the callback. GET RESPONSE ends by a different branch, which is why
C0 worked and B0 did not.

### 8.1 Framework side: what stock sends (telephony-common, `uicc/IccFileHandler.smali`, `RIL.smali`)
- **C0** `loadEFTransparent(int, Message)` (:1478-1513 [Java 342-345]): command 0xC0, the file id,
  path `getEFPath(fileid)`, p1 0, p2 0, p3 15, **data null, pin2 null**, aid `mAid`; reply event 4
  (`EVENT_GET_BINARY_SIZE_DONE`, :36).
- **B0** `handleMessage`, event 4 (:960-1035 [Java 568-595]): after checking that the response describes an EF
  that is transparent (:583-587 [Java 583-587]), command 0xB0 with the same file id and `getEFPath`, p1 0, p2 0,
  p3 = `getDataFileSize(response)` (bytes 2-3, :1002), **data null, pin2 null**, aid `mAid`; reply event 5
  (`EVENT_READ_BINARY_DONE`, :46).
- The MediaTek subclass changes neither: `MtkIccFileHandler.handleMessage` takes only events 0x64-0x67 and
  hands every other event to the base class (`mediatek-telephony-common/.../uicc/MtkIccFileHandler.smali`
  :104-140, switch table :846-852). Its own B0 (event 0x65, :650-678) also passes null data and pin2.
- `RIL.iccIOForApp` (`RIL.smali` :15635-15830 [Java 1963-1998]): request 0x1C (28); builds the HIDL
  `IccIo` with `convertNullToEmptyString` on path, data, pin2 and aid (:15790, :15806, :15813, :15820), then
  `IRadio.iccIOForApp(serial, IccIo)` (:15830). `convertNullToEmptyString` (:3613 [Java 743]) maps null to "".
  `MtkRIL` has no `iccIOForApp` override (no `iccIOForApp` in `MtkRIL.smali`). So null and "" are the same
  thing by the time the request leaves Java: an empty `hidl_string`.

### 8.2 HAL: empty strings become NULL (`librilfusion.so`)
- `RadioImpl::iccIOForApp` (0x467f0): `addRequestToList(serial, slot, 28)` (0x46822), then four
  `copyHidlStringToRil(dest, src, pRI, allowEmpty = false)` calls: path to struct offset 8 (0x46858),
  data to 24 (0x4687a), pin2 to 28 (0x46890), aid to 32 (0x468a6). It then calls the vendor
  `onRequest(28, &RIL_SIM_IO_v6, 36, pRI, slot)` (0x468b0-0x468c4).
- `copyHidlStringToRil(..., bool)` (0x435d0): when `size() == 0` and `allowEmpty` is false it stores **NULL**
  and returns success (0x435e2-0x435e8). The three-argument form (0x43674) passes `allowEmpty = false`.
- Result: on every stock read the vendor library receives **data = NULL, pin2 = NULL**, path and aid as
  non-empty strings. A non-NULL empty data or pin2 never reaches `libmtk-ril.so` from the stock framework.
  Our adapter calls the same `onRequest` with the same 36-byte struct, but bypasses this conversion.

### 8.3 The RFX parcel keeps NULL and "" apart (`libmtk-ril.so`)
- `RfxSimIoData::RfxSimIoData(void *, int)` (0x19806c): allocates a 36-byte copy, copies the integers, and
  duplicates path, data, pin2 and aid with `asprintf("%s")` **only when the pointer is non-NULL** (tests at
  0x1980a8, 0x1980c6, 0x1980d6, 0x1980e6). NULL stays NULL; "" becomes a heap "". So the distinction asked
  about survives into the modem-side handler. (The registration symbol
  `s_init_valRfxSimIoDatadispatchRFX_MSG_REQUEST_SIM_IO` ties request 51011 to this class; the exact
  `onRequest` to data-factory path was not followed instruction by instruction. The conclusion does not depend
  on it: a direct pointer would preserve NULL as well.)
- Telcore: `RtcCommSimController::onHandleRequest` (0x196a7c, switch base 51004) sends 51011 to
  `onHandleSimIoRequest` (0x196b1e), which logs, checks phonebook files (`RtcPhbSimIoController`) and otherwise
  forwards with `requestToMcl` (0x196a2a / 0x196a48).
- Modem side: `RmcCommSimRequestHandler::handleRequest` (0x17de14, switch base 51004, `tbh` entry 7 -> 0x17df12,
  veneer 0x2d8420) tail-calls **`RmcCommSimRequestHandler::handleSimIo`** (0x17f2bc). The request struct is
  read from the message's data object (0x17f2d8-0x17f2dc) and stays in one register for the whole function.

### 8.4 `handleSimIo`: shared steps, then the divergence
Shared by C0 and B0:
1. aid and data are wrapped in `String8`s with NULL replaced by "" (0x17f2f6-0x17f318); the AID selects an app
   type with `queryAppTypeId` (0x17f34e; unknown -> error 6), then `serviceActivationStatus` (0x17f366; 0 ->
   error 6) and a SIM-state time check (0x17f374-0x17f388; -> error 41).
2. pin2 is sent as `AT+EPIN2="..."` only when non-NULL **and** non-empty (0x17f38c-0x17f3d6). pin2 "" and NULL
   behave the same.
3. Path: if it contains `3F00`/`3f00` the first four characters are dropped (0x17f4f2-0x17f538), so our
   `3F007FFF` goes out as `"7FFF"`; the stock `UsimFileHandler.getEFPath` gives `3F007FFF` for 6F38 (`telephony-common/.../uicc/UsimFileHandler.smali`
   :81, :93), the same string. Paths with
   `7F25` are refused for a CDMA card switched into SIM mode (0x17f5a4-0x17f602).
4. Channel: `AT+ESIMAPP=<app type>,0`, second integer of `+ESIMAPP:` (0x17f636-0x17f6c6); 255 -> error 51,
   no answer -> error 43. C0 succeeded with the selected AID, so the AID-to-channel lookup works.
5. Log line `SIM_IO(%d, %d, %d, %d, %d, %d, %s)` once per request (0x17f706).
6. The command is `AT+ECRLA=<app type>,<channel>,<command>,<file id>,<p1>,<p2>,<p3>` with `,` and `,"<path>"`
   appended (0x17f83c-0x17f86a), sent with `atSendCommandSingleline(..., "+ECRLA:")` (0x17f87a). No `+CRSM`,
   `+CRLA` or `+CGLA` is used on this path. A failed command -> error 43 (0x17f896, 0x17fa20).
7. The answer `+ECRLA: sw1,sw2[,"hex"]` is parsed (0x17f8a2-0x17f90c); the hex is appended to an accumulator.

Where C0 and B0 part:
- **Building.** C0 (and 0xF2): p3 < 1 becomes 15 internally, and the AT command always carries **p3 = 0**
  (0x17f70c-0x17f722, 0x17f762-0x17f77e). B0/B2: if the data `String8` is **empty** (0x17f780) the read builder
  at 0x17f9d4 is used: p1/p2 from the running offset, length = min(remaining, 256) with 256 sent as 0
  (0x17f9d4-0x17fa1c). Only a **non-empty** data string with a non-NULL pointer takes the write builder, which
  also subtracts the chunk from "remaining" while building (0x17f7ce-0x17f838).
- **After the answer.** C0 goes straight to the result (0x17f916-0x17f91c -> 0x17f93e -> 0x17f972, which sets
  remaining to 0). B0/B2 go to the chunk bookkeeping at 0x17f948, which decides read or write by the **raw
  `data` pointer** (`[struct+24]`, loaded at 0x17f94c): NULL -> remaining -= chunk, offset += chunk (read);
  non-NULL -> keep remaining and offset (write, already advanced while building). The loop repeats while
  remaining > 0 (0x17f9a6 -> 0x17f75c).
- **The defect our arguments hit.** With data = "" the builder sees an empty string (read builder, no
  decrement) and the bookkeeping sees a non-NULL pointer (write bookkeeping, no decrement). Remaining stays at
  p3 > 0, so the same `AT+ECRLA=<app>,<channel>,176,28472,0,0,<p3>,,"7FFF"` (file id in decimal, 28472 = 0x6F38) is sent again, and again, with nothing between
  the iterations. The result object and `responseToTelCore` (0x17fa60-0x17fa96, 0x17f478) are only reached after
  the loop, so the callback never comes. The loop resends READ BINARY (176) only; it never becomes an update.
  The accumulator grows by 2·p3 characters per round. The SIM request thread stays inside the loop until the
  RIL process ends, which fits the evidence: CLCC (another channel) still answered, B0 did not.
- The same holds when the answer has no data field at all (0x17f92c-0x17f93a: non-NULL data -> back to the loop
  test). That also catches **C0** when the card answers with only a status word (for example a missing file),
  because C0's remaining is 15 > 0. The 18:49 trial (6FC7 GET RESPONSE timed out after 6F38's succeeded) is
  **consistent** with this, but the card's status word for 6FC7 is unknown, so it is not proven.
- Status-word mapping after the loop (0x17fa44-0x17fa5e): sw 00 00 -> error 6; sw 69 82 -> error 54; anything
  else -> success with sw1, sw2 and the hex. The callback payload is `RIL_SIM_IO_Response`
  (`RfxSimIoRspData`, 12 bytes: sw1, sw2, string), which matches the adapter's `struct sim_io_result`.

### 8.5 The adapter's arguments
The candidate built for the 19:02 trial (SHA-256 4a3740ed…, tree under ignored `build/logs/validation/
bounded-sim-io-h1c84yju/`; same code as reverted commit 1742370) starts every read with
`struct sim_io_request io={.data="",.pin2=""}` (`build/tools/flip-rild.c:848`; 1742370 `:825`) and passes
the selected AID and `3F007FFF` for 6F38. Its host fake **requires** data and pin2 to be non-NULL empty
strings and errors otherwise (`:1249-1250`; 1742370 `:1169`), so the host test enforces exactly the value
stock never sends. Command, file id, path, p1, p2, p3 and aid match stock; data is the only argument that
changes the vendor's behaviour (pin2 "" and NULL are handled alike, step 2).

### 8.6 Recommendation (adapter side)
1. Send what the stock HAL sends: **data = NULL, pin2 = NULL** for C0, B0 and B2 (and NULL for an empty aid
   or path, as `copyHidlStringToRil` would). Keep the selected AID and the existing paths.
2. Change the host fake to require `io->data == NULL && io->pin2 == NULL`, and to model the vendor rule: a B0/B2
   (or a data-less C0 answer) with non-NULL data never completes, so a regression shows as a timeout. Mutation
   check: putting `""` back must fail the suite.
3. B0 length: stock reads `getDataFileSize` (bytes 2-3 of the 15-byte C0 answer) in one request; the vendor
   splits above 256 bytes itself. The candidate's verifier already does this.
4. A timed-out SIM I/O cannot be assumed to end later: with this defect the vendor thread never returns and
   keeps the SIM channel. Keeping the token (as the candidate does) is right; reporting SIM reads unavailable
   until the RIL restarts, rather than "busy", would describe the state honestly.

### 8.7 Acceptance on the phone (not run)
1. Host: the SIM read tests pass with the NULL rule; the `""` mutation fails them.
2. Install the candidate. `AT+FLIPSIMREAD=6F38,meta` -> sw1 144, 15 bytes. Then `6F38,data,<bytes 2-3>` ->
   a callback well inside the 2.3 s bound (comparable to C0's 165 ms), sw1 144, hex length = 2 × size.
3. Repeat the data read at once and query SIM status (request 1): both answer, so the SIM channel is free.
4. `6FC7,meta` on the same SIM -> a definite answer (FCP, or an error / status word for a missing file), not a
   timeout. If it still times out with NULL data, the C0 part of 8.4 is wrong for that file and needs the
   vendor log.
5. CLCC, registration and IMS unchanged; the radio process's RSS flat over ten reads (the old build's loop
   grows a buffer every round).
6. Direct proof of the old loop, if available: a vendor log from the 19:02 run that kept debug lines would show
   one `SIM_IO(176, ...)` line followed by repeated identical `AT+ECRLA=...,176,...` commands. Whether the
   bounded vendor log (`build/tools/android-logs.h`) keeps that level was not checked.

### 8.8 Not established offline
- Nothing above was observed on the phone; the loop is read from the disassembly only.
- The path from the vendor `onRequest` entry to the `RfxSimIoData` factory was not followed step by step
  (8.3 explains why the conclusion does not depend on it).
- `RtcCommSimController::handleSimIo` (0x1979a8) is a per-application cache of 10 entries for AIDs starting
  `A0000000871002`, matched on file id and path, with separate valid flags for C0 and B0; a hit answers without
  the modem. Who calls and fills it was not traced; a hit answers at once, so it cannot cause a missing callback.
- MediaTek's meaning of errors 51 and 54 (AOSP numbering differs in places) and how the modem copes with an
  unthrottled `AT+ECRLA` loop are not established.

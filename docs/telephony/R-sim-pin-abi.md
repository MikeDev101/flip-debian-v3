# SIM PIN and PUK on the stock RIL

Offline audit. Command strings are read from libmtk-ril (`RmcCommSimRequestHandler::handleSecurityOperation`,
`RmcGsmSimRequestHandler`, `RmcSimBaseHandler`); request numbers from docs/audit/ril-request-map.json. Payload
layouts are the AOSP radio 1.x layouts the stock HAL passes through (string arrays, `count * sizeof(char *)`,
same convention as the other string requests); the size checks were not each disassembled, so the element counts are
the AOSP ones until a round trip confirms them on the phone. The bridge's commands are in `build/tools/rild-simpin.h`;
the unlock and change screens are host-tested only.

| Action | Request | Payload (strings) | Stock AT | Response |
|---|---|---|---|---|
| Card / app state | 1 GET_SIM_STATUS | none | `AT+CPIN?` (with retry) | card status; app state PIN (2), PUK (3), READY (5); PIN1 state |
| Enter PIN | 2 ENTER_SIM_PIN | {pin, aid or NULL} | `AT+CPIN="<pin>"` | int[1] = attempts left; error PASSWORD_INCORRECT (3) on a wrong PIN |
| Enter PUK + new PIN | 3 ENTER_SIM_PUK | {puk, new pin, aid} | `AT+EPIN1="<puk>","<new>"` | int[1] = attempts left |
| Change PIN | 6 CHANGE_SIM_PIN | {old, new, aid} | `AT+CPWD="SC","<old>","<new>"` | int[1] = attempts left |
| PIN lock on/off | 43 SET_FACILITY_LOCK | {"SC", "1"/"0", pin, service class (stock: 7), aid (stock: the application's AID)} | `AT+ECLCK=<app>,"SC",<mode>,"<pin>"` | int[1] = attempts left |
| Is PIN lock on | 42 QUERY_FACILITY_LOCK | {"SC", "", service class (stock: 7), aid (stock: the application's AID)} | `AT+ECLCK=<app>,"SC",2` (also `AT+CLCK="SC",2`) | int[1] = 0/1 |
| PIN2 / PUK2 | 4, 5, 7 | as above | `AT+EPIN2="…"[,"…"]`, `AT+CPWD="P2",…` | not needed for the phone UI (fixed dialling only) |
| Attempts left, all four | (internal) | — | `AT+EPINC` → `+EPINC: <pin1>,<pin2>,<puk1>,<puk2>` (`getPinPukRetryCount`) | read-only; safe through the AT passthrough |
| Network/SIM lock code | 8 | {code} | `AT+CPIN="<code>"` | carrier unlock; out of scope |

State changes arrive as URC 1019 (SIM status changed); re-read with request 1. After a correct PIN the modem
initialises the SIM and the one-time signals described in P follow (card type, SMS ready), so the normal SIM-ready
path (carrier setup, radio settings) runs exactly as after a cold boot — no special case.

## Rules for the screen (stock behaviour and safety)
- Never send a PIN automatically or from a cache; only what the user typed, once per confirmation.
- Show attempts left before each try (from the last response, or `AT+EPINC` on entry). PIN: 3 tries, then PUK.
  **PUK: 10 tries, then the SIM is permanently dead** — ask for confirmation on every PUK attempt and refuse
  input that is not 8 digits (PIN: 4–8 digits) without sending it.
- RF stays on while locked: emergency calls must work from the PIN screen (emergency softkey → dialer limited
  to emergency numbers). Radio power never waits for the PIN ([Q](Q-ril-first-boot-order.md)).
- Dismissing the screen leaves the phone in emergency-only mode with a status-bar SIM-locked glyph; re-entry
  from Settings.
- Text on the screen stays minimal: title, digit field, attempts left as a number. No instructions.

## Host test hook
The fake RIL answers request 2 with pin "1234" with success and anything else with error 3, attempts going 3→0, then
the PUK state; request 3 with puk "12345678" gives READY. That covers the screen's whole state machine without a SIM.

## Exact stock contract (static reading; nothing sent to a SIM)

Sources: decompiled stock `UiccCardApplication` and `RIL` (framework), and the shipping `libmtk-ril.so`
(`RmcSimRequestEntryHandler`, `RmcGsmSimRequestHandler`, `RmcCdmaSimRequestHandler`, `RmcCommSimRequestHandler`,
`RmcSimBaseHandler`, `RfxSimStatusData`). Library addresses are virtual addresses.

### What the stock framework sends
| Call | Arguments, exactly |
|---|---|
| `queryPin1State` → `queryFacilityLockForApp` | facility `"SC"`, password `""`, **service class 7**, **`mAid`** |
| `setIccLockEnabled` → `setFacilityLockForApp` | `"SC"`, lock state, password, **service class 7**, **`mAid`** |
| `supplyPin` / `supplyPuk` / `changeIccLockPassword` | the code(s) and **`mAid`** |

`mAid` is the application identifier of that card application as reported in the SIM status. `RIL` turns a
null facility, password or AID into `""` (`convertNullToEmptyString`) before the HIDL call; the service class
travels as a number and reaches the native library as its decimal text.

### What the native library does with it
Request data is an array of string pointers: query `{facility, password, class, aid}`, set
`{facility, lock, password, class, aid}`. The library reads the AID from index 3 (query) or 4 (set) and
replaces a null pointer by `""`.

**Step 1, routing (`RmcSimRequestEntryHandler::onHandleRequest`, `0x194850`).** Three handlers are asked in
turn; the first that accepts gets the request. **If none accepts, the request is answered with error 43 and
the log line "Not support the request!"; no AT command is sent.** For the facility `SC` or `FD`:

| AID in the request | GSM-side handler (`0x191660`) | CDMA-side handler (`0x17adf0`) |
|---|---|---|
| starts with `A0000000871002` (USIM) or `A0000000871004` (ISIM) | **accepts** | declines |
| contains `A0000003431002` (CSIM) or `A000000000RUIM` | declines | **accepts** |
| **empty** | accepts **only if the card type has the plain-SIM bit (bit 0)** | accepts only if the card type has the CSIM or RUIM bit (bits 2, 3) |
| anything else | declines | declines |

So on a card that is a USIM without a CDMA application, **an empty AID is accepted by nobody and yields error
43 before the SIM is asked anything.** The third, common handler (`0x17dc64`) declines both lock requests
unless the facility string is empty, in which case it answers 44 itself. Other facilities (call barring) are
accepted without an AID check.

Requests 2, 3 and 6 (and the SIM status request) are different: the common handler accepts internal message
numbers 51004..51023 unconditionally, so **enter PIN, enter PUK and change PIN are never refused by AID
routing**, with or without an AID.

**Step 2, the handler (`handleQueryFacilityLock` `0x191a20`, `handleSetFacilityLock` `0x191f14`).**
- an empty facility, or an AID that `queryAppTypeId` does not know, → error **44**;
- set with an empty password → error **44** ("The password can't be empty");
- the modem application number comes from `RmcSimBaseHandler::queryAppTypeId(aid)` (`0x178ed0`):
  USIM AID → 1, ISIM → 0, CSIM → 2, RUIM → 4; an empty AID → by card type (plain SIM 3, USIM 1, CSIM 2,
  RUIM 4; 3 when the card type is not known yet);
- query sends `AT+ECLCK=<app>,"<facility>",2` and reads `+ECLCK:`; set sends
  `AT+ECLCK=<app>,"<facility>",<lock>,"<password>"`. **The service class is not part of either command.**
- result: CME 14 (SIM busy) is retried 13 times, 200 ms apart, then error 51; CME 11, 12, 16 → 3
  (password incorrect); 17 → 4; 2600 → 14; a command that could not be sent, and **every other modem error,
  → the default 43**.

**Error 43 therefore has exactly two origins:** (a) no handler accepted the request (routing, typically the
AID rule above), or (b) the modem refused `AT+ECLCK` with an error outside the mapped ones, or the command
could not be sent. The vendor log tells them apart: (a) prints "Not support the request!", (b) prints
"getFacilityLock Fail" or "simFacilityLock: default".

**PIN, PUK, change (`RmcCommSimRequestHandler::handleSecurityOperation`, `0x180ff8`).** Plain commands
`AT+CPIN="<pin>"`, `AT+EPIN1="<puk>","<new>"`, `AT+CPWD="SC","<old>","<new>"`; it also contains
`AT+CLCK="SC",2` and a retry-count read. `queryAppTypeId` is called only on a branch that asks the modem for
an application channel (`AT+ESIMAPP=<app>,0`). For that it takes the AID by the **size of the request data**:
8 bytes (two pointers: PIN) → the second string; 12 bytes (three pointers: PUK, change) → the third; any other
size → no AID. A null or empty AID is accepted there (application by card type). Which outcome of the PIN
command leads to that channel query was not read.

### SIM status reply (`RfxSimStatusData`, constructor `0x19837c`): 296 bytes on ARM32
| Offset | Field |
|---|---|
| 0, 4, 8, 12, 16 | card state, universal PIN state, **GSM/UMTS subscription application index**, CDMA subscription index, IMS subscription index |
| 20 | number of applications |
| 24 + 32·i (i = 0..7) | application i: type (+0), state (+4), personalisation substate (+8), **AID pointer (+12)**, label pointer (+16), PIN1 replaced (+20), PIN1 state (+24), PIN2 state (+28) |
| 280 | an integer (physical slot in the AOSP layout) |
| 284, 288, 292 | three string pointers (ATR, ICCID, EID in the AOSP layout) |

The three application fields before the AID and the three after it are copied as integers; AID and label are
deep-copied as C strings; the tail integer and three strings likewise. This is the AOSP `RIL_CardStatus_v6`
layout (280 bytes) followed by 16 bytes.

### What the bridge does
- It passes the AID of the application at the **GSM/UMTS subscription index** of the SIM status, as stock's
  `UiccCardApplication` does (for a USIM it starts with `A0000000871002`; the rest differs per card, so it is always
  read from the status). With that AID the GSM-side handler accepts `SC` requests on every card type; with an empty AID
  acceptance would depend on the card type.
- Service class 7, as stock (the shipping library does not put the class into the modem command for `SC`).

### Evidence boundaries
- Static reading. Which of the two origins of an error 43 applies is decided by the vendor log line.
- The card-type bits are taken from how `queryAppTypeId` and the two acceptance rules test them; the code
  that sets them was not read.
- Not read: which outcome leads to the `AT+ESIMAPP` query; the modem's own handling of `AT+ECLCK`.
- Nothing here was sent to a SIM. PUK entry is never to be tested on the live SIM.

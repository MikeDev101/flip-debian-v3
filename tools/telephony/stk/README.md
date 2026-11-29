# stk: SIM Toolkit (CAT) for flip-rild (C99, no dependencies, ~6 KB ARM)

`make test` (ASan/UBSan, 50 checks incl. 31.124-style vectors and 20 000 fuzzed commands), `make arm`.

## Wiring (RIL numbers from docs/audit/ril-request-map.json)

| Event | Do |
|---|---|
| SIM ready, handler running | request **103** REPORT_STK_SERVICE_IS_RUNNING (until then the SIM's commands are held) |
| URC **1013** proactive command (hex) | `cat_parse` → `cat_policy`: REJECT/ACK/STORE_MENU/REMOVE_MENU/LOCAL_INFO answer at once with request **70** (`cat_terminal_response*`); UI_* go to the GUI, which answers when the user acts (or `CAT_NO_RESPONSE` 0x12 on its timeout, `CAT_TERMINATED_BY_USER` 0x10 on Back/End, `CAT_BACKWARD` 0x11 on Back where the command allows it) |
| URC **1014** event notify | the modem already executes it (SEND SMS/SS/USSD/DTMF, REFRESH, timers): show its alpha text briefly if non-empty; never answer |
| URC **1015** call setup | confirm dialog with the alpha text → request **71** int[1] 1 accept / 0 reject |
| URC **1012** session end | close any SIM dialog |
| SIM menu item chosen | request **69** `cat_envelope_menu_selection(id, help)` |
| events from the stored SET UP EVENT LIST | idle screen shown → `cat_envelope_event(CAT_EV_IDLE_SCREEN)` once per list; key press after a USER ACTIVITY request → `CAT_EV_USER_ACTIVITY` once; language change → `CAT_EV_LANGUAGE` |

UI (DESIGN rules, no instructional text): SET UP MENU → a "SIM services" entry in the app menu titled with the
menu's alpha; DISPLAY TEXT → dialog (qualifier 0x80 = wait for the user, else clear after a few seconds or
`duration_ms`); GET INPUT → text field (`min_len`/`max_len`, digits only unless qualifier bit 0x01, masked if 0x04);
SELECT ITEM → list with `default_item`. Answer every command exactly once.

## Headless responder in the radio adapter (`build/tools/rild-stk.h`)

Where no screen answers a proactive command, it still gets a conformant answer so the SIM never waits on the phone:

| Command from the SIM | Answer |
|---|---|
| SET UP MENU | stored to `/run/flip/stk-menu` (0600; line 0 = title, then `id<TAB>text`), result OK; an empty menu removes the file |
| SET UP EVENT LIST, IDLE MODE TEXT, LANGUAGE NOTIFICATION, PLAY TONE, REFRESH | OK |
| PROVIDE LOCAL INFORMATION (date/time, language) | real values |
| DISPLAY TEXT, GET INKEY, GET INPUT, SELECT ITEM | "terminal currently unable to process command — screen is busy" (0x20 01): the SIM may retry; we never claim the user saw or answered anything |
| anything else (browser, channels…) | "beyond terminal capabilities" (0x30), as the stock CatService |
| call set-up confirmation (URC 1015) | declined (request 71, 0): nothing is dialled without the user |

- `AT+FLIPSTK=1` sends request 103 "STK service is running"; the RIL caches the SIM's commands until then, so
  nothing reaches the phone until this is sent.
- Single-string requests use `datalen = sizeof(char *)`, as stock `dispatchString` does (checked in librilfusion);
  the host fake asserts it.
- `cat_terminal_response_unable()` builds the "unable" answer; the URC callback is wrapped (`stk_unsolicited`).
- Tests: `patches/test_rild_stk.py`. On the phone, `AT+FLIPSTK=1` and `+FLIPSTK: command XX` events show the
  inserted SIM's commands. Answering "screen busy" makes some SIMs retry a welcome text a few times; they stop on
  their own.

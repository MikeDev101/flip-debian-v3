# Dial guard — threat trace (every way a call, text or service code can leave the phone)

Citations are `path:line` in the tree as it was traced; line numbers drift as the code changes.
Traced from the modem side outwards. Host-only reading; nothing was run on the phone.

## 1. The waist: what reaches the vendor RIL

`flip-rild` calls the vendor library through one function pointer, `ril->request(code, data, size, token, slot)`.
`ril` is set exactly twice: `build/tools/flip-rild.c:1580` (host fake) and `:1603` (phone, `RIL_Init`). Every call
site in the adapter (complete list, `grep -n "ril->request"`):

| Code | Meaning | Issued at | Originates? |
|---|---|---|---|
| **60** OEM_HOOK_STRINGS | raw AT line to the modem | `flip-rild.c:908` (every client line not handled above it), `rild-device-state.h:132` (`AT+ERFIDX=`) | **yes**: any `ATD…`, and any other raw command (see §2) |
| **151** EMERGENCY_DIAL | emergency call | `flip-rild.c:901` | **yes** |
| **25** SEND_SMS | text | `flip-rild.c:790` | **yes** (text) |
| **29** SEND_USSD | service code | `rild-ussd.h:142` | **yes** (USSD: can activate bundles, cost money, change the plan) |
| **71** STK call-setup decision | answer to the SIM's SET UP CALL | `rild-stk.h:97` → `:25` (always value 0 = decline) | only if non-zero |
| 70 / 103 | toolkit terminal response / service running | `rild-stk.h:89`, `flip-rild.c:862` | no (the SIM's SEND SMS/SS/USSD are run by the modem itself, §4) |
| 12 13 14 15 16 52 72 | hang up, hold, swap, merge, split, transfer | `rild-callctl.h:37-38` | no (act on existing calls) |
| 2016 | allow an incoming call to alert | `flip-rild.c:545` | no |
| 49 50 | DTMF in a connected call | `rild-dtmf.h:53,98` | no |
| 30 | cancel USSD | `rild-ussd.h:116` | no |
| 1 2 3 6 42 43 | SIM status, PIN/PUK, PIN lock (facility "SC" only, `rild-simpin.h:31`) | `rild-simpin.h:53,59` | no (but see R7) |
| 21 23 27 41 57 102 111 123 128 129 138 139 2082 37 90 91 99 11013 53014 53015 57556 | registration, power, data, SMS memory/ack, broadcast, callback-mode exit, data settings, modem data retry-count reset, SMS ready | `flip-rild.c:594,689,701,705,769,845,857,880,1028,1540,1543,1547`, `rild-data-retry.h:26`, `rild-device-state.h:133`, `rild-data-profile.h:125,172`, `rild-cb.h:76,81`, `rild-ecbm.h:38`, `rild-scbm.h:35` | no |
| 10 DIAL, 2098 IMS_DIAL, 2087 IMS emergency, 59 OEM_HOOK_RAW, 26/113 other SMS sends, 69/107 toolkit envelopes, 34/36 forwarding/waiting, conference/redial/SIP-URI dial | — | **not issued anywhere** at this snapshot | would be; refused while armed by default-deny (§6) |

So `ril->request` is the narrowest point every adapter path crosses, including paths added later.

## 2. How clients reach those requests (`command()`, `flip-rild.c:808-913`)

The socket (`/run/flip-modem.sock`, mode 0660, `flip-rild.c:963`) takes one line per connection; it must start
with `AT` (`flip-rild.c:937`). Typed handlers run first; **everything else falls through to raw request 60**
(`flip-rild.c:907-908`):

| Client line | Path | Notes |
|---|---|---|
| `ATD<x>` where `ecc_match` says emergency and `ecc_normalize` succeeds | 151 (`:890-904`) | `ecc_normalize` drops ` -().` and one trailing `;` (`tools/telephony/emergency/ecc.c:24-36`), so `ATD9-1-1;`, `ATD 911`, `ATD911` all become 911 |
| any other `ATD<x>` | raw 60 (`:907-908`) | includes `ATD911,1;`, `ATD911p`, `ATDT911;`, `ATD*31#911;`, `ATDL;` (redial last), `ATD>1;` (memory) |
| `ATd…`, `AT D…`, `ATE0D911;`, `AT+CSQ;D911` | raw 60 | **not** seen as a dial by `strncmp(text,"ATD",3)` (`:890`) |
| `AT+CDU=` (dial URI), `AT+CUSD=`, `AT+CMSS=`, `AT+CMGC=`, `AT+CCFC=`, `AT+CTFR=`, `AT+CECALL=`, `AT+CSIM=`, `AT+CLCK=`, any vendor command | raw 60 | the raw passthrough is a bypass of every typed path |
| `AT+CMGS=<n>,"<pdu>"` | 25 (`:885-889`, `:773-791`) | only this exact prefix; `AT+CMGF=1;+CMGS=…` goes raw |
| `AT+FLIPUSSD=<code>` / `=` / `?` | 29 / 30 / none (`:884`, `rild-ussd.h:95-158`) | |
| `AT+CHLD=…` | 12-16, 52, 72 (`:872`, `rild-callctl.h:17-46`) | |
| `AT+FLIPECC=<n>` | no request (`:826`, `:794-806`) | the dialler's emergency question |
| `ATA`, `ATH`, `AT+CLCC`, status | raw 60 | needed while armed |

Bootstrap frontend: **`flip-modemd` serves the same socket path** with a raw AT port
(`build/tools/flip-modemd.c:212-237`: one line → `write_to(command_fd, buf)`, no parsing; `"SMS "` lines are the
only thing refused, `:221`). It owns the socket in the bootstrap order (`build/rootfs-overlay/usr/local/sbin/flip-modem:121-131`)
until `flip-stock-radio` kills it (`flip-stock-radio:25`), and **stays the owner** if a later step fails
(`flip-modem:143` returns, `:160-161` die, without stopping it). It accepts `A/` (repeat last line), lower case,
chains. So it is a second waist and must be guarded too.

## 3. Who sends those lines

| Entry | Chain (citations) | Keys? | Script? |
|---|---|---|---|
| Dialler Call/OK | `build/gui/apps.c:704` → `dial_call` `:628` → `AT+FLIPECC` via `flip-modemd -c-` `:639-640` → `dial_checked` `:615` → `dial_classified` `:596` (emergency first, `:598`; `*#06#`/`*#07#` local `:599-600`; MMI routing `:612-613`) → `dial_voice` `:585` → `flip-call dial` `:593` → `flip-call:26-31` (`ATD<n>;`, `[+0-9*#]{1,40}`) → `flip-modem at` (`flip-modem:171-174`) → `flip-modemd -c` → socket | yes | yes |
| Idle digit keys / Call key | `apps.c:57-58`, `shell.c:917,1014` open the dialler prefilled; Call then as above | yes | — |
| Contacts "Call" | `contacts_app.c:92,170,212` → `apps_dial_number` `apps.c:732` → `dial_number` `:724` → `dial_call` | yes | — |
| Call history call-back | `apps.c:801-806` → `dial_number` | yes | — |
| Service codes | dialler MMI `apps.c:612` → `service_open`; `service.c:139` `AT+FLIPUSSD=<code>` | yes | yes |
| Texts | Messages → `flip-sms send` → `AT+CMGF=0`, `AT+CMGS=<n>,"00…"` (`flip-sms:109-111`); also `flip-modemd -s` (`flip-modemd.c:335-336`), `flip-modem sms-send` (`flip-modem:178-180`) | yes | yes |
| Picture messages | `flip-message:195` → `flip-mms send` (`tools/telephony/mms/flip-mms`) over the **data bearer**, not a RIL voice/SMS request | yes, if deployed | yes |
| In-call tones | `call_tones.c:79` `AT+FLIPDTMFSTART` | yes | — |
| Answer / hang up | `apps.c:148` `flip-call answer` (`ATA`), `flip-call hangup` (`ATH`) | yes | yes |
| Any raw line | `flip-modem at '…'` (`flip-modem:200`), `flip-modemd -c` | no | yes (root) |
| Radio setup | `flip-modem:136-153`, `flip-carrier`, `flip-ims:107-116`, `flip-radio-restore:34-35`: fixed non-originating commands (`AT+EFUN`, `AT+EAPNSET`, `AT+ECFGSET`, `AT+CGDCONT`, `AT+CRSM=176,…`, …) | no | yes |
| SIM toolkit | URC 1015 → decline (`rild-stk.h:97`) | no (SIM-driven) | — |

Speed dial and voicemail-on-hold-1 do not exist at this snapshot; any such key path ends in `dial_number`/
`flip-call`/the socket like the rows above, so it is covered at the waist without being listed here.

## 4. Paths that do not go through either adapter

1. **Direct modem ports**: `/dev/ttyC0`, `/dev/radio/pttycmd*` (owned by `gsm0710muxd`, `android-init-services.h:23-24`).
   No repository script writes to them except `flip-modemd` (grep). Any root process could. **Not guarded.**
2. **The modem/SIM on their own**: toolkit SEND SMS / SEND SS / SEND USSD are executed by the modem and only
   reported (URC 1014, `rild-stk.h:96`); the SIM can trigger them without a key. **Not guarded.**
3. **Data**: MMS (`flip-mms`) and any IP traffic use a data bearer (request 27 passes). **Not guarded.**
4. Vendor daemons (IMS stack, `ccci_*`, `muxreport`): not analysed beyond "they are not given dial commands by
   this system"; no `atci`-style AT server is started (`android-init-services.h:19-35`).

## 5. Lifecycle

| Event | What happens | Consequence for a guard |
|---|---|---|
| Adapter crash/timeout | `_exit(1)` (`flip-rild.c:511,640`); init restarts it (`android-init-services.h:23-24`, `restart=1`); recovery resets the modem first (`:39-46`) | in-memory state is lost → the armed state cannot live in the adapter |
| UI restart | `flip-session` restarts `flip-ui`; the UI holds no dial state that matters | a UI-side guard would vanish |
| Reboot | `/run` is a RAM disk; `/etc/flip` persists (`build/configure-rootfs.sh:56`, nothing deletes it) | the arming file must be on persistent storage |
| SIM change / new network | the RIL rebuilds its list; URC 1052 replaces ours (`flip-rild.c:600-605`); the property `ril.ecclist` is re-read only while no 1052 list exists (`rild-ecc.h:14-24`) | emergency numbers change under an armed run → the guard must consult the lists at dial time |
| Airplane / radio power | `AT+EFUN`/`AT+CFUN` (raw 60) and request 23 | independent of the guard; must keep working |

## 6. Emergency candidates

Our classifier (`ecc.c:68-90`): 911/112 always; 000 08 110 118 119 999 without a SIM; plus the radio list
(URC 1052) or, only while there is none, the RIL property. The RIL itself routes DIAL (10) of a listed number as
emergency, but **raw `ATD` through request 60 never reaches that logic** (`docs/telephony/M-emergency-routing-audit.md`,
table row "Does a plain DIAL…"). What the **modem** does with a raw `ATD112;`/`ATD911;` (3GPP 22.101 expects the
ME to recognise emergency numbers) is **not established in this repository**. Decision (conservative): while
armed, any string an emergency source might know is refused before the modem, and nothing short can pass at
all: a listed number needs 7..20 digits, exact match, digits only.

## 7. Path → reachable → guarded where → proof

Tests: `U` = `test_dial_guard.c` (400 checks), `R` = `test_dial_guard_rild.py`, `M` = `test_dial_guard_modemd.py`.

| # | Path | Keys | Guarded at | Proof |
|---|---|---|---|---|
| 1 | Raw `ATD` (normal number) → 60 | yes | shim, `dial_guard_at` | R `Armed.test_listed_numbers_reach_the_radio_unchanged`, `test_unlisted_numbers_and_look_alikes_never_reach_the_radio`; U `test_calls` |
| 2 | `ATD` emergency → 151 | yes | shim, code 151 always refused | R `test_emergency_candidates_never_reach_the_radio` |
| 3 | Look-alike dials (post-dial `,` `p` `w`, modifiers, `ATDL`, `ATD>`, `*31#`, separators, lower case, chains) → 60 | scripts | shim, strict `ATD<+digits>;` shape | R same two tests; U smuggling list (37 strings) |
| 4 | Other raw commands (`CDU`, `CUSD`, `CMSS`, `CCFC`, `CTFR`, `CECALL`, `CSIM`, `CLCK`, vendor) → 60 | scripts | shim, fixed safe-name list | R, U `test_raw` |
| 5 | Texts → 25 | yes | shim, PDU destination parsed | R `test_texts`, U `test_sms` |
| 6 | USSD → 29 | yes | shim, refused | R `test_service_codes_refused_and_cancel_still_works` |
| 7 | Toolkit SET UP CALL → 71 | SIM | shim, only decline (0) | R `test_toolkit_call_setup_is_declined_and_nothing_else`, U |
| 8 | Unused/future dial codes (10, 2098, 2087, 59, 26, 113, 69, 34…) | no | shim, default-deny (10 judged like a dial) | U `test_requests`; R `SourceShape.test_every_request_code_in_the_adapter_is_classified` |
| 9 | Bootstrap frontend raw line | yes (same socket) | `flip-modemd` `start_command`, same `dial_guard_at` | M `test_armed`, `test_invalid_policy…`, `test_arming…` |
| 10 | `flip-call dial` (dialler, contacts, history) | yes | via 1/2/9 | R `FlipCall.test_flip_call_reports_not_allowed` |
| 11 | Call control, answer, hang up, DTMF, status, radio setup | yes | pass (non-originating) | R `test_calls_in_progress_can_still_be_handled`; M bootstrap list |
| 12 | Restart / reboot / re-arm | — | file read at every request | R `test_restart_while_armed_stays_armed`, `test_arming_and_disarming_take_effect_without_restart`; M `test_arming…` |
| 13 | SIM change / new ECC list | — | shim reads radio list + property at dial time | R `test_new_emergency_numbers_from_a_sim_change_are_refused_at_once`, `ArmedWithPropertyList` |
| 14 | Unusable policy | — | fail closed | R `InvalidPolicy` (16 kinds), U parser cases |
| 15 | Phone build installs the shim | — | source check | R `SourceShape.test_guard_installed_on_both_branches_before_any_request` |
| 16 | MMS / data, direct tty, modem-run toolkit actions | MMS: yes | **none** | — (README residual risks) |

Count: 9 originating request paths (60-dial, 151, 60-other, 25, 29, 71, unused codes, bootstrap raw line,
data/MMS) plus 2 that bypass both adapters (direct ports, modem-run toolkit). 8 of the 9 are guarded; data/MMS
and the 2 bypasses are not.

## 8. Things in the existing code that looked unsafe or surprising

1. `flip-rild.c:890-896`: emergency routing is decided on the exact prefix `ATD` and a successful
   `ecc_normalize`. `ATd911;`, `ATD911,1;`, `ATDT911;`, `ATD911p` are not recognised and go out as **raw ATD via
   request 60**, which skips the RIL's emergency procedure (bearer, category, callback mode). The dialler cannot
   produce these (`flip-call:27` regex), raw clients can. Normal-mode defect, independent of the guard.
2. `flip-rild.c:907-908`: every unrecognised `AT…` line goes raw to the modem; it bypasses the SMS and USSD
   handlers (`AT+CMGF=1;+CMGS=…`, `AT+CUSD=…`) as well as the dial classification.
3. `flip-modemd.c:212-237`: the bootstrap frontend forwards anything (including `A/`) and can stay the socket
   owner after a failed start (`flip-modem:143,160-161`).
4. `ecc.c:87` / `rild-ecc.h:16`: once a radio list exists the RIL property is ignored, so a number only the
   property lists becomes an ordinary raw dial (by design per the audit doc, but worth knowing).
5. `flip-call:27` accepts `*` and `#`: `flip-call dial '**21*<number>#'` registers call forwarding through raw
   ATD. The dialler blocks it (`apps.c:613`), scripts do not.
6. `flip-rild.c:900` logs `+FLIPCALL: emergency dial` before the request is made, also when it then fails.
7. `apps.c:130-133`: every failed call shows "Call failed"/"Could not place call"; nothing distinguishes a refusal.

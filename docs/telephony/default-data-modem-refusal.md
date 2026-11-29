# Default-data refusal: where the modem's error 133 (logged "CME CAUSE: 85") comes from

Scope: offline static trace of the stock modem image (`md1rom`, MOLY LR12A.R3.MP V179.5.P62) with the stock
`DbgInfo` symbols, plus the stock `libmtk-ril.so` converter. Nothing was run on the phone, no AT command was
sent, nothing was flashed. Addresses are runtime addresses (ROM offset + `0x90000000`).

## Result

1. **The logged number is hexadecimal.** `RmcDcCommonReqHandler::convertFailCauseToRilStandard` (`0x1b154c`)
   prints its input with `%X`. "CME CAUSE: 85" is `+CME ERROR: 133`, the 3GPP TS 27.007 code for *requested
   service option not subscribed* (#33). The converter's third range (`101..199` → minus 100) turns it into 33.
2. **The modem produces 133 in one place only**: `rmmi_convert_l3_cause` (`0x909fa97c`), called from
   `l4c_ps_send_at_cmd_cnf` (`0x909bca80`), which hands the result of the data command to the PDN layer above
   (`l4c_send_msg_to_l4bpdn`). It returns 133 for exactly two internal causes:
   - `3361` = `0xD00 + 33`, an LTE ESM cause;
   - `3105` = `0xC00 + 33`, the 2G/3G SM equivalent (not relevant while registered on LTE).
3. **`3361` is never set by a local check.** No function loads it as a constant and it is not stored as a
   32-bit literal. It is only ever built by `esm_cmn_map_esm_cause` (`0x90609fe0`: `cause + 3328`). Its callers:
   - `esm_pt_rcv_data_ind_for_add_pdn+0x194`: message type `0xD1` (PDN CONNECTIVITY REJECT) from the network;
     the cause is the byte decoded from that message;
   - `esm_pt_rcv_data_ind_for_register`, `..._for_pdn_remove`, `..._for_bearer_rsc_alloc/mod`: other received
     network messages;
   - `esm_epsbc_send_pdn_est_ind+0x16a`: only for causes 50–52 (single address type allowed);
   - `esm_cmn_map_local_cause`: local causes go through a 43-entry table; local cause 33 maps to `3919`, and the
     only ESM numbers it produces itself are 26, 36, 39 and 97.
4. **Every local refusal has a different number**, and all of them pass through `rmmi_convert_l3_cause`
   unchanged (values 2602..12287 are returned as they are), so they reach the RIL as four-digit CME errors:

   | Cause (dec / hex as the RIL logs it) | Set in `pam_esmreg_pdn_conn_est_req_handler` (`0x90bf544c`) when |
   |---|---|
   | 4673 / 1241 | `pam_is_access_granted_for_cause65` fails |
   | 4808, 4809 / 12C8, 12C9 | `pam_is_4g_access_granted_by_acl` fails |
   | 4876 / 130C | Verizon: `pam_vzw_grant_check_apn_class_1_and_2` fails (the earlier administration-APN blocker), or the ACL check fails for a class 1/2 APN |
   | 4866 / 1302 | Verizon: `pam_vzw_grant_check_in_apn_table` — the APN is not in the modem's Verizon APN table, or its entry is disabled |
   | 4881 / 1311 | Verizon: APN already in use (`pam_vzw_apn_check_is_apn_in_use`, one-APN-one-PDN feature) |
   | 4867 / 1303 | Verizon: `pam_vzw_check_apn_is_changed` — a pending APN change for that table entry |
   | 4880, 4868, 4877, 4878 / 1310, 1304, 130D, 130E | Verizon attach-APN availability, wait time, back-off report, connection count (named calls only; conditions not read in detail) |
   | 5752 / 1678 | `mod_d2am_is_pdn_allowed` (data settings; see `modem-image-analysis.md`) |
   | 4641 / 1221 | a stored block replays an earlier network #33 (below) |
   | 5891 / 1703 | data manager (`ddm_d2rm_ddm_act_data_call_req_handler`, `0x9026300c`): activation blocked because the per-APN retry or T3346 back-off condition is not met; no request is sent |
   | 5892 / 1704 | data manager: an existing PDN (or the attach PDN) cannot be reused, address type does not match |
   | 5893 / 1705 | data manager: blocked while the initial attach is still being set up |
   | 5894 / 1706 | data manager: reuse of the attach PDN failed because it is being deactivated |

5. **A local replay of an earlier network #33 looks different in the log.** After a reject, PAM stores a block
   and `pam_pib_convert_cause_for_pam` (`0x90befa64`) turns `3361`/`3105` into `4641` (`0x1221`). A later request
   refused by that block (`pam_pib_is_access_granted_for_smib`, compared against "granted" `4609`) carries `4641`.
   The stock converter's `0x1201..0x12C8` range also yields 33 for it, but the log line would read
   **"CME CAUSE: 1221"**, not 85. `4641` is loaded nowhere else; nothing converts it back to `3361`.

6. **The data manager's own retry block.** After a failure `ddm_handle_data_retry` stores the cause and a retry rule
   per APN; a following activation that does not meet the rule is answered locally with `5891` (`0x1703`) and
   the stored retry time, not with the earlier cause. So this path, too, would not be logged as 85.

**Conclusion for the recorded failure (stage 0, "CME CAUSE: 85"):** the request left the phone and the network
answered PDN CONNECTIVITY REJECT with ESM cause #33. It was not the Verizon class table, the enable flag, the
ACL, the data-settings gate or a stored block: each of those would have logged a different number.

## The Verizon table checks (for comparison with the class-4 APN that works)

- The table lives in the PAM context: count at `+7465`, entries of 144 bytes from `+7473`: class (`+0`), APN
  length (`+1`), APN bytes (`+2`), enable flag (`+104`).
- `pam_vzw_get_apn_class` and `pam_vzw_grant_check_in_apn_table` find an entry by **equal length and `memcmp`
  of the APN bytes** (exact bytes, no case folding), then return its class / its enable flag. An APN missing
  from the table has class −1 and is refused with 4866.
- These checks are skipped when the test-mode byte at `+7467` is set or `test_mode_consider_sim` returns 2.
- The class is looked up from the APN name. `profile_id` does not appear in these checks.

## What the request carries on the air

`esm_cmn_compose_pdn_conn_est_req` (`0x9060d3f0`) builds message type `0xD0` (PDN CONNECTIVITY REQUEST) from the
request it is given, field for field:

| Message field | Source in the request | Note |
|---|---|---|
| procedure transaction id | `+8` | |
| request type | `+12` | copied |
| PDN type | `+11` | copied; PAM uses the same request to pick IPv4 `0x21` / IPv6 `0x57` / IPv4v6 `0x8D` |
| ESM information transfer flag | `+120` | present only when non-zero |
| APN | length `+14`, bytes `+15` | copied unchanged when the length is non-zero; omitted when it is zero |
| protocol configuration options | pointer `+116` | encoded by `esm_cmn_encode_pco` when present |

This is the stand-alone form (request kind `+10` = 2). Kind 1 is the attach form
(`esm_cmn_compose_pdn_conn_est_req_for_initial_request`); any other kind is logged and not sent.
Neither PAM nor this composer replaces the APN with a Verizon table entry: PAM only reads the table to allow
or refuse, and the composer copies the bytes it was given (what the layers above hand to PAM is covered, as
far as it was read, in the upper-path document). With cause #33 the network is refusing that APN for
this subscription; a wrong PDN type has its own causes (50–52), handled separately in
`esm_epsbc_send_pdn_est_ind`.

### Where the command handler takes the APN from

The table searched is the list of contexts already known by context id (created by activation events), not a table of
defined contexts; see [default-data-upper-path.md](default-data-upper-path.md) section 3.

- If the APN (compared with `strcasecmp`) and the command's index match a known context in state 1,
  `copy_pdp_context_to_activate_pdn_request` (`0x9024a304`) attaches the request to that context and copies
  its APN (`+17`) and PDP type string (`+118`).
- Otherwise, the normal case for a PDN that is not up, the request goes on with the APN text of the command.

Either way PAM's Verizon check compares the APN bytes it receives byte-exactly with the Verizon table: a
difference in case would be refused locally with 4866 (`1302`), not with 133.

### The transaction layer (TCM)

- `tcm_apn_char_to_upper` is used only inside comparisons (`tcm_is_apn_equal` for the APN-sync check,
  `tcm_check_if_apn_match` for inactivity timers). Its callers do not write the upper-cased bytes back, so TCM
  does not change the case of the APN that is sent.
- `tcm_check_tcm_pdp_activate_req` (called from `etcm_cidChkPdpActivateReq` and
  `tcm_ugtcm_pdp_activate_req_handler`) can refuse locally with causes `3841..3845` (`F01..F05`): context id,
  definition and state checks. Like the PAM causes they pass through unchanged and would not be logged as 85.

## What tells the cases apart on the next attempt

One fresh failure line is enough; no extra AT commands are needed. `tools/telephony/datafail/cme_cause.py LOG`
prints the meaning of every such line (read-only, 5 tests):

| RIL log `CME CAUSE:` | Meaning |
|---|---|
| `85` | network PDN CONNECTIVITY REJECT, ESM #33 |
| `1221` | no request sent: blocked locally by the stored result of an earlier #33 |
| `1302` / `1303` / `130C` / `1311` | Verizon table: not present or disabled / pending change / class 1+2 / in use |
| `1678` | data-settings gate |
| `1703` | no request sent: the modem's per-APN retry / back-off rule blocked it |
| `1704`–`1706` | no request sent: reuse of an existing or attach PDN refused, or attach still in progress |

The modem's data manager also treats 133 specially: `ddm_handle_data_retry` (`0x902542c8`), when the network
gave no retry time and the custom rule allows it, records retry type 1 with time −1 for cause 133 (and type 2,
86 400 s for 127). That is consistent with the "never retry" values seen; the exact field mapping to the RIL
response was not traced.

## What stock Android does when the answer is cause 33

Read from the decompiled stock framework (`DataFailCause`, `DcTracker`), not run:

1. `DataFailCause.isPermanentFailure(context, cause, subId)`: the built-in permanent set
   (`DataFailCause$1`) is 8, 27, 28, 29, 30, 32, **33**, 35, 50, 51, 111, −5, −6, 0x10001, 0x10002, −3. A carrier
   may replace the set with the carrier-config key `carrier_data_call_permanent_failure_strings`.
2. In the setup-failure path, after the radio-restart check (`isRadioRestartFailure`,
   `ApnContext.restartOnError`), `DcTracker` tests `isPermanentFailure(cause) || mtkIsPermanentFailure(cause)`
   and, when true, logs "mark apn as permanent failed" and calls `ApnContext.markApnPermanentFailed(apn)`.
3. `onDataSetupCompleteError` then asks `ApnContext.getDelayForNextApn`: a delay ≥ 0 means **"Try next APN"**
   (the next entry of the waiting list for that type, after the delay); otherwise the context goes to its failed
   state with "Stop retrying APNs" and the type is reported as not connected.
4. The MediaTek cause-33 retry table (`DcFailCauseManager.retryConfigForCC33`: 2 retries, 45 000 ms) belongs to
   operators OP19 and OP120 only (`DcFailCauseManager$Operator`), not to Verizon (OP12).

So stock does not keep asking for an APN the network answered 33 for: that APN is set aside and the next APN
of the same type in the carrier's list is tried, or data setup for the type stops until the list is rebuilt.
Not read: the stock carrier-config value for this operator (whether it overrides the set),
`mtkIsPermanentFailure`, and the inside of `getDelayForNextApn`.

## Not covered

- **The data-assistant layer.** `dataasst_act_eapn` (about 2 700 instructions) was read only in part: it searches
  its PDN table with `strncasecmp`, calls `mod_d2am_is_pdn_allowed` before anything is sent (the 5752 gate), and
  its many four-digit constants are source line numbers for trace output, not causes. No constant in it equals
  133, 3361 or 4641. Its state machine and `d2pm_eapnact_set_or_execute` were not followed branch by branch.
  PCO contents (`esm_cmn_encode_pco`) were not decoded.
- The search for constants covers MIPS16 extended immediates and aligned 32-bit literals. A cause held in a
  16-bit data table, or computed in a way not based on `+3328`, would be missed.
- The SM (2G/3G) producers of `3105` were not enumerated.
- The attempts after stage 0 have no captured raw value. The conclusion above applies to the one logged line.
- Static reading only: no modem trace (DHL/ELT) confirms the path taken on the handset.

## Reproduce

Analysis ELF: `tools/telephony/md1-symbols.py ROM DBGINFO out.elf`; disassemble named functions with GNU
`mipsel-linux-gnu-objdump -d --disassemble=NAME`; callers with `tools/telephony/md1-xrefs.py`. The two small
search helpers used here (extended-immediate search, Thumb string resolution) are in the ignored scratch
`build/logs/default-data/` (`find-imm.py`, `thumb-strings.py`, `dis.sh`).

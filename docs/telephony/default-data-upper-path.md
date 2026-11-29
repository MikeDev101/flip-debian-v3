# Default-data activation: what the stock RIL sends and what the modem does with it above PAM

Scope: offline static reading of the stock `libmtk-ril.so` (`RmcDcCommonReqHandler`, `RmcDcUtility`) and of the
modem image (`atp_d2at_eapnact_req`, `eapnact_req_hdlr`, `dataasst_act_eapn`). Nothing was run on the phone and
no command was sent. Companion to [default-data-modem-refusal.md](default-data-modem-refusal.md), which covers
PAM, ESM and the error path. Library addresses are virtual addresses; modem addresses are runtime addresses.

## 1. The command the stock RIL sends

`RmcDcCommonReqHandler::activatePdn` (`0x1a142c`) formats exactly

    AT+EAPNACT=1,"<apn>","<type>",<cmdIndex>

| Field | Source in `requestSetupDataCall` (`0x1a404c`) |
|---|---|
| `<apn>` | the request's APN string, copied (at most 99 bytes) and passed through `addEscapeSequence` |
| `<type>` | `RmcDcUtility::getProfileType(profile)`, where `profile = atoi(request field 1)` (the data-profile number of the setup request) |
| `<cmdIndex>` | `getCmdIndexFromApnTable(...)`: the position of the matching entry in the APN table the RIL last synchronised to the modem |

`getProfileType` (`0x1c7470`) is a fixed table:

| Profile number | Type string | | Profile number | Type string |
|---|---|---|---|---|
| 0 | `default` | | 1001 | `mms` |
| 1 | `dun` | | 1002 | `supl` |
| 2 | `ims` | | 1003 | `hipri` |
| 3 | `fota` | | 1004 | `emergency` |
| 4 | `cbs` | | 1005 | `xcap` |
| anything else, including negative | `unknown` | | 1006 / 1007 / 1008 / 1009 | `rcs` / `bip` / `vsim` / `mcx` |

`getCmdIndexFromApnTable` (`0x1a4c7c`) compares the request with each synchronised entry and logs the first
field that differs: "apn is not the same", "user is not the same", "pwd is not the same", "authtype is not the
same", "protocol is not the same", "supportedTypesBitmask is not supported". Its inputs are the request's APN,
user, password, authentication type, protocol, and `RmcDcUtility::getApnTypeId(profile)`. The type test is
"every requested type bit is in the entry's supported-types mask" and is skipped when the requested type id
is −1. **On a match it returns the entry's stored command number minus one; with no match, or an empty table,
it returns 0**: an unmatched request is still sent, with `<cmdIndex>` 0.

After the command the routine also tests the type string against `ims` and `emergency` (SIM-state handling)
before calling `activatePdn`; those branches were not followed.

## 2. How the modem parses it

`atp_d2at_eapnact_req` (`0x90101080`) accepts, by first number:

| Form | Fields stored |
|---|---|
| `=1,"<apn>","<type>"[,<index>[,<n>]]` | APN (≤ 100), type (≤ 32), index (−1 when absent or invalid), optional fifth number with a present flag |
| `=0,<id>[,<n>]` and `=2,<id>[,<n>]` | an id and an optional number |
| `=3,<id>` | an id |

Anything else is a syntax error. Forms 4 and 5 exist in the RIL's strings but this parser rejects them.

## 3. Reuse of an already known context (`eapnact_req_hdlr`, `0x9024e978`)

The list searched here is not the APN synchronisation's table: it is the AT layer's table of contexts it already
knows **by context id**; its entries are created by activation events (`cgev_urc_hdlr`,
`eapnact_ind_hdlr`, `d2at_nw_act_mapping_table` → `insert_node_by_cid_pm`), not by the APN synchronisation.

For form 1 the handler calls `get_the_node_in_mapping_table_by_apn(list, apn, index)`:

- the APN is compared with `strcasecmp` (case-insensitive);
- a number stored in the entry at `+12` must equal the command's `<index>`, or be −1 in the entry (what that
  number is was not identified).

When such an entry exists and is in state 1 (`+514`), `copy_pdp_context_to_activate_pdn_request` marks the
request as referring to that existing context (its id at request `+168`) and copies APN (entry `+17`), PDP type
string (`+118`) and optional fields from it. This is how an activation for an APN whose bearer the network or
the modem already brought up is attached to that bearer instead of opening a new one.

**When no entry exists, which is the normal case for a PDN that is not up yet, the request continues with
the APN text and index of the command.** The profile entry is then looked up by name and index in the
data-assistant layer, section 3a.

## 3a. The table the index really addresses

The command's `<index>` is used by the data-assistant layer as an **instance number for one APN name**, not as
a row number of the synchronised list.

- `dataasst_search_pdn_tbl_by_apn_idx(table, apn, idx)` (`0x9023031c`) builds a hash key from the APN:
  the name is cut at the marker `##` if it contains one, lower-cased, and then
  - `idx == 0`: the key is the bare name;
  - `idx >= 1`: the key is `"<name>##<idx>"` (format `%s%d` appended after the marker);
  - `idx < 0`: the bare name is looked up first and the index stored in that entry (`+176`) is used.
- `dataasst_act_eapn` does two lookups before anything else: the bare name
  (`dataasst_search_pdn_tbl_by_apn`), then `(name, idx)`. **If either is missing it returns −1 without sending
  anything** (trace lines 4388 and 4395 of its source); it does not create the entry.
- Entries are created elsewhere: `d2pm_insert_apn_setting` → `dataasst_insert_pdn_tbl_entry` (called from
  `d2_data_init_pdn_tbl_hdl` and from the attach-APN handler), `dataasst_init_carbon_pdn_tbl_hdl`, and the other
  activation route `dataasst_act_data_call`. `dataasst_insert_pdn_tbl_by_apn_idx` adds the `##<idx>` instances
  and refuses an index ≥ 1 for a name that is not yet present.

What this answers:

- **Index 0 means "the entry keyed by this APN name itself"**, case-insensitively. It is not "the first row
  sent with EAPNSET" and it cannot land on another APN's entry: a different name is a different key.
- An activation that got as far as the network (error 133 is a network answer) therefore found the entry for
  that exact APN name. A missing entry would have ended in the −1 path above, before PAM and ESM.
- Since `getCmdIndexFromApnTable` returns 0 both for "first" and for "no match", a stock index 0 and an
  unmatched request address the same bare-name entry. The index only matters when several profiles share one
  APN name.

Type `unknown` versus `default` or `cbs` for this entry, inside `dataasst_act_eapn`:

- the activation message to the next layer is sent first (`msg_send6`, message 42065, at `+0xc60`);
- only afterwards is the entry's previous type bit read (`+0xc72`), and only to turn it back into a name for a
  trace line that prints old type, new type and index;
- then, if the entry is not engaged, the new bit and index are stored (`+0x108c`, section 4).

So **within this function the type of the current command cannot alter the activation message it sends**: the
message is built and sent before the type is stored, and the stored value is read here only for tracing.
A type stored by this command could matter to a *later* reader of the entry. One was followed:
`d2cm_get_pdn_profile_hdl` (`+0x240`) reads the bit together with the stored index and again turns it into its
name for the profile record it returns to whoever asked for the profile of an APN. The askers
(`d2cm_get_pdn_profile` callers, by name) are policy and bookkeeping code: the data-allowed gates
(`d2am_is_pdn_allowed_mps`, `d2am_is_pdn_allowed_sps`), the access-network choice (`d2rm_get_pdn_ran_req`, with
`d2rm_trans_pdn_apn_type` turning the name into a small number), the attach-APN handlers
(`mod_d2am_ia_*`), `d2pm_fetch_apn_type`, `d2pm_is_apn_idx_reuseable`, IMS and several `custom_*` callbacks
(`custom_d2cm_post_act_data_call_cb`, `custom_ddm_check_nw_limit_QoS`, `custom_d2_apn_change_deact_pdn`). None
of them is the composer of the request.

The data-allowed gate was then read for its use of the type. `mod_d2am_is_pdn_allowed` (`0x902458b4`) and its
helpers compare the request's type name only with `ims` and `vsim` (always allowed), `emergency`
(`d2am_is_pdn_allowed_sps`) and, in the Verizon helper for the INTERNET class, `supl`. The Verizon helper
decides by the APN's **class** and the data/roaming settings. **`default`, `cbs` and "no type" take the same
branch in every one of these comparisons**, so for this gate the three are equivalent. The remaining askers
(access-network choice, attach-APN handlers, `custom_*` callbacks) were not read for their use of the name. `d2cm_act_data_call` has a read at the same offset that was not checked to be the
same structure. Whether the definition handed to L4C depends on the type is therefore still **not
established**.

How rows get into the table, as far as read:

- `atp_d2at_eapnset_req` accepts `AT+EAPNSET="<apn>",1,"<user>","<password>"` (APN ≤ 100, user ≤ 42, password
  ≤ 35) and `AT+EAPNSET="<apn>",2,"<parameters>"` (≤ 1024). **Neither form carries an index**: the AP names a
  row only by its APN.
- At start-up `d2_data_init` seeds the table from a **profile table built into the firmware**
  (`d2pm_iterate_custom_pdn_profile_tbl`, callback `d2_data_init_pdn_tbl_hdl` at `0x9021efc4`). Each record
  already holds an APN, an index (`+100`, must be ≥ 0), two protocol strings (`+360`, `+370`), user (`+380`),
  password (`+480`) and an authentication byte (`+580`), and is inserted with
  `d2pm_insert_apn_setting(ps, apn, index, …)`, which refuses a duplicate `(apn, index)`.
- The APN-table command (message 41916) is handled inside `dataasst_main_hdl`, which also owns the second
  fill callback `dataasst_init_carbon_pdn_tbl_hdl`: it swaps the table with a spare one and re-inserts records
  of the same layout (APN, index `+100`, protocols, user, password, authentication).

The branch of `dataasst_main_hdl` that handles an `AT+EAPNSET` row (from `0x90229c14`) was then read for the
index:

- **The number in the command is both the operation and the index.** For a row whose APN is given, the handler
  takes the command's number (message `+120`): if it is **≤ 100 the row's key is the bare lower-cased APN
  name** (index 0); if it is > 100 the key is `"<name>##<n>"` with `n` = the number with its two lowest bits
  cleared, and the same `n` is stored as the row's index. The two lowest bits are the operation (1 = user and
  password, 2 = parameters), which is why the stock strings read `…,1,…` and `…,2,…`.
- So the rows the stock RIL sends as `AT+EAPNSET="<apn>",1,…` / `,2,…` are index 0, and a second profile with
  the same APN name would be sent with a number above 100 and addressed later as `AT+EAPNACT=1,"<apn>",…,<n>`.
  On the RIL side `requestSyncApnTable` formats the user/password command with a per-entry number `n` and the
  parameter command with `n + 1` (so `n` = 1 gives the familiar `,1,` and `,2,`), and
  `getCmdIndexFromApnTable` returns "stored number − 1": with `n` = 1 that is 0, with `n` = 101 it would be
  100, matching the modem's rule. How the RIL chooses `n` for a second profile with the same APN name was not
  read.
- The bare `AT+EAPNSET` (no APN) throws the table away and rebuilds it from the firmware's built-in profile
  table (`mdfx_map_exit` / `mdfx_map_init` / `d2pm_iterate_custom_pdn_profile_tbl`).
- The parameter string is split on `;` and `=` and these keys are recognised: `type` (comma list, same names
  as section 4), `protocol` and `roaming_protocol` (`IPv4v6`, `IPv6`, `IP`, `IPv4`, case-insensitive),
  `authtype`, `carrier_enabled`, `max_conns`, `max_conns_time`, `wait_time`, `bearer_bitmask`,
  `inactive_timer`.
- A side effect seen in the same code: when the APN name of a row contains `VzW` or `VSBL`
  (case-insensitive) the handler stores the number 310012 in a data-assistant global; a row without it leaves
  that global alone. The global is compared with 310012 in `dataasst_sync_pdn_tbl` and
  `dataasst_pdn_tbl_apncapa_hdl` (and in two network-layer functions, `l4bnw_erat_event_process` and
  `l4bnw_eratefun_ind_construct_func`): when it matches, the table synchronisation takes an additional branch
  that builds extra messages from the table. In other words the modem switches its APN-table handling to a
  Verizon variant **because of the APN names in the synchronised rows**, not because of the SIM. The extra
  branch of `dataasst_sync_pdn_tbl` was then read: besides the ordinary table message (42064) it sends two
  more (42082, 42081) built from the table; the request manager handles 42082 with `d2rm_vzwapne_req` (and
  has `d2rm_vzwapnetmr_req` beside it). The data manager turns each entry into a Verizon APN-table request
  (`ddm_get_pdn_profile_for_vzwapne`): class from a number in the profile record (`+848`, −1 when absent),
  network identifier = the APN, the IP-type text, bearer `LTE`, and `Enabled` / `Disabled`. So the class
  table that PAM checks (refusal document) is filled by the modem itself from the synchronised rows. **The class
  number is computed by the modem itself** in `d2cm_get_pdn_profile_hdl` (`+0x44a` … `+0x4fc`), from the row's
  APN name (whole name, case-insensitive) and its type list (substring, case-insensitive), first match wins:

  | Order | Condition | Class |
  |---|---|---|
  | 1 | the row has no type list | 6 |
  | 2 | types contain `emergency`, or APN is `VZWEMERGENCY` | 0 |
  | 3 | types contain `ims`, or APN is `VZWIMS` or `IMS` | 1 |
  | 4 | APN is `VZWADMIN` or `VSBLADMIN` | 2 |
  | 5 | types contain `bip`, or APN is `VZWAPP` or `VSBLAPP` | 4 |
  | 6 | APN is `VZW800` | 5 |
  | 7 | types contain `default` | 3 |
  | 8 | APN is `dungsm.vzw3g.com` | 6 |
  | 9 | anything else | 3 |

  So the class is not something the AP supplies: `AT+EAPNSET` has no class key, and the provider's class
  column plays no part. A row named `VZWAPP` is class 4 whatever its types; a row whose types contain
  `default` is class 3 unless an earlier line caught it. (The L4C "get Verizon table" functions serve only
  the read forms of the Verizon commands.)

Not traced: what the `+EAPNSET:` reply returns and what the RIL stores from it; what the caller of
`dataasst_act_eapn` does with the −1.

## 4. The type string (`dataasst_act_eapn`, `0x90222804`)

- A type equal to `unknown` (first 8 characters, case-insensitive) is discarded: the request is treated as
  having no type.
- A negative index is replaced by the index already stored for that APN's entry (`+176`).
- For an entry that is not yet engaged, the index is stored (`+176`) and the type is turned into one bit and
  stored (`+144`):

  `default` 0x1, `ims` 0x2, `mms` 0x4, `supl` 0x8, `dun` 0x10, `hipri` 0x20, `fota` 0x40, `cbs` 0x80,
  `emergency` 0x100, `ia` 0x200, `dm` 0x400, `wap` 0x800, `net` 0x1000, `cmmail` 0x2000, `tethering` 0x4000,
  `rcse` 0x8000, `xcap` 0x10000, `rcs` 0x20000, `rcs_pcscf` 0x40000, `vsim` 0x80000, `bip` 0x100000,
  `ptt` 0x200000, `nw_assigned` 0x80000000; no type or no match: 0.

- Before anything is sent it calls `mod_d2am_is_pdn_allowed` (the data-settings gate, cause 5752) and, when the
  index differs from the stored one, `d2pm_is_apn_idx_reuseable`.

The type is a modem-internal classification. It is not one of the fields the ESM composer puts into the PDN
CONNECTIVITY REQUEST (see the refusal document: transaction id, request type, PDN type, information-transfer
flag, APN, PCO).

## 5. What this says about default versus the working MMS activation

Proven by the code read:

- Both use the same command form and the same handlers. The differences that reach the network come from the
  **context as defined for that (APN, index)**, not from the type string (section 5a).
- The type string decides the modem's internal type bit, and through it gates such as the data-settings check.
- A profile number outside the table sends `unknown`, which the modem stores as no type (bit 0) rather than
  as `default`. No consequence of that for the request has been shown.

Not proven, and the boundary of this trace:

- The field-by-field filling of the context definition from the profile record was not traced; sections 5a
  and 5b cover what is below and around it.
- `dataasst_act_eapn` was read around the type and gate logic only (about a tenth of it).
- The synchronised profiles and the known-context table are runtime state; neither can be read from the
  image.

## 5a. Request type, PDN type and PCO on the LTE path

In the LTE transaction layer every value of the request is read from the per-context block ("SIB") of the
context id being activated, not from the activation command:

| Value | Read by | From |
|---|---|---|
| request type | `etcm_cidGetRequestType` (`0x906291e0`) | context block `+1142` |
| PDN type | `etcm_cidGetPdnType` (`0x90628794`) | context block `+5` (`0x21` IPv4 → 1, `0x57` IPv6 → 2, `0x8D` IPv4v6 → 3) |
| PCO | `etcm_cidGetPco` (`0x90628764`) → `tcm_fill_config_options` | built from the same context block |

The request type at `+1142` is written only by: `tcm_create_sib` (a default taken from a global setting when
the block is created), `tcm_l4ctcm_set_pri_pdp_info_req_hdlr` (**the context definition from L4C**, its field
`+129`), `tcm_l4ctcm_set_multiple_pdn_info_req_handler` and `tcm_l4ctcm_set_specific_context_req_handler`.
`tcm_sic_arbitrate_pdnReqType` belongs to the 2G/3G path only.

So on LTE the request type, PDN type and PCO all follow from how the context was **defined** towards L4C.
The definition is produced by the data layer from the profile at the command's index; that hand-over is the
untraced step. The activation command's type string does not appear in any of the three readers.
The contents of `tcm_fill_config_options` (which PCO items are requested) were not decoded.

## 5b. Where the definition for L4C is sent from (call structure only)

- The activation request travels data assistant → request manager (`d2rm_act_data_call_req`) → data manager
  (section 5c). The data manager reads APN profiles through `ddm_get_pdn_profile` → `d2cm_get_pdn_profile`
  (the record of section 3a: APN, index, type name, …); the three calls found in `mod_ddm_process_d2rm_main`
  belong to its emergency and Verizon-table branches, not to the ordinary activation.
- `ddm_handle_act_data_call_cnf` (`0x90257738`) then sends a **ready-made 168-byte definition block kept in the
  activation's transaction record (`+56`)** with `mod_ddm_send_ddm_l4bpdn_cgdcont_req` (message 41655), with a
  flag saying whether the activation came from the AT side.
- L4C turns it into the per-context block read in section 5a (`l4c_ps_cgdcont_set_mode` /
  `l4c_ps_egdcont_set_mode` → `tcm_l4ctcm_set_pri_pdp_info_req_hdlr`).

The filling of the 168-byte block is in section 5d.

## 5c. Inside the data manager's activation (partly read)

`mod_ddm_process_d2rm_main` is only a dispatcher. An activation goes to
`ddm_d2rm_ddm_act_data_call_req_handler` (`0x9026300c`), which

- applies the per-APN retry / T3346 rule and the attach-in-progress and PDN-reuse checks, answering locally
  with 5891–5894 when one refuses (see the refusal document);
- asks `ddm_handle_get_pdp_type` (`0x90262f70`) for the address type. That routine is fully read: it asks
  the modem's own registration state (`l4bnw_public_is_registered_roaming`), takes the activation record's
  **home protocol string (`+282`) or roaming protocol string (`+292`)** accordingly, and maps it
  case-insensitively: `IPv4v6` → 17, `IPv6` → 16, `IP` → 1, anything else → 0. So the address type of the
  request comes from the profile's protocol / roaming-protocol text, selected by whether the modem considers
  itself roaming. The type name plays no part in it. (One later branch logs "IPv4 only allow or IPv6 only
  allow" when the result is 17 and a stored cause is 4658 or 4659; not read further.);
- calls `ddm_handle_act_data_call` (`0x902554b8`), which records the activation and then, in order, sends
  further requests towards L4 (`…_egfb_req`, `…_cgpaddr_req`, and later the definition of section 5b).

One type-dependent action was found there: when modem feature 598 is on **and the activation record is
flagged as MMS** (byte `+149`), the data manager marks that context id as the MMS PDN and tells the next layer
with `mod_ddm_send_ddm_l4bpdn_ps_service_type_req` ("DDM NOTIFY l4bpdn MMS PDN in initial act data call").
So the kind of activation does change modem behaviour in at least this one place. Where the MMS flag comes
from (presumably the type of the request) and what the next layer does with the notice were not traced; it is
a difference for MMS, and nothing was found that treats `default` differently from "no type".

## 5d. How the definition is filled, and what the `default` type changes (traced end to end)

`insert_act_data_call_node` (`0x90252d88`) builds the 168-byte definition of section 5b from the activation
request. In the ordinary case (the request carries no explicit definition of its own):

| Definition field | Source in the request |
|---|---|
| context id (`+8`) | request `+4` |
| address-type text (`+13`, 10 bytes) | request `+282`, the home protocol string; when the modem is registered roaming the roaming protocol string (`+292`) has been copied over it first |
| APN (`+24`) | request `+8`, copied as given |
| request type (`+153`) | request `+108`; `l4c_ps_cgdcont_set_mode` maps it 0 → 1 (initial request), 1 → 4 (emergency), 2 → 1, 3 → 2 (handover), 4 → 6, and passes the result on as the request type of section 5a |
| two flags (`+155`, `+157`) | 1 when the request's **type mask** (`+492`) contains `ims` (0x2) or `emergency` (0x100); `+155` also for `rcs_pcscf` |
| the rest | constants |

The same routine sets four flags in the activation record from the type: emergency (mask 0x100), IMS (0x2),
**default (0x1 → record `+150`)**, and MMS (type text at request `+302` begins with `mms` → record `+149`,
the flag used in section 5c).

The default flag has exactly one reader, `ddm_handle_act_data_call_cnf`: **when the activation came from the
AT side and the flag is 1, the definition is sent with a marker 1, otherwise 0.** The marker was followed to
its end:

`mod_ddm_send_ddm_l4bpdn_cgdcont_req` (message `+172`) → `l4c_ps_cgdcont_set_mode` → `l4c_ps_set_definition_req`
→ `tcm_l4ctcm_set_pri_pdp_info_req_hdlr` → context block `+1580`.

Context block `+1580` is read in only two places, `tcm_pdp_activate_rej_hdlr` and
`tcm_pdp_deactivate_ind_hdlr`. In the reject handler, for a marked context and an ESM cause from the network,
the modem additionally calls `l4c_at_pnwcause_rind(cause − 0xD00, …)`, which produces the unsolicited line
`+EPNWCAUSE: <cause>, <n>, <apn>`, and notes the context id in a global.

**So the difference between type `default` and no type (`unknown`) is established for this path: it does not
change the request that is sent. It changes how a network reject is reported** (an extra `+EPNWCAUSE` line
for the marked default context). The ims and emergency types do change two definition flags; `mms` changes
the notice of section 5c.

A consequence that can be checked in existing logs: the two earlier attempts sent with type `default` were
marked contexts, so if the modem's `+EPNWCAUSE` reporting was on, each network reject produced
`+EPNWCAUSE: 33, …` then. Reading `l4c_at_pnwcause_rind` (`0x909e8e78`) shows that the line is written only
while an enable byte in the L4C context (`+211`) is 1; `rmmi_epnwcause_hdlr` is the command handler that sets
it (one argument, range-checked 0..1). The stock RIL library contains no reference to the line or the command,
so under stock it is presumably off, and it is off for us unless something turned it on. This is recorded as
a fact about the firmware, not as a request to send the command.

The request type therefore comes from a numeric field of the activation request (`+108`), not from the type
name; section 5e shows where that field comes from.

The deactivate handler (`tcm_pdp_deactivate_ind_hdlr`, `0x909c0714`) uses the marker the same way: for a marked
context deactivated with an ESM cause from the network it calls the same `+EPNWCAUSE` report, and for cause
`3909` it only notes the context id. Both readers of the marker are therefore reporting code.

## 5e. Where the activation request's fields come from (data assistant → request manager)

`dataasst_act_eapn` builds the message it sends (42065, 768 bytes) like this:

- it first copies a 764-byte parameter block **stored in the APN's table entry** (`entry + 568`);
- then overwrites: the APN with the entry's own name, the index (a 32-bit word at `+108`), one flag byte
  (`+113`), the type text of the command at `+285` (or one stored byte when the command had no type), and the
  profile fields of the indexed entry: two protocol strings (entry `+1136`, `+1146`), user (`+1156`), password
  (`+1198`), authentication byte (`+1233`) and a few words.

`d2rm_act_data_call_req` (`0x902353ac`, mobile branch) turns that into the request of section 5d: APN (`+8`),
home and roaming protocol strings from a profile record (`+360` → request `+282`, `+370` → `+292`), and
**request `+108` ← message `+112`**.

Message `+112` is not written by `dataasst_act_eapn` after the block copy, so the request type of an
activation is whatever the table entry's stored block holds at that position; the activation command does not
set it. (A value of 0 there maps to "initial request", section 5d. What stores a different value, for example
for a handover, was not traced.)

Taken together with 3a, 5c and 5d: for an `AT+EAPNACT=1,"<apn>","<type>",0` the APN, protocol strings,
credentials and request type all come from the modem's table entry for that APN name; the command contributes
the name used for the lookup, the index, and the type text (whose only traced effects are the MMS notice, the
ims/emergency flags and the reject-report marker for `default`).

## 6. Checks this suggests (read-only, from logs already kept)

0. A `<cmdIndex>` of 0 is both "first entry" and "no entry matched" on the RIL side, but on the modem side both
   address the same bare-name entry (section 3a), so this ambiguity does not change which entry is used.
1. In the vendor log, the literal `AT+EAPNACT=1,...` line of a failed default attempt and of a working MMS
   attempt: compare type string and `<cmdIndex>` with the tables above, as a record of what was sent. Neither
   `"unknown"` nor index 0 is shown by this trace to change the definition or the request: index 0 addresses
   the APN's own entry (3a), the gate treats `default`, `cbs` and no type alike, and the effect of the stored
   type on the definition is not established either way.
2. The RIL lines "… is not the same" / "supportedTypesBitmask is not supported" just before it: they name the
   field for which the request did not match the synchronised entry.
3. "activatePdn failed for apn [name=…,type=…,cmdIndex=…]" prints all three values for the failure itself.

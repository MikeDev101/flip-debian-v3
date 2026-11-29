# Emergency dial: native request ABI on this RIL

From librilfusion `RadioImpl::emergencyDial` @0x4bbe8 and `RadioImpl::dial` @0x45e98 (the exact buffers stock
hands to libmtk-ril, which flip-rild calls directly):

| Request | Number | Payload |
|---|---|---|
| DIAL | **10** (IMS radio instance: 2098) | `RIL_Dial` 12 bytes: `{ char *address; int clir; RIL_UUS_Info *uusInfo /* NULL */ }`; UUS = `{ int type; int dcs; int length; char *data }` |
| EMERGENCY_DIAL | **151** (IMS instance: 2087) | 16 bytes: `{ RIL_Dial *dialInfo; int serviceCategory; int routing; uint8_t isTesting; }` — the HAL's `urns` and `hasKnownUserIntentEmergency` are not passed down |

- `serviceCategory`: 3GPP 24.008 bitmask from the matched emergency-number entry (0 unspecified, 1 police,
  2 ambulance, 4 fire, 8 marine, 16 mountain; `ecc_list*.xml` Category, or the network/SIM category).
- `routing` (radio 1.4 EmergencyCallRouting): 0 unknown, 1 emergency, 2 normal. **Send 0**: the RIL then applies
  its own per-number rule (Condition 2 + ready SIM → normal call, otherwise emergency); 1 would override it.
  Full trace: [M-emergency-routing-audit.md](M-emergency-routing-audit.md).
- `isTesting`: 0 (1 only for stock's test-emergency-number path).
- The RIL then runs its own sequence (`ATDE`/`ATDER`, `AT+EMCS`, `AT+ESVC`, `AT+EMCI`, ECC RAT selection,
  redial approval `AT+ERDECCAPV`) and reports `emergency_call_ind` to mtk_agpsd for positioning.

The bridge matches its bounded emergency list and sends 151 with
routing 0 for emergency numbers; ordinary calls retain their normal path. The
RIL's no-SIM and airplane-mode emergency behavior requires controlled acceptance.

The call helper uses `AT+FLIPECCDIAL` when the running adapter advertises
admission version 1 and classifies the number as an emergency. The adapter checks
the exact number against its current list before issuing request 151. A stale
classification or a rejected request ends the attempt. The same emergency
number is never sent again as a raw `ATD`. After a successful request, the
existing call-snapshot hook attempts earpiece setup from confirmed call state.
It can do so after the call was accepted, even if audio was unavailable when
the user pressed Call. Ordinary calls and an older running adapter retain the
existing audio-first behavior.
A carrier-provided 933 line is an ordinary test call unless the actual network
classifies it otherwise: do not force it into the emergency list, and do not
infer emergency routing, ECBM or positioning from a successful 933 call. Never
dial 911 or 112 for these acceptance checks.

## The number list the dialer must match against: URC 1052 EMERGENCY_NUMBER_LIST

From librilfusion `convertRilEmergencyNumberListToHal` @0x6ddac: the payload is an array of 24-byte entries
(count = size / 24):

| Offset | Field |
|---|---|
| +0 | `char *number` |
| +4 | `char *mcc` (may be empty) |
| +8 | `char *mnc` (may be empty) |
| +12 | `uint32 categories` (24.008 bitmask, 0 = unspecified) |
| +16 | not read by stock (URNs are always passed up empty) |
| +20 | `uint32 sources` (1 network signalling, 2 SIM, 4 modem config, 8 default) |

The RIL sends the complete current list on SIM/PLMN change and when the network adds numbers; replace, never
merge. Bounds for the reader: size multiple of 24, ≤ 128 entries, number ≤ 16 chars of `0-9*#+`, strings read
with a length cap.

Dial decision (stock `EmergencyNumberTracker` + MTK): a dialled string is an emergency call when, after removing
separators, it **equals** a number in the latest list (exact match; carrier-config `emergency_number_prefix_string_array` is empty by
default and no stock carrier file sets it — if a carrier does, also match `<prefix><number>`), or the list is empty/unavailable and it is
911 or 112. Then request 151 with that entry's `categories`, **routing 0**, `isTesting` 0 (this RIL emits 1052 only
after a framework connection is reported; until then the 3GPP defaults plus the RIL-maintained `ril.ecclist` property
are used: [M](M-emergency-routing-audit.md)). The GUI must allow such a dial from the PIN/PUK screen, with
no SIM, in airplane mode and with the keypad locked. Keep the `ril.ecclist*` properties as a fallback only.

Related stock defaults to honour: `allow_emergency_numbers_in_call_log_bool` false (emergency calls are not
logged: the bridge writes `+FLIPCALLECC: <index>` before such a call's records and call_store.py leaves it out unless
the resolved carrier config says true; host-tested), `duration_blocking_disabled_after_emergency_int` 7200 (call/SMS blocking is suspended for 2 h after an
emergency call so a callback from the dispatcher always rings), `carrier_use_ims_first_for_emergency_bool` true.

## Emergency callback mode on stock (TctGcsTeleService `EmergencyCallbackModeService`, read from smali)
- Timer shown to the user: system property `ecm_exit_timer` (`ro.cdma.ecmexittimer`), default **300 000 ms
  (5 min)** (`DEFAULT_ECM_EXIT_TIMER_VALUE`), counted down once per second; the modem ends the mode itself.
- Ongoing notification while in the mode; carrier config `carrier_show_ecm_notification_complete_time_bool`
  chooses between showing the remaining time and the end time.
- An action that the mode blocks (ordinary call, data) raises the "exit emergency callback mode?" dialog
  (`ACTION_SHOW_ECM_EXIT_DIALOG`, `SHOW_NOTICE_ECM_BLOCK_OTHERS`); confirming sends request 99.
- State comes from URC 1024/1033 (`EMERGENCY_CALLBACK_MODE_CHANGED`), which the bridge publishes as device input
  `ecbm`.

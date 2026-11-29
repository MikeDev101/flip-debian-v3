# Voicemail waiting indicator: stock sources and what the RIL bridge handles

| Source | Stock path | Debian |
|---|---|---|
| **IMS (VoLTE carriers, e.g. Verizon)** | modem `+EIMSEVTPKG` → libmtk-ril `RmcCallControlImsUrcHandler::handleEventPackage` (5 strings, internal 53575) → `RtcImsConferenceController::handleImsEventPackageIndication`: `atoi(string[1])` = type (1 conference, 2 dialog, **3 message-summary**) → RIL URC **3098** `LTE_MESSAGE_WAITING_INDICATION` (53582, strings) → ImsService `handleLetMessageWaiting` → broadcast `mediatek.intent.action.lte.mwi` extra `lte_mwi_body` | handle URC 3098: the body is an RFC 3842 message-summary |
| SMS (GSM carriers) | TP-DCS message-waiting groups (0xC0–0xEF: bit 3 = active, bits 1–0 = type 0 voicemail), TP-UDH IE 0x01 "special SMS message indication" (type + count), "discard" variants never stored | parse in the SMS store; do not show discard-type messages as texts |
| SIM | EF_MWIS (6FCA) / CPHS EF_VMWI at SIM load | read once at SIM ready |

RFC 3842 body (case-insensitive headers): `Messages-Waiting: yes|no`, optional `Message-Account:`,
`Voice-Message: <new>/<old> (<urgent new>/<urgent old>)`. Count = new; no `Voice-Message` line with
`Messages-Waiting: yes` = unknown count (show the icon without a number); `no` clears.
Multi-part URCs: strings[2]/[3] are index/total; concatenate bodies in order before parsing; bound total size
(e.g. 8 KiB) and drop on gaps.
UI: status-bar and outer-display voicemail icon with count; long-press 1 dials the voicemail number
(EF_MBDN or carrier config `default_vm_number_string`); state persists across reboot until cleared by the network.
Acceptance: leave a voicemail on the test line → icon appears; listen/delete → clears. No private content in logs.

## Which number "call voicemail" dials (long-press 1) — per carrier, as stock
Keys from the stock carrier config (`/run/flip/carrier-config.json`), in the AOSP 11 `GsmCdmaPhone` order:
1. Roaming and not registered on IMS: `default_vm_number_roaming_and_ims_unregistered_string`, if set.
2. Roaming: `default_vm_number_roaming_string`, if set.
3. The SIM's voicemail number (EF_MBDN / CPHS mailbox), if present.
4. `default_vm_number_string` (Verizon-network SIMs: `*86`).
5. `config_telephony_use_own_number_for_voicemail_bool` → dial the phone's **own number** (set for Sprint, Boost
   Mobile and Virgin Mobile in this firmware).
Plus `dial_string_replace_string_array` from doc C2 (Verizon: `*86` becomes `+1<own number>` on VoLTE).

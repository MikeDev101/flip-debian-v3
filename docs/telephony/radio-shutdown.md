# Clean radio shutdown

The Debian stop hook asks for IMS deregistration, radio off and modem shutdown before the property service, NVRAM
service or file systems stop, through the stock RIL's typed requests, which keep its per-carrier handling:

| Stage | RIL request | Payload | Ends |
|---|---|---|---|
| IMS deregistration | 2082 / RFX53537 | `int[1]{1}` | when the request is answered (the modem answers after deregistering; URC 3052 never comes on this firmware, below); bound 5 s |
| Radio off | 23 / RFX56515 | `int[1]{0}` | bound 2 s |
| Modem shutdown | 129 / RFX56518 | none | the rest of the 12 s total |

The last request is sent even if radio off times out. Tokens live as long as the process, so late callbacks stay
valid. Concurrent or repeated shutdown clients share the result; they cannot repeat the sequence or turn the radio back
on. The `/run/flip-radio-shutdown` marker keeps the radio and IMS supervisors from restarting services during shutdown;
it disappears on the next boot.

Stock evidence: `RtcModemController::onHandleRequest` at 0x24fd28 dispatches RFX56518 on the main capability slot;
`RmcModemRequestHandler::onHandleRequest` at 0x250188 sends both 56518 and 56519 to `requestModemPowerOff` at 0x2503c4
(PLT 0x2da2f8, relocation 0x2fc050), which performs the stock sequence `AT+EFUN=0` → `AT+ECUSD=2,2` → `AT+EMDT=0` →
`AT+EPOF` (with `AT+EIMSDEREG=<n>` first). No direct AT replacement or calibration write is introduced.

## The client

`flip-radio-shutdown` is a one-shot native client with a 12.5 s radio deadline, preceded by at most 8 s of audio
preparation; nothing stays resident. Its stop-only SysV service depends on the property and NVRAM services and
explicitly precedes sendsigs (numeric K-link order alone does not constrain Debian's parallel dependency runner;
without it sendsigs kills the RIL during the wait). A short log plus one previous record keeps the outcome; the stop
hook keeps only lifecycle and result lines. Normal GUI and host reboots go through init; recovery, bootloader and
dead-man forced reboots also run the bounded helper before sync and the reboot system call; the rescue ramdisk skips it
when no helper exists.

**Speech peer.** The modem's power-off needs the audio HAL's speech peer: stock `SpeechDriverNormal::processModemEPOF`
at 0xb7330 sends the 0x2f78 acknowledgement (instruction 0xb73d4) after receiving modem message 0xaf78. Without a
running HAL, request 129 misses its deadline. So the client first sends the audio service's `idle` command, which
closes active streams and makes the speech peer available, without starting audio at normal boot. No tone is played.
Preparation is bounded at 8 s; a failed peer still allows the bounded radio fallback; a forced reboot's guard is 24 s.

Radio start-up uses the stock `getRadioState` predicate and its state-change URCs (an old fixed 12 s delay remains only
as a ceiling); data allowance follows the completed power request.

## Tests

Host: the bridge's adapter tests and the client's native tests (typed payloads and order, blocked reopening, missing
replies and events, failed shutdown, fragmented replies, stale sockets, `test_deregistration_completes_when_the_request_is_answered`).

On the phone: the modem log shows EIMSDEREG, EFUN, EMDT and EPOF, and every stage returns success.
`tools/radio-reboot-check.py --cycles N` is the hardware gate: it stops on failure, commits each usable boot and records
non-private JSON under `build/logs/acceptance/`; it checks the GUI's first Home frame (`/run/flip-ui/home-first-frame`,
written once per boot at the first successful Home framebuffer pan, with its pid), quiet settings, screen state, NVRAM
readiness and every shutdown stage. Ten-cycle runs pass with a complete radio shutdown (0/0/0) before every restart,
Home at about 12-13 s. A far-end call a few seconds after switching off reaches voicemail as quickly as with airplane
mode (journey `poweroff_unreachable`).

## Why URC 3052 never arrives

**Cause (stock vendor bug, proven offline): the modem's completion line is a
bare `+EIMSDEREG`, and the vendor RIL only dispatches lines that start with
`+EIMSDEREG:` (with a colon). The line is dropped before any handler, so
RFX53574 / URC 3052 is never generated, for this port's client or for stock Android's
ImsService.** Nothing in our client, slot filter, client id or shutdown order
loses it, and no IMS-specific client or socket would receive it.

Modem side (`md1rom.elf` from `md1img`, MIPS16e; addresses are the ELF's
load addresses, file offset + 0x8fffffcc):

- The ATP command table entry `+EIMSDEREG` at 0x913769a4 has the command
  handler 0x90112871 (sends IMC message 0x7588) and the confirmation handler
  0x90112bf5 (pointer at 0x913769c4).
- The confirmation handler loads the literal at 0x90112c28, the string
  `+EIMSDEREG` (0x91378fec, no colon, no parameters), copies it with the strcpy
  at 0x9132232c, takes its length with the strlen at 0x9132323c and passes
  buffer and length to 0x900fc43c with a0 = 0x33. 0x900fc43c is the URC
  writer: its other callers send `+EIMSPDN: "init"` and the `+EIF:` reports.
  The emitted line is therefore exactly `+EIMSDEREG`.
- The surrounding strings show the flow: `imc_mngr_power_off_req_handler`,
  `imc_reg_set_ims_dereg_ind_to_imcb_para` (to the AP's volte_imcb,
  `imcb_imc_ims_dereg_ind_handler` -> `imcb_send_ua_dereg_req`),
  `imc_reg_send_mngr_dereg_cnf`, and the modem setting
  `poweroff_ims_dereg_timer`.

Vendor RIL side (`libmtk-ril.so`, Thumb):

- `RmcImsControlUrcHandler::RmcImsControlUrcHandler` (0x1ec4ec) calls
  `registerToHandleURC(table 0x2f0e68, 11)`; entry 0x2f0e74 points to
  `+EIMSDEREG:` (0x114da4, with colon). That string has no other reference.
- The handler is registered on channel 0 (`RIL_URC_READER` in the
  `channelIdToString` table at 0x2ecacc): `RfxHandlerManager::registerHandler(
  createInstance, c_id 0, slot_category 0)` at 0x1ed46a..0x1ed470, log
  "registerHandler slot_category = %d, c_id = %d". The request handler that
  sends `AT+EIMSDEREG=%d` (`requestImsDereg`, 0x1eb808) is registered on c_id 3
  (`RIL_CMD_READER_3`) at 0x1ec444..0x1ec454.
- Dispatch: `RfxHandlerManager::processMessage` (0x1634c0) ->
  `findListByChannel` (URC type 4 -> per-channel list +1440 + channel x 20) ->
  `findMsgHandlerInternal` (0x162cb0), which matches non-specific URCs with
  `RfxMisc::strStartsWith(line, prefix)` (0x153b34). That function returns true
  only when the whole prefix is consumed, so `+EIMSDEREG` does not match
  `+EIMSDEREG:`. With no handler the message ends in mtkLogE "processMessage,
  no one register id: %d" (RfxHandlerMgr). The same holds on any channel the
  line could arrive on: no handler registers a shorter matching prefix.
- `RmcImsControlUrcHandler::onHandleUrc` (0x1ec570) itself tests the bare
  `+EIMSDEREG` (0x11bacd) at 0x1ec65e and would branch to `handleImsDereg`
  (0x1ecb48: `obtainUrc(53574, slot, ints{slot})`); it is never reached. The
  registration string and the test string disagree.
- Had it been produced, the path to us is open: `RtcImsController::onInit`
  (0x1ee5b8) registers 14 URCs from 0x127ea0, 53574 included;
  `RtcImsController::onHandleUrc` (0x1eed32) forwards each with
  `responseToRilj`; `RfxRilAdapter::responseToRilj` (0x168cbc) maps it with
  `msgIdToId` (3052) and, for the default dispatch rule 0 (set in the
  `RfxMessage` constructor, 0x151636), calls `RFX_onUnsolicitedResponse`
  (0x2a2cfc), which calls `RIL_Env.OnUnsolicitedResponse` (our
  `unsolicited()`) with the message's slot. Only rule 1 skips that call.

Stock Java expects the same event: `ImsRILAdapter.deregisterImsWithCause`
sends `IMtkRadioEx.imsDeregNotification(serial, 1)`; `librilfusion.so`
`mtkRadioEx::imsDeregDoneInd` forwards to `ImsRadioIndication.imsDeregDone`
(0xbec = 3052), whose registrants are ImsService's `EVENT_IMS_DEREG_URC`. On
this firmware that indication can never fire either.

Ruled out: the IMS stack is still running when the request is sent
(`flip-radio-shutdown` stops before `flip-android` and `sendsigs`; `flip-ims`
only stops reacting once `/run/flip-radio-shutdown` exists; nothing stops
volte_* earlier), and `unsolicited()`'s `slot != 0` return is not involved
(the slot would be the URC channel's slot, 0).

**On the phone (an ordinary reboot with the RIL at log level 3):** the RIL log shows
`AT> AT+EIMSDEREG=1`, the AP IMS stack's `imcb_imc_ims_dereg_ind_handler`, then `AT< +EIMSDEREG` (bare, as
traced), the IMS stack's "IMCB send UNREGISTERED to IMC", and only then `AT< OK` for the request. The shutdown
record of that reboot: no URC 3052 and no registration report 3041 in the 5 s wait (URCs 3096, 3133, 3140, 3088,
3085, 3002, 1009; 3043 only after radio off), `dereg=110` (the 5 s bound). Report 3041 = 0 cannot end the stage either:
nothing sends it in that window.

**What the bridge does** (`build/tools/flip-rild.c`): the answer to request 2082 is the completion. The modem answers
only after the deregistration (the log above), so the stage ends there instead of waiting out the 5 s bound on every
shutdown; the bound still applies to a request that is not answered (`dereg-timeout` in the host tests). Stock's
ImsService waits for the same never-delivered event; the order is otherwise stock's. Verified on the phone: shutdown
stages complete 0/0/0 with IMS deregistration confirmed.

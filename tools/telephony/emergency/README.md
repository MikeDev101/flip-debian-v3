# Emergency numbers, emergency dial and callback modes

`ecc.c/.h` (no allocation, no I/O; its checks run in `tools/test-all.sh`): keeps the RIL's emergency number list,
decides whether a dialled string is an emergency call, and fills the native payload of request **151**.
ABI and rules: [docs/telephony/J-emergency-dial-abi.md](../../../docs/telephony/J-emergency-dial-abi.md); routing:
[docs/telephony/M-emergency-routing-audit.md](../../../docs/telephony/M-emergency-routing-audit.md).

## Emergency dial (`build/tools/rild-ecc.h`)

- `rild-ecc.h` includes this library as one translation unit.
- URC 1052 → `ecc_list_update` under the mutex; a malformed list is logged and the previous one kept.
- `command()`: a dial string that matches goes out as request **151** with the entry's category and routing 0
  (unknown), so the RIL applies its own routing rule; everything else takes the ordinary request-60 path. SIM state
  feeds the no-SIM defaults. This RIL does not emit 1052 without a reported framework connection, so the candidates
  come from the 3GPP defaults plus the RIL's own `ril.ecclist` property, re-read at each dial while no 1052 list
  exists.
- Host fake RIL: request 151 recorder and `AT+TESTECC=` list injection.
- Tests: `patches/test_rild_emergency.py`; the device build (`tools/build-stock-radio.sh`, bionic, `-Werror`) also
  proves the ARM32 struct sizes (24/12/16) through static asserts.

Around it (stock behaviour):
- It must pass the "radio is shutting down", airplane, no-SIM and PIN-locked guards: the RIL powers the radio itself.
- No call-log entry, and call/SMS blocking is suspended for 2 h afterwards.
- Earpiece + SAR, in-call screen and `+FLIPCALL` reporting as for a normal call; End still ends it.
- Never dial 911/112 to test; the request-151 branch is proven on the host with the fake RIL.

## Emergency callback mode (`build/tools/rild-ecbm.h`)

Stock: URC **1024** enter / **1033** exit, request **99** to leave.
- State published as device input `ecbm` (0/1, the same mechanism as `earpiece`) and `+FLIPECBM: entered/exited`
  events.
- `AT+FLIPECBM?` → `+FLIPECBM: 0|1`; `AT+FLIPECBM=0` sends request 99 (the state changes when the modem confirms
  with 1033, never optimistically).
- While `ecbm` is 1 the interface shows the callback-mode indicator; a non-emergency dial or data action first asks
  to leave it; the modem ends it by itself after its timer (stock 5 minutes).
- Tests: `patches/test_rild_ecbm.py`; SMS callback mode: `patches/test_rild_scbm.py`.

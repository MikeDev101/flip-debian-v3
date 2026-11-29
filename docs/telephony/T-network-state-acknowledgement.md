# "Network state changed" must be acknowledged (RIL_REQUEST_OPERATOR)

Unless every "network state changed" notification is acknowledged with RIL_REQUEST_OPERATOR, the stock library repeats
it every 3 s for as long as the radio is on, and each repeat makes the bridge poll the modem, in standby too.

## What it looks like on the phone
- `/run/flip-modem.events` held one `+FLIPDEVICE: slot=4` line (a data-registration poll) every 3.0 s since boot:
  20 a minute, 3333 in 2 h 46 min, at the same rate with the screen off.
- `strace` of the adapter, one cycle, nothing unsolicited from the modem before it:
  `AT+CPIN?`, `AT+CEREG?`, `AT+CGREG?`, `AT+CREG?` (the adapter's refresh after unsolicited 1002), then the vendor
  library's own data-registration query (`AT+E5GOPT?`, `AT+PSBEARER?`, `AT+ECAINFO?`, `AT+ELTEBWINFO=1`, `=0`), the
  same answers every time. Each cycle also woke the interface (it watches the event log) and made the stock
  processes look up dozens of system properties (the cost of those lookups was measured separately).

## Why: the stock library repeats itself until the system polls
`/vendor/lib/libmtk-ril.so` (disassembled with `arm-linux-gnueabihf-objdump -d -M force-thumb`; addresses of the
UPEJ build):
- `RmcNetworkHandler::isNeedNotifyStateChanged` (0x20a468): if its per-slot flag is set, it clears the flag,
  advances a per-slot counter, sends `RFX_MSG_URC_RESPONSE_VOICE_NETWORK_STATE_CHANGED` (0xc978, RIL unsolicited
  1002) and posts event 0xc9a2 to itself with the counter's value, delayed 3,000,000,000 ns.
- `RmcNetworkHandler::onHandleRetryNotifySystem` (0x20c994) handles 0xc9a2: **if the counter still has that
  value, it sends 0xc978 again and re-arms the same 3 s event.** It repeats until the counter moves.
- The counter moves, and the flag is set again, in one place only:
  `RmcNetworkRealTimeRequestHandler::onHandleRequest` (0x21ac14), in the branch for message 0xc934, right after
  `requestOperator` (0x21ac54-0x21ac74): the handling of RIL_REQUEST_OPERATOR (22). (The call is resolved through
  the library's PLT to `requestOperator`; that request 22 is the one that reaches it is confirmed on the phone:
  sending it stops the retry.)
- Stock's `ServiceStateTracker.pollState` answers every unsolicited 1002 with OPERATOR, DATA_REGISTRATION_STATE,
  VOICE_REGISTRATION_STATE and QUERY_NETWORK_SELECTION_MODE, so on stock the first notification is acknowledged
  and the retry never fires.

A client that answers 1002 with its own registration queries and request 21 only, never request 22, has every
notification taken as lost and repeated for ever.

## What the bridge does
`build/tools/flip-rild.c` `operator_poll`: on unsolicited 1002 the bridge sends RIL_REQUEST_OPERATOR as well.
The reply is not used (the operator's name and code come from the SIM and the registration). Nothing else changes:
a real change is still polled at once, and the library's own limit of one notification per 3 s stays.

## Proof
- Host: the fake library of `tests/test_rild.py` models the retry (every 30 ms until request 22, 40 at most);
  `test_network_state_changed_is_acknowledged_with_the_operator_request`: one notification, one request 22, no
  retry. With the request taken out it fails (0 != 1).
- On the phone: the 3 s poll lines stop after the change.
- Guard on every deploy: `tools/acceptance/regress/checks/60-budgets.silent` item `radio-polls` counts the polls
  in the event log's last 10 minutes (budget 100; the loop gives 200).

## Not covered
- Standby drain itself is not measured (it needs the phone unplugged). This removes a known cost, it
  does not prove the budget.
- The other variants' libraries (4058R/C/E/L, T408DL) were not disassembled; the fix is what stock's own poll
  does, so it is right for them as well, but the addresses above are the 4058G's.

# Emergency callback mode, and emergency calls in the call log

Built 2026-11-23. **Host-tested only**: proving any of it on the phone takes an emergency call, which is never made
in a test. Stock, read from the 4058G's TctGcsTeleService and telephony-common:

## The mode (after an emergency call, the network may call back)
- **The phone leaves it itself** (ImsPhone `handleEnterEmergencyCallbackMode`, `handleTimerInEmergencyCallbackMode`,
  `mExitEcmRunnable`): `ecm_exit_timer` (`ro.cdma.ecmexittimer`, default 300 000 ms) after it began, the time stopped
  while a call is up and started again when the calls end, a wake lock held all the while. Here the radio adapter
  does it (`build/tools/rild-ecbm.h`): request 99 when the time runs out, tried again a minute later if refused, the
  wake lock `flip-ecbm` (released when an adapter starts, in case one died in the mode), and the end published as
  `/run/flip-device/ecbm-ends` (wall-clock seconds, 0 while stopped).
- **What the screen shows** (EmergencyCallbackModeService, the IMS wording): an ongoing notification titled
  "Emergency Callback Mode" with a countdown chronometer ("Until %s" only when the carrier sets
  `carrier_show_ecm_notification_complete_time_bool`, which this carrier does not), "The phone is in emergency
  callback mode" while in a call, ticker "Entered Emergency Callback Mode". Here: a row first in Notifications (Clear
  all leaves it; "Clear all" shows only when something can be cleared) and a notice when the mode begins (not when
  the interface starts with it already on, as stock's ticker).
- **Open** (EmergencyCallbackModeExitDialog): "Emergency Callback Mode", "The phone will be in emergency callback mode
  for 4:37 minutes.\nDo you want to exit now?" (stock formats the time left as m:ss inside its plural). Here through the
  OS's shared confirmation (Exit / Cancel, as the airplane-mode question) instead of Yes / No; Exit sends
  AT+FLIPECBM=0 and says "Exiting Emergency Callback mode".
- Not done: stock's "not available in emergency callback mode" question when a blocked action is tried (which actions
  an IMS callback mode blocks on this firmware is not traced); the status-bar icon.

## Emergency calls in the call log
Stock CallLogManager logs an emergency call only when the carrier allows it (`allow_emergency_numbers_in_call_log_bool`,
false by default; true for a few carriers such as China Mobile and KT). The adapter writes `+FLIPCALLECC: <index>`
before such a call's records (its number on the adapter's live emergency list); call_store.py leaves the call out
unless the resolved carrier config says true (an unreadable config is the default).

## Tests
`tools/telephony/emergency/patches/test_rild_ecbm.py` (timer, a call stopping it, a refused exit, the published end;
a mutant ignoring calls fails), `tests/test_rild.py` (the mark), `tests/test_call_store.py` (left out, a call beside it
logged, the carrier value), `test_callback_mode_ui.py` (the row and its question under qemu). Captures 470-475.

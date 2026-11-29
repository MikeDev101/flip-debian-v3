# Emergency alerts: history, acknowledgement and presentation

## The adapter (`flip-alert`)

The one-shot `flip-alert` adapter reads the receiver's separate, bounded history ([D](D-emergency-alerts.md)).
`snapshot-ui` returns the unread count and the oldest unread warning; `list-ui` lists the history; `show-ui ID` returns
a complete body. `read ID` and `read-all` acknowledge without deleting text or changing duplicate suppression; ids are
stable and do not include the read state. All readers and writers share the receiver's lock; updates use file fsync,
atomic rename and directory fsync. A failed write leaves the warning unread for a retry; a corrupt history is reported,
never overwritten. `FLIP_ALERT_ROOT` selects an isolated history, so fixtures never mix with real broadcasts.

`apply` writes the per-network channel ranges from the stock table and the saved alert switches, then asks the RIL
bridge to apply them. Presidential (national) alerts cannot be switched off; Severe follows Extreme; test categories
default off. A carrier change uses the same saved preferences.

## Presentation

As stock FPWea ([D2](D2-alert-presentation.md)): it follows the ringer mode, never interrupts an active call (its screen
and audio stay; the alert waits in history), queues alerts and keeps history.
- The alert page shows the full, scrollable body and time, with OK on the softkey; further warnings queue behind it.
  Back, OK and End dismiss explicitly; a GUI restart keeps the unread state.
- Notifications link to unread alerts; Clear all acknowledges without deleting history. The category switches are
  under Notification settings.
- With the lid closed, an alert lights the outer display's banner and leaves the main display off (incoming texts
  behave the same way).
- The stock tones are decoded once during runtime extraction with host ffmpeg, kept only in the private runtime, and
  played through the audio service with a dedicated request that leaves the saved media route unchanged and refuses
  during a call and in quiet-test mode. The vibration uses the stock 10.5 s cadence; both stop on dismissal or a call.
- The bridge applies channel sets only after the stock SMS-ready URC 3012: before it, the RIL queues
  GSM_SET_BROADCAST_SMS_CONFIG ("SMS Md isn't ready yet") until the request deadline. A manual apply before then
  answers `ERROR SMS modem not ready` at once. One temporary worker serialises automatic and manual applies,
  coalesces changes and stops after four failures; a product-default table is used until the carrier's is ready.

## Tested

- Host: ARM/LVGL tests for keys, restart preservation, call priority and closed-lid behaviour; the adapter, policy,
  receiver and audio-service tests; waiting for SMS ready, bounded failures, radio off and on, channel-file changes,
  changes during an apply; durable acknowledgement, stable ids, ENOSPC, corrupt history, mandatory channels, saved
  switches.
- On the phone, with isolated fixtures: reassembly, queue advance, durable read state, restart preservation, scrolling
  an eight-page body to its last line, the outer banner, Settings and history navigation. The alert tone was measured
  from the loudspeaker by the phone's own microphone ([privileges](../platform/privileges.md)). The channel set is
  applied after every boot and recovery.
- Not proven: reception of a real broadcast, ETWS primary on a network, geographical targeting, reminders, broad font
  coverage, the vibration cadence by touch.

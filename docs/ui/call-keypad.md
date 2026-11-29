# In-call keypad

During a connected call the digit keys, star and pound send tones to the other end. Press starts a tone and
release stops it. The screen shows the last sixteen keys typed. Digits stay off the outer display and out of
command arguments and logs.

One tone pair is in flight at a time. A fast sequence keeps its order even when a release arrives before the start
reply. Covering the call screen, closing the lid or ending the call releases the active tone and drops pending
digits. The modem adapter independently stops a tone if the call disappears or a release cannot arrive; it applies
a 90 ms minimum to a normal release and a five-second ceiling to a held tone. Uncertain delivery stops the sequence
so the interface does not replay it into a menu. A queued key carries its call's generation, so a late result from
an earlier call cannot clear the next call's sequence.

The implementation uses the same [stock requests](../telephony/in-call-tones.md) for CS and VoLTE calls.

## Tests

- The ARM fixture drives the real call page and shell with a substitute radio peer: ten rapid digits, held and
  released keys, call coverage, lid and call end; 16 fault cases.
- The adapter fixture covers all twelve keys, invalid call states, exclusivity, a missing release and late replies.
- On the phone, in a live incoming call, the far-end line decoded all twelve symbols in order (0.71 s apart, End
  5.71 s after the last key). The adapter answers the capability query; LTE, IMS and SMS stay ready with it.
- Not covered: navigating a real IVR menu, and dense live sequences.

[Light call keypad](180-call-keypad.png) · [Dark call keypad](181-call-keypad-dark.png).

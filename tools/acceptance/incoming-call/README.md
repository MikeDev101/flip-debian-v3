# Incoming call, watched from the phone

`check.py` has the Google Voice far end call the handset while the phone records, every 0.1 s, the ring hook's
routing mark (`/run/flip-call-routed`, Route to voicemail) and its call records, and every 0.5 s a frame of
the main display. It prints whether the call rang on the phone and for how long, whether it was routed, what the far
end saw, and the frames taken while it rang (PNG, private: they can show the caller).

Why: on 2026-11-20 the line ended unrouted far-end calls after 2-6 s (or never delivered them), so "it rang briefly
and was logged Missed" proved nothing, and screenshots taken a few seconds after the ring came too late.

Acceptances it decides:
- Route to voicemail: `routed_mark_seen` true and no call screen in the frames (2026-11-20 03:59: routed, 1.0 s,
  five frames of Home).
- A call over the phone lock: lock screen, then "Incoming call", then the lock again (2026-11-20 03:57).
- Any incoming call: the call screen appears in the frames (2026-11-20 03:54).

Ringing is audible: run it only in an agreed audible window, or with Settings › Notifications › Ringtone set to Off.

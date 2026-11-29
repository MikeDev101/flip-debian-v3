# Event-driven IMS supervision

`flip-ims-watch` is a small static native process using inotify and signalfd. It owns the stock IMS daemons as a
subreaper and restarts them with their stock identities ([privileges](../platform/privileges.md)). Property changes and
exits of tracked services start a bounded one-shot state transition; temporary helper exits do not cause restarts.
Recovery failures use capped exponential backoff; a healthy idle owner has no periodic loop. It watches the property
file itself and re-arms after an atomic replacement, and watches its directory only while the file is absent, so
unrelated writes in /run do not wake it. SIGHUP reloads in the same process once a transition finishes, keeping its
children.

The IMS configuration comes from the stock device, carrier-pack and runtime properties: VoLTE, ViLTE, WFC, ViWiFi and
IMS support (the slot-one bit). Video and Wi-Fi calling stay off until their peers and user setting exist. A carrier
with IMS disabled does not start the four IMS services. The test SIM gives 1,0,0,0,1,1 from its own properties; that is
not a constant for any carrier.

Host tests use real inotify, atomic property replacement, orphan adoption, tracked versus temporary exits, exclusive
ownership and idle checks; the start-up lifecycle suite needs root for its stock uid/gid assertions. On the phone: LTE
and IMS register with all five stock service processes parented to the owner; about 364 KiB PSS; one context switch in
a 5 s awake sample. Modem crash recovery is covered in [radio-recovery](radio-recovery.md).

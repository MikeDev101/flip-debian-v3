# Stock carrier signal levels

`flip-carrier` resolves the phone's stock CarrierConfig at SIM setup and writes
private atomic `/run/flip/carrier-config.json` and `/run/flip/signal.conf` files.
It uses the selected carrier, parent network and stock defaults. Subscriber
identity is used only during selection, never serialized into these files.
Optional config failures clear old overrides and preserve radio startup.

The native RIL calculates a level from 0 to 4 using stock LTE metric selection,
RSRP/RSRQ/RSSNR thresholds, range checks, the RSRP-only flag and RSSI fallback.
EARFCN comes from typed request 21's verified 112-byte data-registration response.
Carrier boosts apply only to configured channel ranges. Unknown measurements or
channels never receive an invented boost. SIM removal clears cached readings.
Existing native inotify and asynchronous request handling cover config changes
and registration events; there is no new daemon or periodic cell polling.

The private status line preserves its first five fields and adds the level as
field six. The GUI draws it directly. Legacy modem frontend compatibility is
retained separately. `AT+FLIPSIGNALSTATE` exposes nonidentifying diagnostics.

## Tested

- Host: metric boundaries, carrier selection, unknown readings, channel-specific boosts, typed request 21 and the
  fallback.
- On the phone: the live stock thresholds were -115/-105/-95/-85 dBm; -91 dBm on EARFCN 5230 gave level 3, and the
  configured 6 dB boost correctly did not apply outside 600-1199 and 1950-2399; -123 dBm gave level 0.
- Only the inserted SIM has been tested on the phone; other carrier profiles and the unknown-carrier fallback are
  host-tested; a real SIM swap is not.

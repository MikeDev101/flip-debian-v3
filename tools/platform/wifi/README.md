# Wi-Fi components

`flip-wifi-config` owns the durable private saved-network store and raw SSID
identity. Its deployed interface and acceptance are in
[the platform notes](../../../docs/platform/wifi-saved-networks.md).

`flip-wifi-event` is the one owner of Wi-Fi address requests: a one-shot called by `flip-wifi` directly
(`ACQUIRE`) and, for every later association, by the watcher `flip-wifi` starts with each supplicant
(`wpa_cli -B -i wlan0 -G 86400 -a flip-wifi-event`; -G: no PING to the supplicant every 5 s). It is in the install lines since 2026-11-17 and wired into
`flip-wifi`; host-tested, not yet verified on the handset. Inputs from `flip-wifi`: `FLIP_WIFI_GENERATION`
(events and results from an earlier supplicant are refused) and `FLIP_WIFI_AFTER_ADDRESS` (the clock sync).
It is also the only place a lease client is started or stopped (`RELEASE`): dhcpcd (since 2026-11-22; ISC dhclient before it) stays as a
renewer, so clients are found by name and interface argument, not by a pid file, and a change of network is
refused when one cannot be stopped.
It records itself in `<run>/action` (pid and start time) so it can be cancelled before the network changes.
Lifecycle, tests and handset acceptance: [the platform notes](../../../docs/platform/wifi-saved-networks.md),
section "Address lifecycle".

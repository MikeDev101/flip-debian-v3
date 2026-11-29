# Assisted GNSS probe (prototype)

`gnss-assisted.c` is `build/out/gnss-hal-probe.c` plus, **only with `FLIP_GNSS_ASSIST=1`**, what the stock
framework feeds the engine (docs/telephony/E-gnss-e911.md, "Verified AGPS-RIL interface"):

1. UTC from the system clock at start (`inject_time`, uncertainty 2000 ms), not only when the engine asks.
2. `extension("agps_ril")`, checked to be the 28-byte table, `init` with callbacks that live for the session.
3. Slot `0x18` `update_network_availability(available, apn)`, then slot `0x14`
   `update_network_state(uint64 handle, bool connected, uint16 capabilities, const char *apn)` as the stock 2.1 HAL
   calls them. Handle = ifindex of `FLIP_GNSS_IFACE`; `connected` needs `FLIP_GNSS_CONNECTED=1` **and** an existing
   interface; capabilities: NOT_METERED (1) with `FLIP_GNSS_UNMETERED=1`, NOT_ROAMING (2) unless `FLIP_GNSS_ROAMING=1`.
4. A missing or wrong-size extension prints `assist=no_agps_ril` / `assist=agps_ril_size_N` and the session goes on
   standalone. Output stays counts only (satellites, fixes, set-ID/ref-location requests), never coordinates.

Without `FLIP_GNSS_ASSIST` the probe uses standalone mode. `FLIP_GNSS_DURATION=900` allows a 15-minute
receiver session that ends early on a fix. Invalid durations are rejected before the vendor module is loaded.
The table offsets and 12-byte callback structure are checked at build time.

## Proof (host only)
`test_gnss_assisted.py`: the probe built for ARM runs under qemu against `fake_gps_module.c`, an ARM fake of
`gps.default.so` that logs calls and invokes both AGPS-RIL callbacks at their stock offsets. The test reproduces
a crash with the original size-prefixed callback and verifies both counters with the corrected table. The test also
covers startup order, network flags, a missing or incomplete extension, the 900-second limit, and invalid durations.

## Not covered
- The corrected build opened the real handset HAL in passive mode. Four invalid duration values were rejected
  before opening it, and no daemon remained. Active reception and the real mnld response to assistance still
  need a handset test.
- `EPO_ENABLE=1` in `/data/vendor/gps/gps.conf` (step 2c of the plan) is a config write for the deployment, not
  done here. Set-ID / ref-location requests are only counted, not answered (SUPL is later).
- The capability bit values are from IAGnssRil 2.0 (NOT_METERED=1, NOT_ROAMING=2); the stock HAL's passing of those
  bits unchanged is inferred from the call site, not traced value-by-value.

## On-phone acceptance (after the standalone outdoor session)
Build with the probe's usual flags, then with LTE data up:
`FLIP_GNSS_ACTIVE=1 FLIP_GNSS_ASSIST=1 FLIP_GNSS_IFACE=<data iface> FLIP_GNSS_APN=<apn> FLIP_GNSS_CONNECTED=1 FLIP_GNSS_DURATION=180`.
Pass: `assist=sent connected=1`; the mnld log shows `network_state ... is_connected=1`; EPO/QEPO files appear in
`/data/vendor/gps/`; outdoors, time to first fix below the standalone run's. With data off: `connected=0`, no download.

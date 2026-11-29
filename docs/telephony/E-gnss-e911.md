# GNSS and E911 positioning on Debian

**State:** the stock GNSS engine runs under Debian with its stock identity and downloads its orbit data, but no
position has been produced: every session so far ran indoors and heard no satellite. The deciding test is a standalone
session outdoors (`tools/telephony/gnss/gnss-session.sh 900`), which needs a person outside with the phone. No daemon
starts automatically; there is no location interface.

## How stock locates an emergency call

- **LTE/VoLTE emergency calls:** the network asks for the position over the control plane (LPP through the modem).
  The stock chain is **modem ⇄ `mtk_agpsd` (`/dev/ttyC2`) ⇄ `mnld` (the GNSS engine) ⇄ `gps_drv`**. `mtk_agpsd` gets the
  emergency-call indication **from the modem** (`emergency_call_ind`, 0 dialled / 1 ended), extends the session
  (`emergency_ext_secs`) and overrides "location off" for emergencies. **No Android framework is needed** for this
  loop; the user-plane path (SUPL NI) uses the same daemons.
- `+EIMSGEO` / RIL 3088→2128 is only the **Wi-Fi-calling** E911 path (WFC is off).

## The stock pieces

| Piece | Stock definition |
|---|---|
| `gps_drv.ko` | `init.gps_drv.rc`: `on property:vendor.connsys.driver.ready=yes insmod /vendor/lib/modules/gps_drv.ko` (after WMT) |
| nodes | `/dev/stpgps`, `/dev/stpgps2` gps:gps 0660; `/dev/ttyC*` radio:radio 0660; `/dev/ttyMT1`, `ttyMT2` system:system 0660 (init.connectivity.rc). `/dev/gps_emi` does not exist: the stock kernel has `CONFIG_MTK_GPS_EMI` off |
| dirs | `/data/vendor/gps` 0770 gps:system; `/data/vendor/log/gps` 0770 gps:system; `/data/vendor/agps_supl` 0771 gps:system (mtk_agpsd_p.rc); the binaries also reference the legacy `/data/agps_supl/` |
| `mnld` | `/vendor/bin/mnld`, class main, **user gps (1021)**, groups gps inet misc sdcard_rw sdcard_r media_rw system radio wakelock, **cap WAKE_ALARM**, init socket **`mnld` stream 660 gps:system** |
| `mtk_agpsd` | `/vendor/bin/mtk_agpsd`, class main, user gps, groups gps radio inet sdcard_r sdcard_rw misc system, init sockets **`agpsd` 660 gps:system, `agpsd2` 660 gps:inet, `agpsd3` 660 gps:inet** |
| config | `/vendor/etc/MNL_Config.xml` (GnssMode 6 = GPS+GLONASS+Galileo+BeiDou), `/vendor/etc/gnss/agps_profiles_conf2.xml` and `gnss/carrier/` (SUPL profiles per carrier) |
| sockets between them | `mnl2hal`/`hal2mnl_hdlr` (HAL↔mnld), `/data/agps_supl/agps_to_mnl`, `mnl_to_agps` (made by the daemons) |

Stock libc's ids, verified on the phone: gps 1021, inet 3003, misc 9998, sdcard_rw 1015, sdcard_r 1028, media_rw
1023, system 1000, radio 1001, wakelock 3010.

## Running a session

`tools/telephony/gnss/gnss-session.sh [SECONDS]` builds `tools/telephony/gnss-fix/gnss-assisted.c` against the stock
bionic libc and runs `gnss-session-phone.sh` on the phone: loads `gps_drv` if absent (and unloads it after), sets the
GNSS SAR input to 1 before and 0 after (read back from the radio), starts `mtk_agpsd` and `mnld` with the stock
identity and init sockets (`setpriv`, `android-init-socket`, `android-run --logged`), and runs the client preloaded
into a stock bionic executable. It ends every process it started, reports counts only (never a position), and refuses
when mnld or mtk_agpsd already run or android-shim or connsys is down. `FLIP_GNSS_ASSIST=1` adds assistance;
`FLIP_GNSS_TRACE=1` lists the names each daemon looks up.

The client: the phone's `gps.default.so` has a 44-byte legacy GpsInterface; its callback validator at 0x7e2c requires
56 bytes, unlike generic layouts; the position-mode wrapper forwards six arguments. Its wake-lock callback needs
CAP_BLOCK_SUSPEND (`kernel/power/wakelock.c` requires it besides file access), so only the client gets it; `mnld` keeps
only CAP_WAKE_ALARM.

### Assistance (AGPS-RIL)

On stock the framework (GnssLocationProvider and `com.mediatek.gnss.nonframeworklbs`) injects time and location and
reports the network; `gps.default.so` forwards these to `mnld` (`hal2mnl_update_network_state`, `..._availability`,
`hal2mnl_gps_inject_time`, `..._location`). `mnld` has its own EPO/QEPO downloader (servers
`https://repodownload.mediatek.com/` and `https://rgepodownload.mediatek.com/`; files `EPO_GPS_3_*.DAT`, `QEPO_*.DAT`,
`MTKNAV.DAT` under `/data/vendor/gps/`), and retries hourly without a network. The assisted client injects UTC at start
and publishes the active network through this module's AGPS-RIL interface, traced from its disassembly:

| Table offset | Entry | Evidence |
|---|---|---|
| `0x04` | `0x7c31` | stores the callback table pointer at state offset `0x3a8`; the callbacks must stay alive for the session |
| `0x08` | `0x7c41` | PLT `0x9a20`, `hal2mnl_set_ref_location` |
| `0x0c` | `0x7cb9` | PLT `0x9a30`, `hal2mnl_set_id` |
| `0x10` | `0x7cf5` | PLT `0x9a40`, `hal2mnl_ni_message` |
| `0x14` | `0x7d31` | PLT `0x9a50`, `hal2mnl_update_network_state` |
| `0x18` | `0x7dad` | PLT `0x9a60`, `hal2mnl_update_network_availability` |

The 28-byte `mtk_agps_ril_inf` is exported at `0xacfc`. Stock `android.hardware.gnss@2.1-impl-mediatek.so` calls offset
`0x14` at `0x1a462` from `AGnssRil::updateNetworkState_2_0` with a 64-bit network handle in `r0:r1`, the connected flag
in `r2`, 16-bit capability flags in `r3` and an APN string pointer on the stack; the old `updateNetworkState` at
`0x1a180` calls neither slot. `updateNetworkAvailability` calls offset `0x18` at `0x1a512` with a Boolean and an APN
pointer (a separate message). The callback table passed to `init` is three pointers with no size prefix (stock
`AGnssRil::sAGnssRilCb` at `0x27d08`, 12 bytes); the module loads the first pointer at `0x8c98` and the second at
`0x8cb0` for identity and reference-location requests.

### Name lookups

Bionic's `getaddrinfo` asks netd through `/dev/socket/dnsproxyd`, and without an answer it queries 0.0.0.0:53, where
nothing listens: every stock program fails to resolve names (mnld's EPO download failed with curl 26). android-shim
serves `dnsproxyd` (`build/tools/android-dnsproxy.h`): the request is answered with Debian's resolver in netd's wire
format (errors and flags translated to bionic's numbers), one thread per request so a slow DNS server never holds the
property and log sockets; other commands fail at once. Host test `tests/test_android_dnsproxy.py`. Verified on the
phone: the EPO servers, localhost, an unknown name (EAI_NONAME 8), and the stock SUPL profiles' servers (supl.google.com,
supl.vodafone.com, supl.attmex.mx, ...) resolve; an IPv6-only lookup of a server without an IPv6 address answers
EAI_NODATA (7), as stock netd does.

## What the sessions show (all indoors)

- Standalone: mnld as uid 1021 with CapEff exactly CAP_WAKE_ALARM, mtk_agpsd as uid 1021 with no capabilities; NMEA
  flows (about 14 sentences/s) with SV callbacks, **0 satellites, 0 fixes**; SAR profile 4 during and 0 after; nothing
  left running.
- Assisted over Wi-Fi: mnld asks for the set-ID and the reference location (it takes the network as up) and downloads
  the orbit data (`EPO.DAT` 48384, `MTKNAV.DAT` 25720, `QEPO.DAT` 4032, `QEPO_GA.DAT` 1584 bytes). The 9 satellites "in
  view" are predicted from the orbit data; none has a signal (SNR in GSV).
- Idle, both daemons together: no CPU ticks or context switches over 10 s, combined PSS about 5.8 MiB, no wake lock.
- The receive path checks out as far as it can indoors: the antenna amplifier pin (host LNA pin 118, read from
  `/sys/devices/platform/1000b000.pinctrl/mt_gpio`) goes from input/0 to output/1 during a session and back after
  (`118: 0000000100` → `0111000100` → `0000000100`); AP NVRAM GPS and the modem calibration file (**ML4A_000** on this
  variant) open; `mtkgps.dat` is writable; `vendor.service.nvram_init` is Ready; the stock `WMT_SOC.cfg` has
  `co_clock_flag=1`. That proves access, not the calibration contents or clock accuracy.

If an outdoor session still hears nothing, the remaining suspects from the stock binaries' strings are the clock
(`wmt_drv`'s `co_clock_type = N, TCXO mode | co-TSX mode` line and mnld's TCXO buffer line, "calibration read from AP
NVRAM" versus defaults) and the amplifier timing.

## Acceptance

1. A fix outdoors, cold (no `mtkgps.dat` or EPO) and warm (EPO present); time to first fix; no download while location
   is off; wakeups within budget with both daemons running.
2. The daemons as automatic services, with no restart loop.
3. Emergency location: trace the modem's requests in a controlled test environment. A carrier-provided 933 line tests
   an ordinary call only: it is not an emergency call, proves neither LPP, the emergency indication nor accuracy, and is
   never added to the emergency list. 911 and 112 are never dialled for acceptance.

A user-facing location client (maps, time zone) would load the stock HAL (`gps.default.so` /
`android.hardware.gnss@2.1-impl-mediatek.so`) through android-run; `lbs_hidl_service` and
`vendor.mediatek.hardware.lbs@1.0` carry the location-setting and SUPL toggles (defaults are fine). Not built.

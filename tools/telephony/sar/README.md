# sar: Wi-Fi SAR transmit-power backoff (M1)

`flip-wifi-sar` (static ARM one-shot, `make arm`) + `wifi_sar.c/.h` library; `make test` = 20 checks with a mock
ioctl serving the **stock driver's own private-ioctl table** (`stock_priv_table.h`, extracted verbatim from
vendor `wlan_drv_gen2.ko`, 39 entries).

## Exact stock behaviour reproduced
- Actuator = vendor `iwpriv_system` (plain wireless-tools iwpriv): `SIOCGIWPRIV` → `set_txpower` is sub-ioctl
  **0x19** of the unnamed real ioctl **0x8BEC** (`IW_PRIV_TYPE_INT | 4`, not fixed) → `iwreq.u.data` =
  {pointer = int32 args, length = count, flags = 0x19}. Resolved from the driver at run time.
- Profiles (vendor `sar_wifi.rc`): normal `4 0` · head `2 0 37` · head-data `2 0 31`.
- Decision (`wifi_sar_decide`): only Wi-Fi station (status 1) or hotspot (3) select a profile; earpiece off →
  normal; earpiece on → head, or head-data when cellular data is moving. Status 4/other → do nothing.

## Inputs (stock meaning and producer)
| Property | Meaning | Stock producer | Debian source (wiring) |
|---|---|---|---|
| `sys.rf.sar.status` | 1 station, 3 hotspot, 4 no Wi-Fi SAR requirement | stock Wi-Fi service (Wi-Fi APEX; string also in init) | flip-wifi up/down (no hotspot yet → 1 or 4) |
| `vendor.headset.wifi.sar` | 1 = earpiece (receiver) is the active voice output; boot 0 | stock audio HAL `audio.primary.mt6739.so` | call-audio route events (earpiece vs speaker/headset/BT) |
| `sys.rf.sar.datalink` | 1 when cellular data activity is IN/OUT/INOUT, 0 when NONE/DORMANT; updated only while Wi-Fi is connected or hotspot on; boot 0 | `DcTracker.updateDataActivity` (polled counters) | **no polling**: use "cellular bearer up AND Wi-Fi up" — never under-reports (head-data is the lower power), so it stays within the stock limit |

Call `flip-wifi-sar auto STATUS EARPIECE DATALINK` (or a profile name) from those existing events only when a value
changes; also once after wlan0 comes up (the driver starts at its default). Acceptance: during an earpiece call
with Wi-Fi connected the driver receives head/head-data; after the call, normal.

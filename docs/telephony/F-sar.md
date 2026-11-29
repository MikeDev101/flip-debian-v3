# SAR (RF exposure) transmit-power backoff

On stock, two mechanisms lower transmit power when the phone is at the head. This port reproduces both; the
call/earpiece path is verified on the phone. The GNSS engine input is not wired to a production GNSS lifecycle, and no
RF compliance measurement has been made.

## Cellular: TCL `TctSarReducer` (`/system/priv-app/TctSarReducer`, MtkCommonSarService + CommonSarReceiver)

- Config for this model (res): `AT_ERFIDX_enabled=true`, `AT_ERFIDX_ScenarioAdd_enabled=true`,
  `AT_ERFTX_enabled=false`, `common_sar_enabled=false`, `custom_scenario=OFF`, `sar_mode=21` (0x01|0x04|0x10),
  `sar_reset_commands=AT+ERFTX=4`.
- Scenario bitmask (CommonSarReceiver): **0x01** = in a call AND the earpiece is the active voice device AND not
  airplane mode (phone at the head); **0x02** = Wi-Fi hotspot on; **0x04** = GNSS engine active;
  **0x08** = body-proximity sensor near. Bits are set/cleared on the corresponding event (PHONE_STATE,
  STREAM_DEVICES_CHANGED, AIRPLANE_MODE, WIFI_AP_STATE, GNSS callback).
- Output on every scenario change: **`AT+ERFIDX=1,<scenario>`** sent through the raw OEM hook
  (`invokeOemRilRequestRaw`, i.e. RIL request 59; flip-rild can use the AT pass-through 60 with the same text).
- `sar_mode=21` enables the earpiece (head) and GNSS inputs on this model; hotspot (0x02) and proximity are not
  enabled (no SAR sensor). The mode-bit → input mapping was read from smali; the scenario encoding and the command
  text are exact, and the modem accepts `AT+ERFIDX=1,1` and `AT+ERFIDX=1,0` (OK, IMS stays registered).

## Wi-Fi: vendor `sar_wifi.rc` (exact)

Inputs: `sys.rf.sar.status` (1 station, 3 hotspot, 4 none; set by the Wi-Fi service),
`vendor.headset.wifi.sar` (1 = earpiece active; set by the **stock audio HAL** `audio.primary.mt6739.so` itself),
`sys.rf.sar.datalink` (1 = mobile data up; set by DcTracker). Boot: datalink 0, headset 0.

| status | earpiece | mobile data | command |
|---|---|---|---|
| 1 or 3 | 0 | – | `iwpriv_system wlan0 set_txpower 4 0` (default) |
| 1 or 3 | 1 | 0 | `iwpriv_system wlan0 set_txpower 2 0 37` |
| 1 or 3 | 1 | 1 | `iwpriv_system wlan0 set_txpower 2 0 31` |

## This port

`tools/telephony/sar/flip-wifi-sar` drives Wi-Fi through the exact stock iwpriv ABI, resolved from the driver
(sub-ioctl 0x19 of 0x8BEC); see its README for the inputs.

The audio service publishes the actual speech route atomically (`earpiece` in /run/flip-device); the RIL bridge
combines it with off-hook call states. Its existing inotify and
bounded asynchronous policy machinery applies cellular scenario changes and
the Wi-Fi library directly. There is no new daemon, resident interpreter or
periodic SAR polling. One bounded temporary worker handles a Wi-Fi ioctl, so
driver latency cannot block call commands. `AT+FLIPSARSTATE` reports desired,
applied and error counts without identifiers.

Stock 44-byte data-call lists (URC 1010 / request 57) supply bearer state. Any active
or dormant bearer selects the stricter head-data profile, conservatively
avoiding Android's periodic byte-counter sampling. This may retain the stricter
limit while an IMS bearer remains up. Wi-Fi startup publishes a fresh event;
the native owner replays the profile after driver initialization even if the
desired value is unchanged. A generation check covers a restart during an
in-flight ioctl. New RIL generations replay the current state.

Verified on the phone with calls on the earpiece and a controlled MMS bearer:

| State | Cellular applied | Wi-Fi applied |
| --- | --- | --- |
| Idle | 0 | normal (`4 0`) |
| Earpiece call | 1 | head (`2 0 37`) |
| Earpiece call with bearer | 1 | head-data (`2 0 31`) |
| After hang-up | 0 | normal |

All transitions reported zero command and ioctl errors; the Wi-Fi start-up hook replays the profile; a new RIL replays
the current state. Host tests cover route changes, hang-up, bearer changes, the GNSS bit composed synthetically, Wi-Fi
restart races, bounded failures and the audio-route publication; the ioctl library is checked against the stock
driver's table.

This verifies the software controls and the stock driver's commands, not RF measurements or certification, nor
headset or Bluetooth routes. The `gnss` input is applied by the GNSS session runner around a session (profile 4 during,
0 after, verified on the phone; [GNSS](E-gnss-e911.md)) and otherwise stays 0; no running-process proxy is used.

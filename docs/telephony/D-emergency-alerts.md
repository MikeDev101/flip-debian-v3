# Emergency alerts (cell broadcast: WEA/CMAS, EU-Alert, ETWS) on Debian

Stock: `/system/priv-app/FPWea` (TCL's build of the AOSP CellBroadcastReceiver) and CellBroadcastServiceModule; the
framework enables channels through the RIL. This port applies the same channel set through the stock RIL, stores every
page durably, and presents alerts as stock does ([D2](D2-alert-presentation.md), [alert history](alert-history.md)).
The channel set is applied and verified on the phone; no real alert has been received yet, and ETWS primary
notifications cannot be tested in the US.

## Channels (tools/telephony/cellbroadcast)

`channels.json`: default = the stock FPWea arrays; overlays = AOSP CellBroadcastReceiver android11 for 26 countries
(`values-mccXXX`) and 25 networks (`values-mccXXX-mncYYY`), including Israel 919-922 (0x397-0x39A), Japan ETWS, Taiwan
PWS, Chile, Peru, Mexico, Korea, Netherlands NL-Alert, Greece, Romania, Lithuania, UAE. `cell_broadcast.py MCC MNC`
prints the merged `start end` ranges; categories follow the receiver: presidential always on (even with the main
switch off), extreme, severe, AMBER, public safety and emergency on, tests off unless the country or the user enables
them; the geo-fence trigger channel always on. `carrier_runtime.alert_channels()` writes the per-network ranges to
`/run/flip/cb-channels` at SIM setup (US: 4352-4354, 4356, 4370-4379, 4383-4392, 4396-4397, 4400; Israel adds 919-922;
an unknown network gets the stock default). `flip-alert apply` rewrites it from the saved alert switches.

The modem's factory set on the test SIM was only 4356 and 4400 (`+CSCB: 0,"4356,4400",...`), which leaves WEA
presidential, extreme, severe and AMBER unreceived until the set is written; `cell_broadcast.py 311 480 "<reply>"`
prints what is enabled and missing.

## RIL requests and the modem commands behind them

1. **90** GSM_SET_BROADCAST_SMS_CONFIG: an array of pointers to `RIL_GSM_BroadcastSmsConfigInfo {int fromServiceId,
   toServiceId, fromCodeScheme 0, toCodeScheme 255; unsigned char selected 1}` (20 bytes), one per range, datalen =
   count × pointer size.
2. **91** GSM_SMS_BROADCAST_ACTIVATION: int[1] = **0** (0 activates).
3. Optional: 2014 SET_ETWS (Japan), 2009 broadcast language.

| Request | What the stock RIL sends (libmtk-ril `RmcGsmSmsRequestHandler`) | Read-only check |
|---|---|---|
| 90 set config | `AT+ECSCBCFG="<channels>","--"`; channels are singles `%d` and ranges `%d-%d`, comma separated (`handleSetGsmCbSmsCfg` @0x23a59c) | `AT+ECSCBCFG?` → `+ECSCBCFG: "<channels>","<languages>"` (what request 89 uses, `handleGetGsmCbSmsCfg` @0x23a214) |
| 91 activation, `int[1] = v` | **two** commands: `AT+ECSCBSW=<v == 0 ? 1 : 0>` and `AT+ETWS=<v == 0 ? 5 : 0>` (`handleGsmCbSmsActivation` @0x23ab2c): activating cell broadcast also arms ETWS | `AT+ECSCBSW?` → `+ECSCBSW: <n>` (request 2120) |
| 2014 SET_ETWS `int[1]` | `AT+ETWS=<n>` | |
| 2009/2010 language | `+ECSCBLAN` | |

`parse_channels()` accepts both reply forms, `format_channels()` produces the stock string, `missing_channels()`
compares. `AT+ECSCBCFG?` and `AT+ECSCBSW?` are what stock reads; prefer them to `AT+CSCB?`.

Received: URC **1021** NEW_BROADCAST_SMS (a raw CB page, GSM 88-byte or UMTS format) and **3010** ETWS notification.

## When the set is applied

The stock receiver registers for `BOOT_COMPLETED`, `CARRIER_CONFIG_CHANGED`, `SERVICE_STATE` and `LOCALE_CHANGED`
(action strings in `FPWea.apk`; the logic is the AOSP 11 CellBroadcastReceiver it is built from):

| Event | Stock action | This port |
|---|---|---|
| Boot completed | set channels (90), activate (91) | once the backend serves and the SIM is ready |
| Carrier config changed (SIM loaded or swapped) | rebuild the per-network ranges, apply | after `cb-channels` is regenerated |
| Service state changes **to** in service or emergency only | apply again (the modem can lose the set across radio off, airplane mode or reset) | registration becoming 1 or 5 after not being registered; after every backend restart |
| Locale changed | apply again | when the interface language changes |
| An alert switch changes | apply | `flip-alert apply` |

`build/tools/rild-cb.h`: `AT+FLIPCB` reads `/run/flip/cb-channels`, sends request 90 then 91 `int 0`, and replies
`+FLIPCB: <ranges>`; `AT+FLIPCBSTATE` reports the applied generation. Applying is idempotent; a missing or malformed
table, or a failed request 90, never deactivates or narrows what the modem has; nothing is applied while the radio is
off. Verified on the phone: alert channels applied after every boot and modem recovery.

## Receiving

- **Pages.** URC 1021: each page is written durably (0600, fsync, rename) to `/var/lib/flip/alerts/*.cb` before
  `/usr/local/sbin/flip-alert-event` runs (through flip-hookd). Bursts coalesce to one processor run plus a follow-up
  pass, with bounded retries on failure and recovery of retained pages at start.
- **ETWS primary** (URC 3010, `build/tools/rild-etws.h`): the modem's `+ETWS: <int>,<int>,<int>,"<str>"[,"<str>"]`
  becomes, in `handleNewEtwsNotification` @0x23c42c, a 20-byte native struct (`RfxEtwsNotiData`): `{ int a; int b;
  int c; char *plmn /* +0x0C */; char *security /* +0x10, NULL when absent */ }`; librilfusion `mtkRadioEx::newEtwsInd`
  @0x74644 maps it to `EtwsNotification {warningType, messageId, serialNumber, plmnId, securityInfo}`. The stock
  framework's `MtkEtwsNotification.getEtwsPdu()` builds a **56-byte** page from it: bytes 0-1 serial number, 2-3
  message id, 4-5 warning type (each the low 16 bits, big endian), then 50 bytes of security information. So the first
  integer is the full 16-bit warning-type field, which is exactly the TS 23.041 primary page the parser decodes. The
  bridge checks the struct size, builds the page as stock does and hands it to the same durable path. The PLMN string
  is not used (stock uses it only for duplicates). ETWS secondary notifications arrive as ordinary pages on 4352-4359.
- **Decoding** (`cb_pdu.py`, pure and bounded, never raises on network input): 3GPP TS 23.041 pages (serial number,
  message identifier, DCS, page i/n), reassembly of multi-page alerts, GSM 7-bit (with extension characters) and UCS2
  with language, the UMTS format, the ETWS primary page, the 24 h duplicate rule per geographic scope, update numbers,
  and the per-country category.
- **Processing** (`alerts.py`): pages → reassembly → duplicate rule → category → `/var/lib/flip/alerts/alerts.jsonl`
  (last 200, 0600; no network identity stored). Pages are removed only after the alert is on disk; incomplete
  multi-page alerts keep their pages for an hour. Writes continue short writes, fsync the file, rename and fsync the
  directory; history is written first, then duplicate state, then pages are removed, and the duplicate rule is seeded
  from the history, so a lost `seen.json` cannot store an alert twice.

## Ages that survive a clock change

The network sets the clock while alerts arrive, so the 24 h duplicate rule and the 1 h wait for missing pages do not
compare calendar times. Every stored time carries the boot it was taken in (`/proc/sys/kernel/random/boot_id`) and the
boot-time clock (`CLOCK_BOOTTIME`, which counts suspend):

| Stored instant is from | Age used | If it cannot be known |
|---|---|---|
| this boot | difference of the boot-time clock, whatever the calendar did | |
| another boot | difference of calendar times, only when the stored one is at or after 2025-01-01 and not after now | duplicate entry: forgotten (the alert may be shown twice, the safe error); waiting page: kept, its hour starts again |

`seen.json` rows are `[serial, msg_id, plmn, lac, cid, calendar, boot, uptime]` (rows without the boot fields are read
as "another boot"). `pages.json` (private, written only when the set of waiting pages changes) remembers when each
waiting page was first seen. History lines carry `boot` and `uptime`; `received` is the calendar time at reception, as
shown. `cb_pdu.py` takes the time as an argument and is given a timeline where now is 0.

Limits: after a reboot with an unset or reversed clock an alert already shown can be shown once more (chosen over
hiding one); a waiting page gets up to one extra hour per reboot; `received` shows 2010 if the alert arrived before the
clock was set.

## Tests

`test_cell_broadcast.py`; `test_cb_pdu.py` (encodings, multi-page out of order, UMTS, ETWS primary, duplicates, update
numbers, 5000 random malformed pages, categories); `test_alerts.py` (short writes, ENOSPC, zero-length write, fsync and
rename failures leave everything unchanged and the retry stores the alert once; clock jumps both ways, suspend,
reboots with plausible and untrustworthy ages, a two-page alert across a jump, lost duplicate state rebuilt from
history; single-rule mutations fail it); the bridge's alert and ETWS tests against the fake RIL;
`make-test-pages.py` builds synthetic pages for the alert screen. Acceptance on a real network: the required monthly
test or an operator test broadcast; real alerts are never triggered.

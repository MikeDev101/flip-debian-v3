# Radio start-up order: stock RIL first

Every image boots the radio in stock's order: the stock RIL starts on a cold modem and sends its own start-up
commands, so it sees the SIM's one-time signals. The older order (our own bootstrap AT list, then the RIL on a warm
SIM) remains only as a fallback. Background: [P-ril-takeover-order.md](P-ril-takeover-order.md).

## What stock does (libmtk-ril, muxreport)

1. **The RIL sends every bootstrap command itself.** Nothing in the bootstrap lists is missing from stock:

   | Bootstrap command | Sent by stock in |
   |---|---|
   | `ATE0Q0V1`, `AT+CMEE=1`, `AT+CMER=1,0,0,2,0`, `AT+ICCID=1`, `AT+ESIMS=1` | `RmcRadioRequestHandler` constructor @0x24af80 |
   | `AT+EBOOT=0` | `enableSilentReboot` @0x24beec (0 or 1, see 3) |
   | `AT+EDSBP=2` | `updateSupportDSBP` @0x24c058: `AT+EDSBP=<persist.vendor.radio.mtk_dsbp_support>` (2 here) |
   | `AT+EIAREG=1`, `AT+ECCAUSE=1` | `RmcDcPdnManager::initAtCmds` |
   | `AT+CEREG=3`, `AT+ECSQ=1` | `RmcNetworkRequestHandler` constructor |
   | `AT+CLIP=1` | `RmcSuppServRequestHandler` constructor |
   | `AT+CMGF`, `AT+CNMI` | `notifySmsReady` @0x23cdb8 on `+EIND: 1`: `AT+CMGF=0`, `AT+CSMS=1`, `AT+CNMI=1,2,2,1,1`, `AT+CPMS="SM","SM","SM"` (PDU mode) |
   | `AT+EDALLOW=2,1`, `AT+ECNCFG=...` | `requestSyncDataSettingsToMd`; `AT+EDALLOW=1` in the `RmcDcMsimReqHandler` constructor / request 123 |
   | `AT+EGTYPE=1`, `AT+EFUN=1` | radio power request 23 |

2. **The RIL start-up ends with `AT+EPOC` and `AT+EFUN=0`** (same constructor, major-SIM path @0x24b37e/0x24b3a2),
   before radio power turns RF on. A bootstrap that sends `AT+EFUN=1` first therefore registers twice; RIL-first
   registers once.
3. `AT+EBOOT=1` with `resetRadio()` in that constructor is the *SIM-switch* branch (main protocol mismatch), not
   crash handling. Crash handling is `muxreport <case>`, which sets `vendor.ril.mux.report.case` and resets the modem
   by ccci ioctl; the restarted RIL's `enableSilentReboot` then sends `AT+EBOOT=1` (case table, or
   `vendor.gsm.ril.eboot`, or not a normal boot-up), so the modem comes back **without asking for the SIM PIN again**,
   and clears the property. Because the modem was reset, the one-time SIM and SMS URCs come again while the RIL
   listens. Stock never restarts the RIL onto a warm SIM ([radio-recovery.md](radio-recovery.md)).
4. The SIM stays powered across `AT+EFUN=0` (that is flight mode); SIM files are readable with RF off.
5. **The RIL powers RF by itself once it has seen the SIM state.** `RtcRadioController::onSimStateChanged`
   @0x24d9ec sends an internal request (message 0xDCCD) to `RmcRadioRequestHandler::bootupSetRadioPower` @0x24c590:
   unless `persist.vendor.radio.airplane.mode.on` is `true` (or the device is under CryptKeeper) it sends
   `AT+EFUN=<mode>` computed from `persist.vendor.radio.sim.mode` (unset here: all SIMs on). So RF cannot be held back
   until the carrier step; airplane mode across a reboot works only because that property is in the store before the
   RIL starts ([persistent-properties](../platform/persistent-properties.md)).

## The order (`flip-modem`, `ril_first`)

| # | Step | Notes |
|---|---|---|
| 1 | NV mounts, property service (carrier-pack properties of the last SIM), `ccci_fsd`, `ccci_mdinit`, `ccci_rpcd`, wait for `md1:4`, `gsm0710muxd`, wait for the channels | `ccci_mdinit` consumes the SBP code here |
| 2 | `flip-stock-radio start`: no flip-modemd, no bootstrap AT list | the RIL constructor does the bootstrap and SIM power while listening: card type, `+EIND: 1`, phonebook ready all arrive; the RIL turns RF on when the card state arrives |
| 3 | `flip-ims start` | |
| 4 | the carrier step through `flip-radio-restore`: `flip-carrier auto` (reads CPIN/CIMI/CRSM, writes the APN table and `EIAAPN`, publishes the carrier config), data settings, SMS indication settings | a re-attach only when the modem's stored initial-attach profile differs from this SIM's (first boot with a new SIM) |
| 5 | `flip-ims wait-ready`; publish `/run/flip-radio-configured` | |

Radio power never waits on a SIM: no SIM, a PIN-locked SIM or an unreadable one still gets RF (emergency calls);
only the carrier step is skipped or retried.

**One carrier writer per backend generation.** A cold modem's status transition can already start the backend's
restore hook while `ril_first` runs the carrier step. Both go through `flip-radio-restore`, whose outer lock serialises
them; inside it, a still-current `<pid> ok` marker returns without reprogramming, and pending, failed or
other-generation work is retried. The same coordinator does carrier, data, SMS and IMS setup after crashes and cold
boots. Concurrency and stale-marker cases are host-tested.

**Radio power payload.** Stock `RtcRadioController::requestRadioPower` reads offsets 0, 4 and 8 of the request 23 data
(`librilfusion` supplies `{on, forEcc, preEcc}`). The bridge supplies all 12 bytes for start-up and shutdown and clears
both emergency flags; its fake RIL rejects a short payload and checks all three values both ways.

## Carrier pack and SBP

The operator pack (`optr`, SBP code) is chosen from the SIM's MCC/MNC but consumed by `ccci_mdinit` before the SIM can
be read, on stock as well: stock boots the modem with the last pack and switches after the SIM loads. So the modem
boots with the last SIM's pack, and if this SIM needs another one the pack is published and the modem reset once
([carrier-pack-lifecycle.md](carrier-pack-lifecycle.md)). The static SBP belongs to `ccci_mdinit`; the dynamic SBP
(`AT+EDSBP`, then the modem's `+EDSBP:` URC) belongs to the RIL, and nothing else sends it.

## Failures

| Failure | Behaviour |
|---|---|
| SIM never settles | RF on anyway; the carrier step runs when the SIM-ready URC arrives (restore hook) |
| `flip-carrier` fails (unknown SIM, AT error) | RF on with the modem's stored profile; the hook retries (3 attempts); status shows carrier setup incomplete |
| PIN/PUK required | RF on (emergency only); carrier step after unlock, through the SIM-ready URC |
| No SIM | RF on; the emergency list falls back to the no-SIM defaults |
| Pack switch reset fails or repeats | bounded per boot; the old pack kept and reported |
| The RIL cannot start (library or linker failure) | the bootstrap order (`flip-modemd` and the AT list) gives AT-level service; logged |

`/etc/flip/radio-ril-first` (shipped in the image) selects this order; removing it selects the bootstrap order.

## Measured on the phone

With `tools/telephony/boot-order/check-radio-start.sh` on the 4058G:
- RIL-first: no failures: SMS ready (`vendor.sms.md.ready=1`), 6 of 6 emergency numbers, alert channels applied.
- Bootstrap order: LTE and IMS up, but `vendor.sms.md.ready` unset (SMS-domain requests parked), 4 of 6 emergency
  numbers, alert channels not applied, unchanged after 175 s.

A cold boot reaches LTE and IMS about 30 s after the kernel starts, with SMS ready, the full emergency list and every
configured US warning range; the number of registration episodes is not observed (the bridge's log has no raw CEREG
stream). The RTC keeps the time across reboots: before registration and without a host sync the system clock already
reads the right time; a boot started with the RTC deliberately in 2010 was corrected to the network's time (system and
RTC) and the zone set from the serving country, within the same boot.

RIL-first runs through daily cold boots, backend kills, modem resets and flight-mode cycles, with data contexts and MMS
working. Not yet proven: a SIM swap to another operator.

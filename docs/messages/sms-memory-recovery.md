# SMS storage-full recovery

The native RIL saves and fsyncs every incoming PDU before acknowledging it. A save that fails is answered with nack
0xD3 (memory full), and the network then holds incoming texts until the phone reports memory available again.

## Reporting memory state

The native policy owner sends typed request 102 with one integer: 0 for storage unavailable, 1 for available. It
reports again when the backend and SIM become ready. A failed-save report cannot be coalesced away by a quick
recovery: the full report must complete before availability is reported, and availability stays pending until the
modem acknowledges it.

Storage checks use stock's StorageManager full threshold, 1 MiB (`DEFAULT_FULL_THRESHOLD_BYTES` and
`sys_storage_full_threshold_bytes` in this phone's framework), plus directory and write permissions and read-only
mount state. After a fault, a temporary worker proves an 8 KiB write with file and directory fsync before availability
is reported, and removes its file. Slow or failing storage does not block call acceptance, and at most one probe
exists. An epoch stops an older successful probe from undoing a newer failed save.

While healthy, the adapter runs stock's storage check (`DeviceStorageMonitorService`, `DEFAULT_CHECK_INTERVAL` 30 s,
level FULL when usable space is at most 1 MiB, no hysteresis): every 30 s of CLOCK_MONOTONIC, as the serve loop's
poll timeout (like stock's uptime handler it neither advances nor wakes in suspend), and at once on the `storage`
nudge that `flip-sms-event` writes after each ingested text. The check measures without writing (mkdir, stat,
statvfs, access on the spool directory; no thread, no file). At the full level, or with the spool unwritable or
read-only, it logs `+FLIPSMS: storage at the full threshold` and takes the failed-save path (`memory_failed()`, one
state, one owner): request 102 with 0 goes out before any save has failed, so the network holds texts instead of
delivering them into a full phone. Nothing more is sent while the state holds. While blocked, spool cleanup notifies
through the existing inotify input; a 30-second retry covers space freed elsewhere and failed memory reports, and
availability is reported only after a proven write. Once availability is acknowledged, the healthy check resumes. No
daemon or interpreter is added. Source: `build/tools/rild-sms-memory.h`. `AT+FLIPMEMORYSTATE` exposes the policy
state without identifying data.

## Tests

- Host: device-state and adapter tests (unavailable to available, recovery without a new incoming SMS, a second
  failure during a probe, failed availability reports, no idle wakeups after recovery).
  `tools/telephony/sms-memory/test_sms_memory.py`: 12 tests against the real adapter (fake RIL, usable space set
  through a host-only statvfs shim): available at boot then silence while checks run; full at boot; exactly 1 MiB is
  full with no failed save and no nack, 1 MiB + 4 KiB is not; fall, rise, fall reports exactly 0, 1, 0; healthy checks
  write nothing; the nudge checks at once; a failed save after the proactive report sends no second full; the check
  never undoes a failed save; a refused full report is retried; one check per period; no extra wakeup within a second
  at the 30 s period. `run_checks.py` there: on the adapter without the proactive check exactly the 10 proactive tests
  fail; 9 mutants caught.
- On the phone, an isolated static ARM fixture made a real file save fail with a fake RIL: nack, 1020, storage
  repaired, 1021; no temporary files left. The stock RIL accepts request 1021 with error 0.
- On the phone, journey `storage_threshold`: with usable space brought to 512 KiB (not exhausted) the adapter reported
  memory full (102, 0) before any save failed; a far-end text sent then was held by the network (no receipt, row or
  spool file; every store intact); with space freed it reported available (102, 1) and the held text arrived once.
- On the phone, journey `storage_exhausted` (no block free for unprivileged writers): a draft written at full is
  refused with "not saved"; in the latest run the held text arrived 2 min 43 s after memory-available. Earlier runs saw
  the network hold it far longer, so a prompt redelivery after exhaustion is not proven.
- Not covered: a power cut while the storage is full.

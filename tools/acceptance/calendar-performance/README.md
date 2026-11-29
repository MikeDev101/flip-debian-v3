# Calendar maximum-store performance probe

Times the Calendar core on a full store through its real API: `measure.c` creates 2,000 valid series with
`cal_store_save` (its real durable writes; four weekly instances each, 200 all-day DATE events and 1,800 timed UTC
events), then measures

- scan: all 2,000 serialized series, no skips;
- month expansion: all 8,000 expected occurrences;
- day collection: 2,000 occurrences copied into a bounded result array.

Each measurement asserts complete counts and no skipped or unavailable entries; the host and ARM checksums must
agree. Each duration has seven samples (min, median and max are reported). Peak memory is the executed image's
VmHWM (`getrusage` also counts the Python launcher). These are API timings, not screen latency, GUI memory or
cold-storage figures.

```sh
python3 -I tools/acceptance/calendar-performance/check.py [--work-root DIR] [--revision REV] --output result.json
python3 -I tools/acceptance/calendar-performance/check.py --phone [--revision REV] --output result.json
```

The runner copies the core files of one committed revision (default HEAD) and the shared atomic writer into a
private source tree before compiling for the host and for ARM under QEMU, so uncommitted edits are never measured;
every compiled input is hashed in the result. `--work-root` must exist (default: the host's temporary directory,
often tmpfs). `--phone` runs through `tools/flip run`'s disposable directory as the interface's user, requires
persistent ext4, and checks the data directory is empty afterwards; no person's Calendar is opened.

`test_calendar_performance_snapshot.py` checks that dirty working files and later edits cannot change the measured
inputs, and that an unknown revision fails instead of using working files.

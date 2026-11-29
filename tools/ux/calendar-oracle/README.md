# Independent Calendar timezone oracle

**Offline native sanitizer and static ARM/QEMU proof only. No phone command, core change or timezone-policy change.** This tests the real, frozen `cal_rules.c/h` against expectations computed without importing or calling the C core.

## Reference and reproducibility

`tzif/` contains exact snapshots of nine host IANA TZif inputs, identified by SHA256 in `tzif-manifest.json` (host tzdata **2026c**, not a claim about the handset's installed data or the newest available release). They are UTC, New York, Berlin, Lord Howe, Kathmandu, Apia, Sao Paulo, Dublin and Casablanca. IANA timezone database data is public-domain reference data. These small binary inputs make the reference reproducible from a clone even if the next host tzdata package differs.

`generate.py` loads those bytes with `ZoneInfo.from_file`. It tries fold0 and fold1, converts each candidate to UTC and back, and accepts it **only if every original local field round-trips unchanged**. A nonexistent local time has no candidate, not an adjusted hour/day. A fold keeps both candidates and the specified core policy chooses the earliest UTC one. Eighteen explicit human-readable UTC anchors independently pin the important offset/gap/fold boundary values in `manual-anchors.json` before data generation succeeds.

Recurrence expectations are a small separate Python civil iterator using `datetime`, `calendar.monthrange`, explicit weekday/interval rules, and the zoneinfo resolver. It is not a port/import of C's civil-date arithmetic or its offset-search loop. Invalid dates and nonexistent recurrence starts are absent and do not consume COUNT; EXDATE removes a valid counted position. Timed DTEND produces the master's exact UTC duration; all-day DATE spans use nominal civil days. Reminder expectations subtract explicit nominal days in local civil fields, resolve them independently, then subtract the remaining elapsed portion. P1DT25H and P2DT1H have equal total minutes but remain distinguishable across DST. Explicit PT24H is elapsed and differs from a nominal P1D when the civil day is not 24 hours.

`fixtures.json` is the frozen expected result, including error classes and all original occurrence identities. Generation never runs the C binary to discover an expected value. `emit.py` only renders those fixed numbers into compact C fixture data. The C offset callback reads a generated transition table from the frozen TZif inputs; it never calls localtime/mktime/tzset or changes process/global TZ. Stored transition boundaries are verified through ZoneInfo at t-1/t/t+1, with a six-hour guard-range check of the POSIX continuation. The bounded table covers the core's supported local dates and offset probes; it is a fixture, not a proposed production timezone implementation.

The generator records Python and its TZif parser source hash because it uses the standard-library private TZif reader solely to enumerate stored transition instants. The actual offset and local validity oracle is ZoneInfo itself. A different Python/parser version can require explicit reference regeneration/review; it cannot silently rewrite the expected results during a test run.

## Run

```
python3 -I tools/ux/calendar-oracle/check.py --regenerate-check --output /tmp/calendar-oracle-proof.json
python3 -I tools/ux/calendar-oracle/negative_controls.py
```

The first command independently regenerates and compares the frozen reference, copies one exact C source closure into a private directory, then builds/runs native ASan+UBSan and static ARM/QEMU with warnings as errors. `base-source.json` refuses an unreviewed core change. The original production sources are not patched. The runner compares host TZ environment, Python timezone state and `/etc/localtime` content before/after; the C fixture independently checks its TZ environment. No test sets or restores a timezone because none changes it.

The second command first requires a passing baseline; every negative must compile and then fail a named oracle assertion. Compiler/setup/sanitizer accidents do not count as caught controls. It checks latest-vs-earliest fold, gap normalization, COUNT consumption of gaps, wall-vs-exact duration, all-day nominal-vs-elapsed, explicit PT24H, flattening mixed nominal durations, monthly clamping, rounded-hour offsets, and wrong independent resolution/series/reminder values. Both architectures run these controls.

## Coverage and current strict refusals

**Native sanitizer and static ARM/QEMU each passed 17,656 assertions:** 851 resolutions (630 unique, 119 gaps, 78 folds, 18 date-range refusals and 6 invalid-field refusals), 79 series with 1,752 emitted occurrences, and 103 reminders (76 deadlines, 17 disabled, 10 strict refusals). Twenty-two nonexistent original recurrence identities are checked as absent. All 12 negative-control variants were caught on both architectures: **24/24 compiled failures**. Eighteen manual UTC anchors pin the independent reference. Coverage includes five-minute neighborhoods of folds/gaps with exact edge seconds; 30-minute Lord Howe DST; Kathmandu's 45-minute offset and 1986 quarter-hour midnight gap; Apia's 24-hour skipped date; Sao Paulo's missing midnight; Dublin and Casablanca's unusual DST transitions; local and UTC UNTIL, leap/31st/last-day rules, biweekly BYDAY, EXDATE and maximum COUNT730; and every zone at/beyond the 1970 and 2037 local-date bounds. Exact/first occurrence APIs and no-result output preservation are exercised too.

Supported-case success and **strict refusal** are separate verdicts. Six complete series queries intentionally refuse an unrepresentable end/missing midnight or date-bound violation. Ten reminders refuse a missing nominal target midnight or a nominal date before 1970. All refusals check the exact error; failed reminder queries also check unchanged deadline and next-reminder outputs. Recurrence queries publish no partial callbacks on error. The fixture does not call a refusal a working all-day event. The elapsed controls remain valid when the nominal target is missing.

The stock evidence is [stock-missing-midnight.md](stock-missing-midnight.md): the provider stores/expands all-day dates in UTC, while the app calls `Time.normalize(true)` for local projection. Our strict local-midnight policy therefore is **not established stock parity**. Exact stock normalized results, user-visible acceptance and reminder wake behavior still need an approved policy and physical proof. No silent normalization is introduced to make these tests green.

This is a bounded independent oracle for the specified core semantics, not a complete RFC5545 engine, an exhaustive worldwide timezone/recurrence proof, handset platform-callback/TZif verification, a scheduler/ledger test, UI test, alarm-wake test, or performance-budget measurement. The 1970–2037 model and current refusals are tested as written; accepting or extending them is a separate product decision.

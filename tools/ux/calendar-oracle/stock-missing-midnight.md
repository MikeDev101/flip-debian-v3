# Stock all-day normalization around a missing midnight

Read-only firmware audit, 2026-11-23. No Android boot, no phone command and no core-policy change. This is implementation evidence, not an observed stock behavior test.

Inputs are the handset's `FPCalendar.apk` SHA256 `4a0157ea5083b01b77830f4a3e6977987fd76859dd3b7952e77ca5adc36716e3` and `FPCalendarProvider.apk` SHA256 `1a02b8ec8355877a12aad58d0d0ba70a5ff140bcd09f145e361cf1bdd3c6b320`. These are the same stock images used by the existing Calendar audit. Class/method names below identify the evidence independently of temporary JADX paths.

## Provider representation

`com.android.providers.calendar.CalendarProvider2.fixAllDayTime` creates `Time`, calls `clear("UTC")`, loads the stored DTSTART and zeroes hour/minute/second if required. It writes the value through `toMillis(true)`; it repeats the process for DTEND in **UTC**. A seconds-valued duration is rounded up into whole `P...D` days. This routine does not try to resolve local midnight in Sao Paulo, Kathmandu or Apia.

`CalendarInstancesHelper.performInstanceExpansion` reads `allDay`; when true it chooses `"UTC"` for the recurrence iterator rather than the event's local zone. After expansion it also chooses UTC for the `Time` used to compute day/minute fields. Ordinary JADX omits this large method; single-class `--decompilation-mode simple --show-bad-code` exposes the `allDay` branch and its UTC assignments. The same class's non-recurring `updateInstancesLocked` path uses UTC for all-day `computeTimezoneDependentFields` as well.

`com.android.calendarcommon2.RecurrenceProcessor.expand` converts generated civil candidates with `mIterator.toMillis(true)`. The all-day iterator passed by the provider above is UTC, so an island's skipped civil date does not become a missing UTC midnight in that storage expansion.

## App-local conversion

`com.android.calendar.Utils.convertAlldayUtcToLocal` sets a `Time` to UTC, loads the UTC value, changes `time.timezone` to the requested display zone **without changing the civil fields**, and returns `time.normalize(true)`. `getNextMidnight` loads the local date, increments its day, sets hour/minute/second to zero and also calls `normalize(true)`.

Thus the stock app requests normalization for the local projection. It does not use the core's strict offset-round-trip rule and explicitly return a missing-midnight error there. However, this claim has not executed stock `android.text.format.Time`/`WallTime.mktime` on the problematic TZif inputs. The exact normalized instant or UI result for Sao Paulo 2018-11-04, Kathmandu 1986-01-01 or Apia 2011-12-30 is **not proven**. Calling `normalize(true)` alone is insufficient evidence to assert “always advance to 01:00” or “advance to the next day.” The stock phone's own historical timezone database may also differ from the oracle's frozen host tzdata2026c.

## Consequence for Debian policy

The current core expresses an all-day interval as two local midnights in an event zone. Missing local starts can be skipped as nonexistent recurrence candidates; an unresolvable local **end** makes the complete query fail EDOM, and a nominal-day reminder landing on missing midnight fails EDOM. Date arithmetic beyond the supported 1970–2037 local range fails explicitly. The oracle tests these as **current strict refusals**, rather than manufacturing a normalized expected time.

Those passing refusal tests do not establish that a complete user Calendar should reject or hide such all-day events. Stock's UTC date representation and app normalization are different. A future approved policy may need date-only storage/display, a specified local projection, or a defined earliest-valid-instant rule. An entirely skipped date is different from a one-hour missing midnight and must not silently become an adjacent date. That policy decision, its UI semantics and wake/reminder acceptance belong to the lead; no implementation is included here.

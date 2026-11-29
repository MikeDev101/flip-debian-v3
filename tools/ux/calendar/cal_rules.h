/* Calendar rules and iCalendar interchange, no I/O or process-global timezone changes.
 * All byte limits include NUL. Errors return -1 with errno; no partial parse result.
 * UTC windows use [from,to). Floating times use the callback's empty zone (phone zone).
 */
#ifndef FLIP_CAL_RULES_H
#define FLIP_CAL_RULES_H
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#define CAL_TITLE 257
#define CAL_LOCATION 257
#define CAL_NOTE 8193
#define CAL_UID 97
#define CAL_ZONE 97
#define CAL_TONE 257
#define CAL_EXDATES 64
#define CAL_OVERRIDES 16
#define CAL_ICS_MAX (256 * 1024)
#define CAL_MAX_SERIES 2000
struct cal_when { int year, month, day, hour, minute, second; };
/* AUTO is the editor's stock policy; explicit imports preserve their duration basis. */
enum cal_reminder_basis { CAL_REMINDER_AUTO, CAL_REMINDER_ELAPSED, CAL_REMINDER_NOMINAL };
#define CAL_REMINDER_MAX_LEAD (40320LL * 60 + 172800) /* total duration + maximum callback offset difference */
enum cal_frequency { CAL_ONCE, CAL_DAILY, CAL_WEEKLY, CAL_MONTHLY, CAL_YEARLY };
struct cal_rule {
    enum cal_frequency frequency;
    unsigned interval;               /* 1..366, 0 accepted as default 1 */
    unsigned count;                  /* 0 unlimited; otherwise <=730, includes DTSTART */
    struct cal_when until;           /* year 0 = none, inclusive; same zone as DTSTART */
    bool until_utc;                  /* UNTIL ends in Z */
    unsigned weekdays;              /* weekly BYDAY, Sunday bit0; 0 = DTSTART weekday */
    unsigned week_start;             /* WKST Sunday0..Saturday6, defaults Monday unless set */
    bool week_start_set;
    unsigned month;                 /* BYMONTH, 0 default */
    int monthday;                   /* BYMONTHDAY, 0 default; 1..31 or -31..-1 */
};
struct cal_event {
    char uid[CAL_UID], title[CAL_TITLE], location[CAL_LOCATION], note[CAL_NOTE];
    char zone[CAL_ZONE], tone[CAL_TONE];
    struct cal_when start, end;
    bool all_day;
    int reminder_minutes;           /* -1 none, 0 at start, <=40320 total minute-equivalent before */
    enum cal_reminder_basis reminder_basis;
    unsigned reminder_days;         /* NOMINAL's exact day component; rest stays elapsed (P1DT25H != P2DT1H) */
    unsigned sequence;
    int64_t stamp, modified;         /* UTC DTSTAMP/LAST-MODIFIED; 0 absent until first store save */
    struct cal_rule rule;
};
struct cal_override { struct cal_when original; struct cal_event event; };
struct cal_series {
    struct cal_event event;
    unsigned nexdates, noverrides;
    struct cal_when exdates[CAL_EXDATES];
    struct cal_override overrides[CAL_OVERRIDES];
};
struct cal_occurrence {
    struct cal_when original;       /* original local start, stable key through a moved override */
    int64_t start, end;             /* UTC seconds */
    const struct cal_event *event;  /* owned by the caller's series, valid while it lives */
};
typedef bool (*cal_zone_offset)(const char *zone, int64_t utc, long *offset, void *context);
typedef int (*cal_emit)(const struct cal_occurrence *occurrence, void *context);

bool cal_when_valid(struct cal_when when);
int cal_when_compare(struct cal_when a, struct cal_when b);
int64_t cal_wall_seconds(struct cal_when when); /* local fields as UTC, -1 invalid */
struct cal_when cal_when_from_wall(int64_t seconds);
struct cal_when cal_add_days(struct cal_when when, int days);
int cal_weekday(struct cal_when when);         /* Sunday=0, -1 invalid */
int cal_resolve(struct cal_when when, const char *zone, cal_zone_offset offset, void *context, int64_t *utc);
int cal_validate(const struct cal_series *series);
/* Semantic per-series failures may be quarantined by a collection consumer; resource,
 * permission and I/O errors remain fatal. Not a classifier for aggregate capacity errors. */
bool cal_series_error_local(int error);
/* Overlapping occurrences, sorted by start. emit may return nonzero to stop (returned unchanged).
 * Expansions are bounded at 10,000 candidate dates; E2BIG is explicit, never a truncated successful result. */
int cal_occurrences(const struct cal_series *series, int64_t from, int64_t to,
                    cal_zone_offset offset, void *zone_context, cal_emit emit, void *emit_context);
/* Exact stable recurrence identity, including an override moved far outside the original
 * date's window. Returns1 found,0 absent/excluded/outsideCOUNT/UNTIL,-1 error.
 * *out is unchanged unless found; its event pointer belongs to the caller's series. */
int cal_occurrence_at(const struct cal_series *series, struct cal_when original,
                      cal_zone_offset offset, void *zone_context, struct cal_occurrence *out);
/* Earliest actual instance, including moved overrides; ties follow the shared recurrence sort.
 * Returns1 found,0 absent over the supported date range,-1 error/bound; output unchanged unless1.
 * Uses at most16 bounded recurrence windows (up to4096days each); existing per-window work
 * limits remain explicit E2BIG failures, never a truncated successful absence. */
int cal_first_occurrence(const struct cal_series *series, cal_zone_offset offset,
                         void *zone_context, struct cal_occurrence *out);
/* Explicit editor choice: reset imported duration metadata to stock AUTO, days0.
 * Returns0 or-1 invalid lead/NULL; does not require an otherwise complete event draft. */
int cal_set_reminder_minutes(struct cal_event *event, int lead);
/* Effective nominal day component for a valid event, shared by interchange and scheduler. */
unsigned cal_reminder_nominal_days(const struct cal_event *event);
/* One occurrence's deadline:1 reminder,0 none,-1 error; output unchanged unless1.
 * Nominal days are subtracted in the event's zone, then the remaining elapsed seconds.
 * AUTO uses nominal days only for an all-day whole-day lead; explicit PT durations remain elapsed. */
int cal_reminder_deadline(const struct cal_occurrence *occurrence, cal_zone_offset offset,
                          void *zone_context, int64_t *deadline);
/* Earliest reminder deadline >=from, <to, including reminders for an event starting after to.
 * Returns 1 found, 0 none, -1 error. Call with now-7200 for stock's missed-reminder window. */
int cal_next_reminder(const struct cal_series *series, int64_t from, int64_t to,
                      cal_zone_offset offset, void *context, struct cal_occurrence *out, int64_t *deadline);
/* One UID/series per calendar (master + RECURRENCE-ID overrides). Unknown event semantics fail ENOTSUP.
 * Display-only X- properties are ignored. On parse error *series remains untouched. */
int cal_parse(struct cal_series *series, const char *bytes, size_t length);
/* Required bytes excluding NUL; always NUL terminates when capacity>0. -1 invalid input; ENOSPC if too small. */
int cal_format(const struct cal_series *series, char *out, size_t capacity);
/* Series scope operations are in-memory, all-or-nothing; writes are the caller's transaction. */
int cal_delete_occurrence(struct cal_series *series, struct cal_when original);
int cal_override_occurrence(struct cal_series *series, struct cal_when original, const struct cal_event *replacement);
int cal_end_before(struct cal_series *series, struct cal_when original);
#endif

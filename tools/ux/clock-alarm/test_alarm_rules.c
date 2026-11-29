/* Host tests of alarm_rules.c: next occurrence and repeat days, DST gaps and overlaps in four zones, a zone change,
 * wall-clock jumps both ways, snooze, auto-silence, missed while off, two alarms at once, the store, the words.
 *   cc -O2 -Wall -Wextra -Werror -o t test_alarm_rules.c alarm_rules.c && ./t      exit status = failures
 * run_mutations.py breaks alarm_rules.c on purpose and requires this to fail each time. */
#define _GNU_SOURCE
#include "alarm_rules.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int failures, checks;
#define CHECK(c) do { checks++; if (!(c)) { failures++; fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)
#define EQ(a, b) do { long long x_ = (long long)(a), y_ = (long long)(b); checks++; if (x_ != y_) { failures++; \
	fprintf(stderr, "%s:%d: %s == %lld, expected %lld\n", __FILE__, __LINE__, #a, x_, y_); } } while (0)
#define STR(a, b) do { checks++; if (strcmp((a), (b))) { failures++; fprintf(stderr, "%s:%d: \"%s\", expected \"%s\"\n", \
	__FILE__, __LINE__, (a), (b)); } } while (0)

static void zone(const char *name) { setenv("TZ", name, 1); tzset(); }
static time_t utc(int y, int mo, int d, int h, int mi, int s)
{
	struct tm t = {.tm_year = y - 1900, .tm_mon = mo - 1, .tm_mday = d, .tm_hour = h, .tm_min = mi, .tm_sec = s};
	return timegm(&t);
}
static time_t local(int y, int mo, int d, int h, int mi, int s)
{
	struct alarm_when w = {y, mo, d, h, mi};
	return alarm_resolve(&w) + s;
}
static bool when_is(struct alarm_when w, int y, int mo, int d, int h, int mi)
{
	return w.year == y && w.month == mo && w.day == d && w.hour == h && w.minute == mi;
}
static struct alarm make(unsigned id, int hour, int minute, unsigned days)
{
	struct alarm a = {.id = id, .hour = hour, .minute = minute, .days = days, .vibrate = true};
	snprintf(a.sound, sizeof a.sound, "/usr/share/flip/ringtones/1.wav");
	return a;
}
enum { SUN = 1, MON = 2, TUE = 4, WED = 8, THU = 16, FRI = 32, SAT = 64 };

static void resolve(void)
{
	zone("UTC");
	EQ(local(2026, 11, 18, 7, 0, 0), utc(2026, 11, 18, 7, 0, 0));
	EQ(alarm_resolve(&(struct alarm_when){2026, 2, 30, 7, 0}), -1);
	EQ(alarm_resolve(&(struct alarm_when){2026, 13, 1, 7, 0}), -1);
	EQ(alarm_resolve(&(struct alarm_when){2026, 4, 31, 7, 0}), -1);
	EQ(alarm_resolve(&(struct alarm_when){2026, 1, 1, 24, 0}), -1);
	EQ(alarm_resolve(&(struct alarm_when){0, 1, 1, 7, 0}), -1);
	zone("America/New_York");
	EQ(local(2026, 6, 1, 7, 0, 0), utc(2026, 6, 1, 11, 0, 0));           /* EDT */
	EQ(local(2026, 12, 1, 7, 0, 0), utc(2026, 12, 1, 12, 0, 0));         /* EST */
	EQ(local(2026, 3, 8, 2, 30, 0), utc(2026, 3, 8, 7, 30, 0));          /* gap: rings at 3:30 EDT */
	EQ(local(2026, 3, 8, 1, 59, 0), utc(2026, 3, 8, 6, 59, 0));
	EQ(local(2026, 3, 8, 3, 0, 0), utc(2026, 3, 8, 7, 0, 0));
	EQ(local(2026, 11, 1, 1, 30, 0), utc(2026, 11, 1, 6, 30, 0));        /* twice: the second (EST) one */
	EQ(local(2026, 11, 1, 0, 59, 0), utc(2026, 11, 1, 4, 59, 0));
	EQ(local(2026, 11, 1, 2, 0, 0), utc(2026, 11, 1, 7, 0, 0));
	zone("Australia/Lord_Howe");                                          /* a 30-minute DST */
	EQ(local(2026, 10, 4, 2, 15, 0), utc(2026, 10, 3, 15, 45, 0));       /* gap 2:00-2:30: rings at 2:45 */
	EQ(local(2026, 4, 5, 1, 45, 0), utc(2026, 4, 4, 15, 15, 0));         /* twice: the later */
	zone("Europe/Dublin");                                                /* tzdata's negative DST in winter */
	EQ(local(2026, 3, 29, 1, 30, 0), utc(2026, 3, 29, 1, 30, 0));        /* gap: 2:30 IST */
	EQ(local(2026, 10, 25, 1, 30, 0), utc(2026, 10, 25, 1, 30, 0));      /* twice: the later (GMT) */
	EQ(local(2026, 7, 1, 7, 0, 0), utc(2026, 7, 1, 6, 0, 0));
	zone("Asia/Kolkata");
	EQ(local(2026, 11, 18, 7, 0, 0), utc(2026, 11, 18, 1, 30, 0));
	struct alarm_when w = alarm_when_of(utc(2026, 11, 18, 1, 30, 59));
	CHECK(when_is(w, 2026, 11, 18, 7, 0));
}

static void next_occurrence(void)
{
	zone("America/New_York");
	struct alarm a = make(1, 7, 0, 0);
	CHECK(when_is(alarm_next(&a, local(2026, 11, 18, 6, 0, 0)), 2026, 11, 18, 7, 0));
	CHECK(when_is(alarm_next(&a, local(2026, 11, 18, 6, 59, 59)), 2026, 11, 18, 7, 0));
	CHECK(when_is(alarm_next(&a, local(2026, 11, 18, 7, 0, 0)), 2026, 11, 19, 7, 0));   /* not after now: tomorrow */
	CHECK(when_is(alarm_next(&a, local(2026, 11, 18, 23, 0, 0)), 2026, 11, 19, 7, 0));
	CHECK(when_is(alarm_next(&a, local(2026, 12, 31, 8, 0, 0)), 2027, 1, 1, 7, 0));
	CHECK(when_is(alarm_next(&a, local(2028, 2, 28, 8, 0, 0)), 2028, 2, 29, 7, 0));     /* leap day */
	a = make(2, 7, 0, MON | WED | FRI);                                                   /* 2026-11-15 is a Sunday */
	CHECK(when_is(alarm_next(&a, local(2026, 11, 15, 10, 0, 0)), 2026, 11, 16, 7, 0));
	CHECK(when_is(alarm_next(&a, local(2026, 11, 16, 7, 0, 30)), 2026, 11, 18, 7, 0));
	CHECK(when_is(alarm_next(&a, local(2026, 11, 20, 7, 30, 0)), 2026, 11, 23, 7, 0));
	a = make(3, 7, 0, SUN);
	CHECK(when_is(alarm_next(&a, local(2026, 11, 15, 6, 59, 0)), 2026, 11, 15, 7, 0));
	CHECK(when_is(alarm_next(&a, local(2026, 11, 15, 7, 0, 0)), 2026, 11, 22, 7, 0));   /* a week on */
	a = make(4, 7, 0, ALARM_ALL_DAYS);
	CHECK(when_is(alarm_next(&a, local(2026, 11, 21, 7, 1, 0)), 2026, 11, 22, 7, 0));
	a = make(5, 0, 0, SAT);
	CHECK(when_is(alarm_next(&a, local(2026, 11, 20, 23, 59, 59)), 2026, 11, 21, 0, 0));
	/* DST: the fields stay 2:30 / 7:00; only the instant moves */
	a = make(6, 2, 30, ALARM_ALL_DAYS);
	struct alarm_when w = alarm_next(&a, local(2026, 3, 7, 23, 0, 0));
	CHECK(when_is(w, 2026, 3, 8, 2, 30));
	EQ(alarm_resolve(&w), utc(2026, 3, 8, 7, 30, 0));
	CHECK(when_is(alarm_next(&a, utc(2026, 3, 8, 7, 30, 0)), 2026, 3, 9, 2, 30));        /* rang at 3:30: next day */
	EQ(alarm_resolve(&(struct alarm_when){2026, 3, 9, 2, 30}), utc(2026, 3, 9, 6, 30, 0));
	a = make(7, 7, 0, ALARM_ALL_DAYS);
	w = alarm_next(&a, local(2026, 10, 31, 8, 0, 0));
	CHECK(when_is(w, 2026, 11, 1, 7, 0));
	EQ(alarm_resolve(&w), utc(2026, 11, 1, 12, 0, 0));                                     /* 25-hour day */
	a = make(8, 1, 30, ALARM_ALL_DAYS);                                                    /* the repeated hour */
	w = alarm_next(&a, utc(2026, 11, 1, 5, 0, 0));                                         /* 1:00 EDT, first pass */
	CHECK(when_is(w, 2026, 11, 1, 1, 30));
	EQ(alarm_resolve(&w), utc(2026, 11, 1, 6, 30, 0));                                     /* rings once, at 1:30 EST */
	CHECK(when_is(alarm_next(&a, utc(2026, 11, 1, 6, 30, 0)), 2026, 11, 2, 1, 30));
}

static void enable_and_edit(void)
{
	zone("America/New_York");
	time_t now = local(2026, 11, 18, 8, 0, 0);
	struct alarm a = make(1, 7, 0, 0);
	alarm_enable(&a, true, now);
	CHECK(a.enabled && a.state == ALARM_SET && when_is(a.at, 2026, 11, 19, 7, 0));
	EQ(alarm_deadline(&a, 10), local(2026, 11, 19, 7, 0, 0));
	alarm_snooze(&a, now, 10);
	alarm_enable(&a, false, now);
	CHECK(!a.enabled && a.state == ALARM_IDLE && a.instant == 0);
	EQ(alarm_deadline(&a, 10), -1);
	alarm_enable(&a, true, now);
	a.hour = 9; alarm_changed(&a, now);
	CHECK(a.state == ALARM_SET && when_is(a.at, 2026, 11, 18, 9, 0));
	alarm_snooze(&a, now, 5);
	a.days = MON; alarm_changed(&a, now);                     /* editing a snoozed alarm starts it over */
	CHECK(a.state == ALARM_SET && when_is(a.at, 2026, 11, 23, 9, 0));
	struct alarm off = make(2, 9, 0, 0);
	alarm_changed(&off, now);
	CHECK(off.state == ALARM_IDLE && !off.enabled);
}

static void snooze_and_stop(void)
{
	zone("America/New_York");
	struct alarm a = make(1, 7, 0, 0);
	alarm_enable(&a, true, local(2026, 11, 18, 6, 0, 0));
	EQ(alarm_due(&a, local(2026, 11, 18, 7, 0, 0), 10), ALARM_FIRE);
	CHECK(a.state == ALARM_FIRING && a.instant == local(2026, 11, 18, 7, 0, 0));
	alarm_snooze(&a, local(2026, 11, 18, 7, 0, 40), 10);       /* the seconds are dropped, as stock */
	CHECK(a.state == ALARM_SNOOZED && a.instant == local(2026, 11, 18, 7, 10, 0) && when_is(a.at, 2026, 11, 18, 7, 10));
	EQ(alarm_deadline(&a, 10), local(2026, 11, 18, 7, 10, 0));
	EQ(alarm_due(&a, local(2026, 11, 18, 7, 9, 59), 10), ALARM_NONE);
	EQ(alarm_due(&a, local(2026, 11, 18, 7, 10, 0), 10), ALARM_FIRE);
	CHECK(a.state == ALARM_FIRING && a.instant == local(2026, 11, 18, 7, 10, 0));
	EQ(alarm_deadline(&a, 10), local(2026, 11, 18, 7, 20, 0));
	alarm_stop(&a, local(2026, 11, 18, 7, 11, 0));
	CHECK(!a.enabled && a.state == ALARM_IDLE);                /* a single alarm turns off */
	CHECK(!a.missed.year);

	a = make(2, 7, 0, ALARM_ALL_DAYS);
	alarm_enable(&a, true, local(2026, 11, 18, 6, 0, 0));
	EQ(alarm_due(&a, local(2026, 11, 18, 7, 0, 0), 10), ALARM_FIRE);
	alarm_stop(&a, local(2026, 11, 18, 7, 1, 0));
	CHECK(a.enabled && a.state == ALARM_SET && when_is(a.at, 2026, 11, 19, 7, 0));
	/* Dismiss ahead (stock "Upcoming alarm"): the same instance is never set again */
	CHECK(alarm_dismissable(&a, local(2026, 11, 19, 5, 0, 0)));
	CHECK(!alarm_dismissable(&a, local(2026, 11, 19, 4, 59, 59)));
	alarm_stop(&a, local(2026, 11, 19, 6, 0, 0));
	CHECK(a.state == ALARM_SET && when_is(a.at, 2026, 11, 20, 7, 0));
	alarm_snooze(&a, local(2026, 11, 20, 7, 0, 0), 5);
	CHECK(alarm_dismissable(&a, local(2026, 11, 20, 7, 1, 0)));
	alarm_stop(&a, local(2026, 11, 20, 7, 1, 0));
	CHECK(a.state == ALARM_SET && when_is(a.at, 2026, 11, 21, 7, 0));
	alarm_snooze(&a, local(2026, 11, 21, 7, 0, 0), 0);          /* never less than a minute */
	EQ(a.instant, local(2026, 11, 21, 7, 1, 0));
	struct alarm idle = make(3, 7, 0, 0);
	alarm_stop(&idle, local(2026, 11, 21, 7, 0, 0));
	CHECK(idle.state == ALARM_IDLE);
	/* a snooze is "N minutes from now": a zone change does not move it */
	alarm_snooze(&a, local(2026, 11, 21, 7, 0, 0), 10);
	time_t until = a.instant;
	zone("Europe/London");
	EQ(alarm_register(&a, until - 60, 10), ALARM_NONE);
	EQ(alarm_deadline(&a, 10), until);
}

static void auto_silence(void)
{
	zone("UTC");
	struct alarm a = make(1, 7, 0, 0);
	alarm_enable(&a, true, utc(2026, 11, 18, 6, 0, 0));
	EQ(alarm_due(&a, utc(2026, 11, 18, 7, 0, 0), 10), ALARM_FIRE);
	EQ(alarm_due(&a, utc(2026, 11, 18, 7, 9, 59), 10), ALARM_FIRE);
	EQ(alarm_due(&a, utc(2026, 11, 18, 7, 10, 0), 10), ALARM_MISS);
	CHECK(!a.enabled && a.state == ALARM_IDLE && when_is(a.missed, 2026, 11, 18, 7, 0));
	CHECK(alarm_missed_shown(&a, utc(2026, 11, 18, 19, 0, 0)));
	CHECK(!alarm_missed_shown(&a, utc(2026, 11, 18, 19, 0, 1)));      /* 12 hours */
	a = make(2, 7, 0, MON | TUE | WED | THU | FRI);
	alarm_enable(&a, true, utc(2026, 11, 20, 6, 0, 0));                /* Friday */
	EQ(alarm_due(&a, utc(2026, 11, 20, 7, 0, 0), 1), ALARM_FIRE);
	EQ(alarm_due(&a, utc(2026, 11, 20, 7, 1, 0), 1), ALARM_MISS);
	CHECK(a.enabled && a.state == ALARM_SET && when_is(a.at, 2026, 11, 23, 7, 0));
	CHECK(when_is(a.missed, 2026, 11, 20, 7, 0));
	/* late delivery past the silence window: never rang, so it is missed at once */
	a = make(3, 7, 0, 0);
	alarm_enable(&a, true, utc(2026, 11, 18, 6, 0, 0));
	EQ(alarm_due(&a, utc(2026, 11, 18, 7, 30, 0), 10), ALARM_MISS);
	EQ(alarm_due(&a, utc(2026, 11, 18, 7, 30, 0), 10), ALARM_NONE);
}

static void missed_while_off(void)
{
	zone("America/New_York");
	struct alarm a = make(1, 7, 0, 0);
	alarm_enable(&a, true, local(2026, 11, 18, 6, 0, 0));
	struct alarm b = a, c = a, d = a, e = a;
	EQ(alarm_register(&a, local(2026, 11, 18, 6, 59, 0), 10), ALARM_NONE);
	CHECK(a.state == ALARM_SET);
	EQ(alarm_register(&b, local(2026, 11, 18, 7, 0, 10), 10), ALARM_FIRE);       /* 10 s late: still rings */
	CHECK(b.state == ALARM_FIRING);
	EQ(alarm_register(&c, local(2026, 11, 18, 7, 0, 16), 10), ALARM_MISS);       /* 16 s: missed */
	CHECK(!c.enabled && when_is(c.missed, 2026, 11, 18, 7, 0));
	EQ(alarm_register(&d, local(2026, 11, 18, 18, 0, 0), 10), ALARM_MISS);
	EQ(alarm_register(&e, local(2026, 11, 18, 19, 0, 1), 10), ALARM_NONE);       /* over 12 h: dropped quietly */
	CHECK(!e.enabled && e.state == ALARM_IDLE && !e.missed.year);
	struct alarm r = make(2, 7, 0, ALARM_ALL_DAYS);
	alarm_enable(&r, true, local(2026, 11, 18, 6, 0, 0));
	EQ(alarm_register(&r, local(2026, 11, 18, 9, 0, 0), 10), ALARM_MISS);
	CHECK(r.state == ALARM_SET && when_is(r.at, 2026, 11, 19, 7, 0));
	struct alarm s = make(3, 7, 0, ALARM_ALL_DAYS);
	alarm_enable(&s, true, local(2026, 11, 18, 6, 0, 0));
	EQ(alarm_register(&s, local(2026, 11, 20, 12, 0, 0), 10), ALARM_NONE);       /* off two days: next one */
	CHECK(s.state == ALARM_SET && when_is(s.at, 2026, 11, 21, 7, 0) && !s.missed.year);
	/* restart while ringing: it rings on until its silence time, then it is missed */
	struct alarm f = make(4, 7, 0, 0);
	alarm_enable(&f, true, local(2026, 11, 18, 6, 0, 0));
	alarm_due(&f, local(2026, 11, 18, 7, 0, 0), 10);
	struct alarm g = f;
	EQ(alarm_register(&f, local(2026, 11, 18, 7, 5, 0), 10), ALARM_FIRE);
	EQ(alarm_register(&g, local(2026, 11, 18, 7, 10, 0), 10), ALARM_MISS);
	/* snoozed and the phone was off past it */
	struct alarm h = make(5, 7, 0, 0);
	alarm_enable(&h, true, local(2026, 11, 18, 6, 0, 0));
	alarm_snooze(&h, local(2026, 11, 18, 7, 0, 0), 10);
	EQ(alarm_register(&h, local(2026, 11, 18, 7, 15, 0), 10), ALARM_MISS);
	CHECK(when_is(h.missed, 2026, 11, 18, 7, 10));
}

static void clock_jumps(void)
{
	zone("America/New_York");
	struct alarm a = make(1, 7, 0, ALARM_ALL_DAYS);
	alarm_enable(&a, true, local(2026, 11, 17, 8, 0, 0));          /* set for the 18th */
	CHECK(when_is(a.at, 2026, 11, 18, 7, 0));
	/* clock set back two days: the 17th's alarm must not be skipped */
	EQ(alarm_register(&a, local(2026, 11, 16, 10, 0, 0), 10), ALARM_NONE);
	CHECK(when_is(a.at, 2026, 11, 17, 7, 0));
	/* back less than a repeat period: kept */
	EQ(alarm_register(&a, local(2026, 11, 16, 12, 0, 0), 10), ALARM_NONE);
	CHECK(when_is(a.at, 2026, 11, 17, 7, 0));
	/* forward an hour past it: missed (stock) */
	EQ(alarm_register(&a, local(2026, 11, 17, 8, 0, 0), 10), ALARM_MISS);
	CHECK(when_is(a.at, 2026, 11, 18, 7, 0));
	/* forward a year (an unset clock corrected by the network): replaced, nothing missed */
	struct alarm b = make(2, 7, 0, MON);
	alarm_enable(&b, true, utc(2010, 1, 1, 0, 0, 0));
	CHECK(when_is(b.at, 2010, 1, 4, 7, 0));
	EQ(alarm_register(&b, local(2026, 11, 18, 8, 0, 0), 10), ALARM_NONE);
	CHECK(when_is(b.at, 2026, 11, 23, 7, 0) && !b.missed.year);
	/* single alarm, clock back: it stays on its date */
	struct alarm c = make(3, 7, 0, 0);
	alarm_enable(&c, true, local(2026, 11, 18, 8, 0, 0));
	EQ(alarm_register(&c, local(2026, 11, 10, 8, 0, 0), 10), ALARM_NONE);
	CHECK(when_is(c.at, 2026, 11, 19, 7, 0));
	/* ringing and the clock goes back: keeps ringing */
	struct alarm d = make(4, 7, 0, 0);
	alarm_enable(&d, true, local(2026, 11, 18, 6, 0, 0));
	alarm_due(&d, local(2026, 11, 18, 7, 0, 0), 10);
	EQ(alarm_register(&d, local(2026, 11, 18, 6, 50, 0), 10), ALARM_FIRE);
	/* time-zone change: the wall time stays, the instant follows the new zone */
	struct alarm z = make(5, 7, 0, 0);
	alarm_enable(&z, true, local(2026, 11, 18, 6, 0, 0));
	EQ(alarm_deadline(&z, 10), utc(2026, 11, 18, 12, 0, 0));
	zone("Europe/London");
	EQ(alarm_register(&z, utc(2026, 11, 18, 6, 30, 0), 10), ALARM_NONE);
	EQ(alarm_deadline(&z, 10), utc(2026, 11, 18, 7, 0, 0));
	zone("Asia/Kolkata");                                           /* zone change past the wall time: missed */
	EQ(alarm_register(&z, utc(2026, 11, 18, 6, 30, 0), 10), ALARM_MISS);
}

static void two_at_once(void)
{
	zone("UTC");
	struct alarm_set set = {0};
	set.items[set.count++] = make(1, 7, 0, 0);
	set.items[set.count++] = make(2, 7, 0, 0);
	set.items[set.count++] = make(3, 7, 5, 0);
	for (unsigned i = 0; i < set.count; i++) alarm_enable(&set.items[i], true, utc(2026, 11, 18, 6, 0, 0));
	EQ(alarm_set_deadline(&set, 10), utc(2026, 11, 18, 7, 0, 0));
	struct alarm_update u = alarm_set_update(&set, utc(2026, 11, 18, 6, 59, 59), 10, false);
	CHECK(u.firing == -1 && u.missed == 0);
	u = alarm_set_update(&set, utc(2026, 11, 18, 7, 0, 0), 10, false);
	EQ(u.firing, 1); EQ(u.missed, 1);
	CHECK(set.items[0].state == ALARM_IDLE && set.items[0].missed.year && set.items[1].state == ALARM_FIRING);
	EQ(alarm_set_deadline(&set, 10), utc(2026, 11, 18, 7, 5, 0));
	u = alarm_set_update(&set, utc(2026, 11, 18, 7, 5, 0), 10, false);     /* a newer one takes over */
	EQ(u.firing, 2); EQ(u.missed, 1);
	CHECK(set.items[1].state == ALARM_IDLE && when_is(set.items[1].missed, 2026, 11, 18, 7, 0));
	u = alarm_set_update(&set, utc(2026, 11, 18, 7, 6, 0), 10, true);      /* restart: still the same one */
	EQ(u.firing, 2); EQ(u.missed, 0);
	u = alarm_set_update(&set, utc(2026, 11, 18, 7, 15, 0), 10, false);
	EQ(u.firing, -1); EQ(u.missed, 1);
	EQ(alarm_set_deadline(&set, 10), -1);
}

static void store(void)
{
	zone("America/New_York");
	struct alarm_set set = {0}, back;
	struct alarm a = make(1, 7, 0, MON | FRI);
	snprintf(a.label, sizeof a.label, "Wake\tup\nnow \xC3\xA9t\xC3\xA9");
	alarm_enable(&a, true, local(2026, 11, 18, 6, 0, 0));
	set.items[set.count++] = a;
	struct alarm b = make(7, 23, 59, 0); b.vibrate = false; b.sound[0] = 0;
	alarm_enable(&b, true, local(2026, 11, 18, 6, 0, 0));
	alarm_snooze(&b, local(2026, 11, 18, 6, 0, 0), 15);
	set.items[set.count++] = b;
	struct alarm c = make(9, 6, 30, 0);
	c.missed = (struct alarm_when){2026, 11, 17, 6, 30};
	set.items[set.count++] = c;
	struct alarm d = make(10, 5, 0, 0);
	alarm_enable(&d, true, local(2026, 11, 18, 4, 0, 0));
	alarm_due(&d, local(2026, 11, 18, 5, 0, 0), 10);
	set.items[set.count++] = d;
	char text[4096];
	size_t n = alarm_store_format(&set, text, sizeof text);
	CHECK(n < sizeof text && strlen(text) == n);
	EQ(alarm_store_parse(&back, text), 0);
	EQ(back.count, 4);
	STR(back.items[0].label, "Wake up now \xC3\xA9t\xC3\xA9");
	CHECK(back.items[0].days == (MON | FRI) && back.items[0].state == ALARM_SET && when_is(back.items[0].at, 2026, 11, 20, 7, 0));
	CHECK(back.items[1].id == 7 && !back.items[1].vibrate && !back.items[1].sound[0] && back.items[1].state == ALARM_SNOOZED);
	EQ(back.items[1].instant, local(2026, 11, 18, 6, 15, 0));
	CHECK(back.items[2].state == ALARM_IDLE && !back.items[2].enabled && when_is(back.items[2].missed, 2026, 11, 17, 6, 30));
	CHECK(back.items[3].state == ALARM_FIRING && back.items[3].instant == local(2026, 11, 18, 5, 0, 0));
	char again[4096];
	alarm_store_format(&back, again, sizeof again);
	STR(again, text);
	char small[16];
	CHECK(alarm_store_format(&set, small, sizeof small) == n);       /* too small: the size needed */
	EQ(alarm_store_parse(&back, "flip-alarms 2\n"), -1);
	EQ(alarm_store_parse(&back, ""), -1);
	EQ(alarm_store_parse(&back, "flip-alarms 1\n"), 0);
	EQ(back.count, 0);
	const char *bad[] = {
		"0\t7\t0\t0\t0\t1\t0\t-\t0\t-\t\t\n",                              /* id 0 */
		"1\t24\t0\t0\t0\t1\t0\t-\t0\t-\t\t\n",                             /* hour */
		"1\t7\t60\t0\t0\t1\t0\t-\t0\t-\t\t\n",                             /* minute */
		"1\t7\t0\t128\t0\t1\t0\t-\t0\t-\t\t\n",                            /* days */
		"1\t7\t0\t0\t1\t1\t0\t-\t0\t-\t\t\n",                              /* enabled without an instance */
		"1\t7\t0\t0\t0\t1\t1\t2026-11-18 07:00\t0\t-\t\t\n",               /* set while disabled */
		"1\t7\t0\t0\t1\t1\t1\t-\t0\t-\t\t\n",                              /* set without a time */
		"1\t7\t0\t0\t1\t1\t2\t-\t0\t-\t\t\n",                              /* snoozed without an instant */
		"1\t7\t0\t0\t1\t1\t1\t2026-02-30 07:00\t0\t-\t\t\n",               /* no such date */
		"1\t7\t0\t0\t0\t1\t0\t-\t0\t-\trelative.wav\t\n",                  /* sound not a path */
		"1\t7\t0\t0\t0\t1\t0\t-\t0\t-\t\tlabel\textra\n",                  /* 13 fields */
		"1\t7\t0\t0\t0\t1\t0\t-\t0\t-\t\n",                                /* 11 fields */
		"1\t07\t0\t0\t0\t1\t0\t-\t0\t-\t\t\n",                             /* not canonical */
		"1\t7\t0\t0\t0\t1\t4\t-\t0\t-\t\t\n",                              /* state */
	};
	for (unsigned i = 0; i < sizeof bad / sizeof bad[0]; i++) {
		char line[512];
		snprintf(line, sizeof line, "flip-alarms 1\n%s5\t6\t0\t0\t0\t1\t0\t-\t0\t-\t\tok\n", bad[i]);
		int skipped = alarm_store_parse(&back, line);
		if (skipped != 1 || back.count != 1 || back.items[0].id != 5) { failures++; fprintf(stderr, "bad line %u accepted\n", i); }
		checks++;
	}
	/* an interrupted last line (no newline) is not taken */
	EQ(alarm_store_parse(&back, "flip-alarms 1\n4\t6\t0\t0\t0\t1\t0\t-\t0\t-\t\ta\n5\t6\t0\t0\t0\t1\t0\t-\t0\t-\t\tb"), 1);
	CHECK(back.count == 1 && back.items[0].id == 4);
	EQ(alarm_store_parse(&back, "flip-alarms 1\n5\t6\t0\t0\t0\t1\t0\t-\t0\t-\t\ta\n5\t7\t0\t0\t0\t1\t0\t-\t0\t-\t\tb\n"), 1);
	STR(back.items[0].label, "a");                                   /* a duplicate id: the first stays */
	char many[ALARM_MAX * 64 + 128]; size_t used = (size_t)snprintf(many, sizeof many, "flip-alarms 1\n");
	for (unsigned i = 1; i <= ALARM_MAX + 2; i++) used += (size_t)snprintf(many + used, sizeof many - used, "%u\t6\t0\t0\t0\t1\t0\t-\t0\t-\t\t\n", i);
	EQ(alarm_store_parse(&back, many), 2);
	EQ(back.count, ALARM_MAX);
	EQ(alarm_new_id(&back), ALARM_MAX + 1);
	CHECK(alarm_remove(&back, 3) && back.count == ALARM_MAX - 1 && back.items[2].id == 4 && !alarm_find(&back, 3));
	CHECK(!alarm_remove(&back, 3));
	char clean[] = "a\tb\nc\x7f" "d";
	alarm_text_clean(clean);
	STR(clean, "a b c d");
}

static void words(void)
{
	char out[96];
	alarm_repeat_text(0, out, sizeof out); STR(out, "");
	alarm_repeat_text(ALARM_ALL_DAYS, out, sizeof out); STR(out, "Every day");
	alarm_repeat_text(MON | WED, out, sizeof out); STR(out, "Mon, Wed");
	alarm_repeat_text(SUN | SAT, out, sizeof out); STR(out, "Sun, Sat");
	alarm_repeat_text(MON | TUE | WED | THU | FRI, out, sizeof out); STR(out, "Mon, Tue, Wed, Thu, Fri");
	time_t now = 1000000;
	alarm_until_text(now + 30, now, out, sizeof out); STR(out, "Alarm set for less than 1 minute from now");
	alarm_until_text(now + 90, now, out, sizeof out); STR(out, "Alarm set for 1 minute from now");
	alarm_until_text(now + 2 * 3600, now, out, sizeof out); STR(out, "Alarm set for 2 hours from now");
	alarm_until_text(now + 8 * 3600 + 5 * 60 + 59, now, out, sizeof out); STR(out, "Alarm set for 8 hours and 5 minutes from now");
	alarm_until_text(now + 86400 + 5 * 60, now, out, sizeof out); STR(out, "Alarm set for 1 day and 5 minutes from now");
	alarm_until_text(now + 2 * 86400 + 3600, now, out, sizeof out); STR(out, "Alarm set for 2 days and 1 hour from now");
	alarm_until_text(now + 86400 + 2 * 3600 + 5 * 60, now, out, sizeof out); STR(out, "Alarm set for 1 day, 2 hours, and 5 minutes from now");
	alarm_until_text(now + 6 * 86400 + 23 * 3600 + 59 * 60 + 59, now, out, sizeof out); STR(out, "Alarm set for 6 days, 23 hours, and 59 minutes from now");
	alarm_until_text(now - 5, now, out, sizeof out); STR(out, "Alarm set for less than 1 minute from now");
}

int main(void)
{
	resolve(); next_occurrence(); enable_and_edit(); snooze_and_stop(); auto_silence(); missed_while_off();
	clock_jumps(); two_at_once(); store(); words();
	printf("%d checks, %d failures\n", checks, failures);
	return failures ? 1 : 0;
}

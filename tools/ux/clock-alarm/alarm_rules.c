/* Alarm clock rules (alarm_rules.h). Stock references are FPDeskClock smali classes and their .line numbers
 * (README "Stock evidence"). */
#define _GNU_SOURCE
#include "alarm_rules.h"
#include <limits.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static bool when_valid(const struct alarm_when *w)
{
	return w->year >= 1970 && w->year <= 9999 && w->month >= 1 && w->month <= 12 && w->day >= 1 && w->day <= 31 &&
	       w->hour >= 0 && w->hour <= 23 && w->minute >= 0 && w->minute <= 59;
}

static bool same_fields(const struct tm *t, const struct alarm_when *w)
{
	return t->tm_year + 1900 == w->year && t->tm_mon + 1 == w->month && t->tm_mday == w->day &&
	       t->tm_hour == w->hour && t->tm_min == w->minute;
}

time_t alarm_resolve(const struct alarm_when *w)
{
	if (!when_valid(w)) return -1;
	struct tm u = {.tm_year = w->year - 1900, .tm_mon = w->month - 1, .tm_mday = w->day, .tm_hour = w->hour, .tm_min = w->minute};
	time_t wall = timegm(&u);                    /* the wall time read as if it were UTC */
	if (wall == (time_t)-1 || u.tm_mday != w->day) return -1;     /* 31 April and the like */
	/* The offsets in force a day either side cover any one transition near this time. Every offset that maps
	 * back to these fields is a real instant; the later one wins (stock: the zone's standard offset, which is
	 * the smaller one). None maps back: the time falls in a gap, and the standard offset moves it on by it. */
	time_t valid = -1, any = -1;
	for (int side = -1; side <= 1; side++) {
		time_t probe = wall + side * 86400;
		struct tm local;
		if (!localtime_r(&probe, &local)) continue;
		time_t candidate = wall - local.tm_gmtoff;
		if (candidate > any) any = candidate;
		struct tm back;
		if (localtime_r(&candidate, &back) && same_fields(&back, w) && candidate > valid) valid = candidate;
	}
	return valid != -1 ? valid : any;
}

struct alarm_when alarm_when_of(time_t instant)
{
	struct tm t;
	if (!localtime_r(&instant, &t)) return (struct alarm_when){0};
	return (struct alarm_when){t.tm_year + 1900, t.tm_mon + 1, t.tm_mday, t.tm_hour, t.tm_min};
}

/* Calendar arithmetic on the date alone (noon UTC), so DST never shifts a day. */
static struct alarm_when add_days(struct alarm_when w, int days)
{
	struct tm t = {.tm_year = w.year - 1900, .tm_mon = w.month - 1, .tm_mday = w.day + days, .tm_hour = 12};
	time_t noon = timegm(&t);
	gmtime_r(&noon, &t);
	w.year = t.tm_year + 1900; w.month = t.tm_mon + 1; w.day = t.tm_mday;
	return w;
}

static int weekday(const struct alarm_when *w)
{
	struct tm t = {.tm_year = w->year - 1900, .tm_mon = w->month - 1, .tm_mday = w->day, .tm_hour = 12};
	time_t noon = timegm(&t);
	gmtime_r(&noon, &t);
	return t.tm_wday;
}

static bool repeats(const struct alarm *a) { return (a->days & ALARM_ALL_DAYS) != 0; }

struct alarm_when alarm_next(const struct alarm *a, time_t now)
{
	struct alarm_when w = alarm_when_of(now);
	w.hour = a->hour; w.minute = a->minute;
	if (alarm_resolve(&w) <= now) w = add_days(w, 1);                /* Alarm.getNextAlarmTime */
	for (int i = 0; i < 7 && repeats(a) && !(a->days & 1u << weekday(&w)); i++) w = add_days(w, 1);
	return w;
}

/* Alarm.getPreviousAlarmTime: the repeat day before this instance's date, at the alarm's time; none if single. */
static bool prior(const struct alarm *a, struct alarm_when at, struct alarm_when *out)
{
	if (!repeats(a)) return false;
	at.hour = a->hour; at.minute = a->minute;
	for (int i = 1; i <= 7; i++) {
		at = add_days(at, -1);
		if (a->days & 1u << weekday(&at)) { *out = at; return true; }
	}
	return false;
}

/* When this alarm's instance rings (SET, SNOOZED) or began ringing (FIRING). */
static time_t instance_time(const struct alarm *a)
{
	return a->state == ALARM_SET ? alarm_resolve(&a->at) : a->state == ALARM_IDLE ? -1 : a->instant;
}

/* AlarmStateManager.updateParentAlarm: after an instance ends, a single alarm turns off and a repeating one gets
 * its next instance; one that ended after ringing (or was dismissed ahead) never gets the same instance again. */
static void parent_update(struct alarm *a, time_t now, time_t ended, bool rang)
{
	if (!repeats(a)) { a->enabled = false; a->state = ALARM_IDLE; return; }
	struct alarm_when next = alarm_next(a, now);
	if (rang && ended >= 0 && alarm_resolve(&next) <= ended) next = alarm_next(a, ended);
	a->state = ALARM_SET; a->at = next; a->instant = 0;
}

static void set_state(struct alarm *a, enum alarm_state state, time_t instant)
{
	a->state = state; a->instant = instant; a->at = alarm_when_of(instant);
}

static void miss(struct alarm *a, time_t now)
{
	time_t rang = instance_time(a);
	a->missed = alarm_when_of(rang);
	parent_update(a, now, rang, true);
}

void alarm_enable(struct alarm *a, bool on, time_t now)
{
	a->enabled = on;
	if (on) { a->state = ALARM_SET; a->at = alarm_next(a, now); a->instant = 0; }
	else { a->state = ALARM_IDLE; a->instant = 0; }
}

void alarm_changed(struct alarm *a, time_t now) { alarm_enable(a, a->enabled, now); }

void alarm_snooze(struct alarm *a, time_t now, int minutes)
{
	if (minutes < 1) minutes = 1;
	time_t until = now + (time_t)minutes * 60;
	set_state(a, ALARM_SNOOZED, until - until % 60);      /* AlarmStateManager.setSnoozeState .line 498-500 */
}

void alarm_stop(struct alarm *a, time_t now)
{
	if (a->state == ALARM_IDLE) return;
	parent_update(a, now, instance_time(a), true);
}

enum alarm_event alarm_register(struct alarm *a, time_t now, int silence)
{
	if (a->state == ALARM_IDLE) return ALARM_NONE;
	time_t at = instance_time(a);
	if (at < 0) { parent_update(a, now, -1, false); return ALARM_NONE; }
	struct alarm_when before;
	/* fixAlarmInstances: a clock change so large the instance makes no sense: a new one from now. */
	struct alarm_when date = a->state == ALARM_SET ? a->at : alarm_when_of(at);
	if ((prior(a, date, &before) && now < alarm_resolve(&before)) || now > at + ALARM_MISSED_TTL) {
		parent_update(a, now, at, false);
		return ALARM_NONE;
	}
	if (a->state == ALARM_FIRING && now < at + (time_t)silence * 60) return ALARM_FIRE;   /* registerInstance .line 692-694 */
	if (now > at) {
		if (now < at + ALARM_FIRE_BUFFER) { set_state(a, ALARM_FIRING, at); return ALARM_FIRE; }
		miss(a, now);
		return ALARM_MISS;
	}
	if (a->state == ALARM_FIRING) {            /* the clock went back past a ringing alarm's timeout start */
		return ALARM_FIRE;
	}
	return ALARM_NONE;
}

enum alarm_event alarm_due(struct alarm *a, time_t now, int silence)
{
	if (a->state == ALARM_IDLE) return ALARM_NONE;
	time_t at = instance_time(a);
	if (at < 0) { parent_update(a, now, -1, false); return ALARM_NONE; }
	if (now < at) return a->state == ALARM_FIRING ? ALARM_FIRE : ALARM_NONE;
	if (now >= at + (time_t)silence * 60) { miss(a, now); return ALARM_MISS; }    /* auto-silence: setMissedState */
	if (a->state != ALARM_FIRING) set_state(a, ALARM_FIRING, at);
	return ALARM_FIRE;
}

struct alarm_update alarm_set_update(struct alarm_set *set, time_t now, int silence, bool register_all)
{
	struct alarm_update result = {-1, 0};
	int previous = -1, started = -1;
	for (unsigned i = 0; i < set->count; i++) if (set->items[i].state == ALARM_FIRING) previous = (int)i;
	for (unsigned i = 0; i < set->count; i++) {
		struct alarm *a = &set->items[i];
		enum alarm_event event = register_all ? alarm_register(a, now, silence) : alarm_due(a, now, silence);
		if (event == ALARM_MISS) result.missed++;
		if (event == ALARM_FIRE && (int)i != previous) {
			if (started >= 0) { miss(&set->items[started], now); result.missed++; }
			started = (int)i;
		}
	}
	if (started >= 0 && previous >= 0 && set->items[previous].state == ALARM_FIRING) {
		miss(&set->items[previous], now); result.missed++;
	}
	if (started >= 0) result.firing = started;
	else if (previous >= 0 && set->items[previous].state == ALARM_FIRING) result.firing = previous;
	return result;
}

time_t alarm_deadline(const struct alarm *a, int silence)
{
	time_t at = instance_time(a);
	if (at < 0) return -1;
	return a->state == ALARM_FIRING ? at + (time_t)silence * 60 : at;
}

time_t alarm_set_deadline(const struct alarm_set *set, int silence)
{
	time_t first = -1;
	for (unsigned i = 0; i < set->count; i++) {
		time_t t = alarm_deadline(&set->items[i], silence);
		if (t >= 0 && (first < 0 || t < first)) first = t;
	}
	return first;
}

bool alarm_dismissable(const struct alarm *a, time_t now)
{
	if (a->state == ALARM_SNOOZED) return true;
	time_t at = a->state == ALARM_SET ? alarm_resolve(&a->at) : -1;
	return at > now && at - now <= ALARM_UPCOMING;
}

bool alarm_missed_shown(const struct alarm *a, time_t now)
{
	time_t at = a->missed.year ? alarm_resolve(&a->missed) : -1;
	return at >= 0 && now <= at + ALARM_MISSED_TTL;
}

/* ------------------------------------------------------------------------------------------------ store */
void alarm_text_clean(char *text)
{
	for (unsigned char *p = (unsigned char *)text; *p; p++) if (*p < 0x20 || *p == 0x7f) *p = ' ';
}

static bool field_int(const char *text, long low, long high, long *out)
{
	if (!*text) return false;
	char *end; long value = strtol(text, &end, 10);
	if (*end || value < low || value > high || (text[0] == '0' && text[1]) || text[0] == '+' || text[0] == ' ') return false;
	*out = value; return true;
}

static bool field_when(const char *text, struct alarm_when *w)
{
	if (!strcmp(text, "-")) { *w = (struct alarm_when){0}; return true; }
	int used = 0;
	if (sscanf(text, "%4d-%2d-%2d %2d:%2d%n", &w->year, &w->month, &w->day, &w->hour, &w->minute, &used) != 5 ||
	    used != (int)strlen(text) || strlen(text) != 16) return false;
	return alarm_resolve(w) != -1;
}

static bool parse_line(char *line, struct alarm *a)
{
	char *field[12]; unsigned n = 0;
	for (char *p = line; n < 12; n++) {
		field[n] = p;
		char *tab = strchr(p, '\t');
		if (!tab) { n++; break; }
		*tab = 0; p = tab + 1;
		if (n == 11) return false;             /* a tab inside the last field: not ours */
	}
	if (n != 12) return false;
	long v[8];
	if (!field_int(field[0], 1, INT_MAX, &v[0]) || !field_int(field[1], 0, 23, &v[1]) || !field_int(field[2], 0, 59, &v[2]) ||
	    !field_int(field[3], 0, ALARM_ALL_DAYS, &v[3]) || !field_int(field[4], 0, 1, &v[4]) || !field_int(field[5], 0, 1, &v[5]) ||
	    !field_int(field[6], ALARM_IDLE, ALARM_FIRING, &v[6]) || !field_int(field[8], 0, LONG_MAX, &v[7])) return false;
	*a = (struct alarm){.id = (unsigned)v[0], .hour = (int)v[1], .minute = (int)v[2], .days = (unsigned)v[3],
		.enabled = v[4], .vibrate = v[5], .state = (enum alarm_state)v[6], .instant = (time_t)v[7]};
	if (!field_when(field[7], &a->at) || !field_when(field[9], &a->missed)) return false;
	if (a->enabled != (a->state != ALARM_IDLE)) return false;
	if (a->state == ALARM_SET && !a->at.year) return false;
	if ((a->state == ALARM_SNOOZED || a->state == ALARM_FIRING) ? a->instant <= 0 : a->instant != 0) return false;
	if (strlen(field[10]) >= sizeof a->sound || strlen(field[11]) >= sizeof a->label) return false;
	if (field[10][0] && field[10][0] != '/') return false;
	for (const unsigned char *p = (const unsigned char *)field[10]; *p; p++) if (*p < 0x20 || *p == 0x7f) return false;
	for (const unsigned char *p = (const unsigned char *)field[11]; *p; p++) if (*p < 0x20 || *p == 0x7f) return false;
	strcpy(a->sound, field[10]); strcpy(a->label, field[11]);
	if (a->state == ALARM_SNOOZED || a->state == ALARM_FIRING) a->at = alarm_when_of(a->instant);
	return true;
}

int alarm_store_parse(struct alarm_set *set, const char *text)
{
	set->count = 0;
	const char *header = "flip-alarms 1\n";
	if (strncmp(text, header, strlen(header))) return -1;
	int skipped = 0;
	for (const char *p = text + strlen(header); *p;) {
		const char *end = strchr(p, '\n');
		size_t length = end ? (size_t)(end - p) : strlen(p);
		char line[512]; struct alarm a;
		bool ok = end && length < sizeof line;                  /* an unterminated last line is not complete */
		if (ok) { memcpy(line, p, length); line[length] = 0; ok = parse_line(line, &a); }
		if (ok && (alarm_find(set, a.id) || set->count >= ALARM_MAX)) ok = false;
		if (ok) set->items[set->count++] = a; else skipped++;
		p += length + (end ? 1 : 0);
	}
	return skipped;
}

static size_t append(char *out, size_t size, size_t used, const char *format, ...)
{
	va_list list; va_start(list, format);
	int n = vsnprintf(used < size ? out + used : NULL, used < size ? size - used : 0, format, list);
	va_end(list);
	return used + (n > 0 ? (size_t)n : 0);
}

static void when_text(const struct alarm_when *w, char *out, size_t size)
{
	if (!w->year) snprintf(out, size, "-");
	else snprintf(out, size, "%04d-%02d-%02d %02d:%02d", w->year, w->month, w->day, w->hour, w->minute);
}

size_t alarm_store_format(const struct alarm_set *set, char *out, size_t size)
{
	size_t used = append(out, size, 0, "flip-alarms 1\n");
	for (unsigned i = 0; i < set->count; i++) {
		const struct alarm *a = &set->items[i];
		char at[24], missed[24], label[ALARM_LABEL_MAX], sound[ALARM_SOUND_MAX];
		struct alarm_when shown = a->state == ALARM_SET ? a->at : (struct alarm_when){0};
		when_text(&shown, at, sizeof at); when_text(&a->missed, missed, sizeof missed);
		snprintf(label, sizeof label, "%s", a->label); alarm_text_clean(label);
		snprintf(sound, sizeof sound, "%s", a->sound); alarm_text_clean(sound);
		long instant = a->state == ALARM_SNOOZED || a->state == ALARM_FIRING ? (long)a->instant : 0;
		used = append(out, size, used, "%u\t%d\t%d\t%u\t%d\t%d\t%d\t%s\t%ld\t%s\t%s\t%s\n", a->id, a->hour, a->minute,
			      a->days & ALARM_ALL_DAYS, a->enabled, a->vibrate, (int)a->state, at, instant, missed, sound, label);
	}
	return used;
}

unsigned alarm_new_id(const struct alarm_set *set)
{
	unsigned id = 0;
	for (unsigned i = 0; i < set->count; i++) if (set->items[i].id > id) id = set->items[i].id;
	return id < INT_MAX ? id + 1 : 0;
}

struct alarm *alarm_find(struct alarm_set *set, unsigned id)
{
	for (unsigned i = 0; i < set->count; i++) if (set->items[i].id == id) return &set->items[i];
	return NULL;
}

bool alarm_remove(struct alarm_set *set, unsigned id)
{
	struct alarm *a = alarm_find(set, id);
	if (!a) return false;
	unsigned index = (unsigned)(a - set->items);
	memmove(a, a + 1, (set->count - index - 1) * sizeof *a);
	set->count--;
	return true;
}

/* ------------------------------------------------------------------------------------------------ words */
void alarm_repeat_text(unsigned days, char *out, size_t size)
{
	static const char *const names[7] = {"Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"};
	if (!size) return;
	out[0] = 0;
	if ((days & ALARM_ALL_DAYS) == ALARM_ALL_DAYS) { snprintf(out, size, "Every day"); return; }
	size_t used = 0;
	for (int d = 0; d < 7; d++)
		if (days & 1u << d) used = append(out, size, used, "%s%s", used ? ", " : "", names[d]);
}

static void quantity(char *out, size_t size, long n, const char *unit)
{
	snprintf(out, size, "%ld %s%s", n, unit, n == 1 ? "" : "s");
}

void alarm_until_text(time_t when, time_t now, char *out, size_t size)
{
	long delta = when > now ? (long)(when - now) : 0;
	long hours = delta / 3600, minutes = delta / 60 % 60, days = hours / 24;
	hours %= 24;
	char part[3][24]; unsigned n = 0;
	if (days > 0) quantity(part[n++], sizeof part[0], days, "day");
	if (hours > 0) quantity(part[n++], sizeof part[0], hours, "hour");
	if (minutes > 0) quantity(part[n++], sizeof part[0], minutes, "minute");
	/* the alarm_set array: one part, "a and b", "a, b, and c"; nothing: less than a minute */
	if (!n) snprintf(out, size, "Alarm set for less than 1 minute from now");
	else if (n == 1) snprintf(out, size, "Alarm set for %s from now", part[0]);
	else if (n == 2) snprintf(out, size, "Alarm set for %s and %s from now", part[0], part[1]);
	else snprintf(out, size, "Alarm set for %s, %s, and %s from now", part[0], part[1], part[2]);
}

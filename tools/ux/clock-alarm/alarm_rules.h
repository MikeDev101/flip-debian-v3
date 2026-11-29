/* Alarm clock rules: the alarms, their store and their state machine, without LVGL or I/O (host-tested).
 *
 * Modelled on the stock clock (FPDeskClock, AOSP DeskClock with TCL changes; README "Stock evidence"):
 * an alarm is a template (time, repeat days, label, sound, vibrate) with at most one live instance kept as
 * LOCAL wall-clock fields (stock alarm_instances: year, month, day, hour, minutes), so a time-zone change keeps
 * "7:00" at 7:00 and the instant is always derived from the fields in the current zone. All times are seconds;
 * `now` is the wall clock (time()). Nothing here reads the clock, the zone file or the disk.
 */
#ifndef FLIP_ALARM_RULES_H
#define FLIP_ALARM_RULES_H
#include <stdbool.h>
#include <stddef.h>
#include <time.h>

#define ALARM_MAX 32
#define ALARM_LABEL_MAX 96            /* bytes, NUL included: 20 characters of up to 4 bytes */
#define ALARM_SOUND_MAX 128
#define ALARM_FIRE_BUFFER 15          /* s: a re-registered alarm this late still rings (AlarmStateManager .line 733-737) */
#define ALARM_MISSED_TTL (12 * 3600)  /* s: an instance older than this is dropped (AlarmInstance.getMissedTimeToLive) */
#define ALARM_UPCOMING (2 * 3600)     /* s: may be dismissed this far ahead (AlarmInstance.getLowNotificationTime) */
#define ALARM_ALL_DAYS 0x7fu

enum alarm_state { ALARM_IDLE, ALARM_SET, ALARM_SNOOZED, ALARM_FIRING };
enum alarm_event { ALARM_NONE, ALARM_FIRE, ALARM_MISS };

struct alarm_when { int year, month, day, hour, minute; };     /* local wall time, month 1..12; year 0 = none */

struct alarm {
	unsigned id;                      /* > 0, unique in its set */
	int hour, minute;                 /* 0..23, 0..59 */
	unsigned days;                    /* repeat days: bit n = tm_wday n (0 Sunday); 0 = once */
	bool enabled, vibrate;
	char label[ALARM_LABEL_MAX];      /* "" = the default label */
	char sound[ALARM_SOUND_MAX];      /* WAV path, "" = silent */
	enum alarm_state state;
	struct alarm_when at;             /* SET: when it rings (authoritative); SNOOZED, FIRING: shown, from `instant` */
	time_t instant;                   /* SNOOZED: when it rings again; FIRING: when it began; else 0. A snooze is
	                                     "N minutes from now", so it is kept as an instant, not as wall fields. */
	struct alarm_when missed;         /* the last instance that rang out unanswered (year 0: none) */
};

struct alarm_set { unsigned count; struct alarm items[ALARM_MAX]; };

/* The result of updating a set: the alarm ringing now (index, -1 none) and how many became missed. */
struct alarm_update { int firing; unsigned missed; };

/* Local wall time -> instant, as java.util.Calendar does for stock (the zone's standard offset decides): a time
 * that occurs twice (DST ends) is the later one; a time that does not exist (DST starts) moves on by the gap.
 * -1 if the fields are not a date. */
time_t alarm_resolve(const struct alarm_when *when);
struct alarm_when alarm_when_of(time_t instant);

/* The next time the alarm rings after `now` (Alarm.getNextAlarmTime): today at hour:minute, or a day later if
 * that is not after now, then on to the next repeat day. */
struct alarm_when alarm_next(const struct alarm *alarm, time_t now);

/* Template changes (Alarm list / editor). enable: on -> the next occurrence is set; off -> no instance. */
void alarm_enable(struct alarm *alarm, bool on, time_t now);
void alarm_changed(struct alarm *alarm, time_t now);          /* time or days edited: a new instance from now */

/* Ringing actions. snooze: rings again at now + minutes, cut to the minute (stock keeps no seconds). stop: Stop
 * on the ringing page, Dismiss of a snoozed or upcoming alarm: a repeating alarm moves to its next day, a single
 * alarm turns off. */
void alarm_snooze(struct alarm *alarm, time_t now, int minutes);
void alarm_stop(struct alarm *alarm, time_t now);

/* Startup, wall-clock set or time-zone change (AlarmStateManager.fixAlarmInstances + registerInstance). */
enum alarm_event alarm_register(struct alarm *alarm, time_t now, int silence_minutes);
/* The alarm's deadline was reached (the state change stock's AlarmManager delivers). */
enum alarm_event alarm_due(struct alarm *alarm, time_t now, int silence_minutes);
/* Both of the above for a whole set: at most one alarm rings; one that starts ringing turns the one already
 * ringing into a missed alarm (AlarmService.startAlarm). register_all: alarm_register, else alarm_due. */
struct alarm_update alarm_set_update(struct alarm_set *set, time_t now, int silence_minutes, bool register_all);

/* The next instant anything in the set needs attention, -1 none. */
time_t alarm_deadline(const struct alarm *alarm, int silence_minutes);
time_t alarm_set_deadline(const struct alarm_set *set, int silence_minutes);

bool alarm_dismissable(const struct alarm *alarm, time_t now);   /* snoozed, or set to ring within 2 hours */
bool alarm_missed_shown(const struct alarm *alarm, time_t now);  /* a missed alarm younger than 12 hours */

/* Store: "flip-alarms 1" then one line per alarm. parse: -1 not a store (nothing taken), else the number of lines
 * skipped as invalid. format: bytes needed (NUL excluded); the text is complete only if that is < size. */
int alarm_store_parse(struct alarm_set *set, const char *text);
size_t alarm_store_format(const struct alarm_set *set, char *out, size_t size);
unsigned alarm_new_id(const struct alarm_set *set);
struct alarm *alarm_find(struct alarm_set *set, unsigned id);
bool alarm_remove(struct alarm_set *set, unsigned id);
void alarm_text_clean(char *text);                              /* tabs, newlines and controls -> spaces */

/* Words the screens use. repeat: "Every day", "Mon, Wed" (Sunday first), "" once. until: stock toast "Alarm set
 * for 1 day, 2 hours, and 5 minutes from now" (AlarmUtils.formatToast, alarm_set array; times truncated). */
void alarm_repeat_text(unsigned days, char *out, size_t size);
void alarm_until_text(time_t when, time_t now, char *out, size_t size);
#endif

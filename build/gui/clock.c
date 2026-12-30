/* Clock: alarms, the timer and the stopwatch (stock's tabs; Left and Right move between them). The alarm list, the
 * editor and its pickers, the ringing page on both displays (an alarm's, or the timer's "Time's up"), the "Missed
 * alarm" row of Notifications, and the wake-up timers that ring an alarm or the timer from suspend. The timer's and
 * the stopwatch's states are tools/ux/clock-timer/timer_rules.c (host-tested). When an alarm rings, snoozes, is
 * missed or survives a clock or time-zone change is decided by tools/ux/clock-alarm/alarm_rules.c (host-tested);
 * this file is the glue. Stock: FPDeskClock.
 *
 * Wake-up: one timerfd on CLOCK_REALTIME_ALARM, armed at the next deadline (TFD_TIMER_ABSTIME | CANCEL_ON_SET, so
 * a wall-clock set is reported too), watched through an epoll set with EPOLLWAKEUP so the kernel keeps the phone
 * awake from the RTC wake until the event is handled. Nothing runs between deadlines.
 * Switched off: the same deadline, POWER_ON_LEAD_S earlier, is the RTC's power-on alarm (this kernel's
 * CLOCK_POWER_OFF_ALARM timerfd, as stock's AlarmManager sets it): from charging mode the kernel restarts the phone at
 * that time and the bootloader starts the normal system ("bootreason=rtc", seen on the phone), whose clock then
 * rings the alarm on time. Cleared when no alarm is set. */
#define _GNU_SOURCE
#include "flipui.h"
#include "alarm_rules.h"
#include "timer_rules.h"
#include <dirent.h>
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/timerfd.h>
#include <unistd.h>

#define STORE_MAX (ALARM_MAX * 400 + 32)
#define STOCK_ALARMS "/opt/android/media/alarms"       /* stock alarm sounds, if the build extracted them */
static struct alarm_set alarms;
static bool unavailable;            /* the store exists but cannot be read: said on the list, never overwritten */
static int timer_fd = -1;
static bool timer_watched;
static int no_wake;                 /* errno of CLOCK_REALTIME_ALARM, if the plain wall clock is used instead */          /* false: the 1 s tick checks the deadlines instead (said once at start) */
static long long test_offset;       /* fake framebuffer only: FLIPUI_ALARM_CLOCK moves the alarms' clock */
static unsigned ringing;            /* the alarm whose page, sound and vibration are up; 0 none */
static bool silenced;               /* Silence or a volume key (stock SILENT_ALARM): no sound or vibration */
static page_t *ring_page, *list_page;
static lv_obj_t *ring_time, *ring_ampm, *ring_label;
static lv_timer_t *buzz, *sound_retry;
static int sound_job, sound_tries;
static int call_state = -1;         /* apps.c: -1 no call, 4 or 5 ringing in, otherwise dialling, up or held */
static bool in_call(void) { return call_state >= 0; }
static bool call_incoming(void) { return call_state == 4 || call_state == 5; }

static void arm(void);
static void list_refresh(void);
static void ring_start(unsigned id);
static void ring_end(void);
#define TIMER_RING UINT_MAX                 /* `ringing`: the timer's "Time's up", not an alarm */
static struct timer timer;
static void timer_stopped(void);
static const char *timer_sound(void);
static bool timer_vibrate(void);
static void countdown_later(void *unused);
static void alarm_tab(void);

static time_t now(void) { return time(NULL) + (time_t)test_offset; }
static int choice(const char *name, const int *allowed, unsigned count, int fallback)
{
	int value = settings_read_int(name, fallback);
	for (unsigned i = 0; i < count; i++) if (allowed[i] == value) return value;
	return fallback;
}
static const int SNOOZES[] = {5, 10, 15, 20}, SILENCES[] = {1, 5, 10, 15, 20, 25}, KEYS[] = {0, 1, 2};
static int snooze_minutes(void) { return choice("alarm_snooze", SNOOZES, 4, 10); }     /* stock settings_snooze */
static int silence_minutes(void) { return choice("alarm_silence", SILENCES, 6, 10); }  /* stock auto_silence */
static int volume_keys(void) { return choice("alarm_volume_keys", KEYS, 3, 0); }       /* 0 Silence 1 Snooze 2 Stop */

static void time_text(int hour, int minute, char *out, size_t size, bool meridiem)
{
	struct tm tm = {.tm_hour = hour, .tm_min = minute};
	shell_format_time(out, (unsigned)size, &tm, meridiem);
}
static const char *label_of(const struct alarm *a) { return a->label[0] ? a->label : "Alarm"; }

/* ------------------------------------------------------------------------------------------------ store */
/* A store of the settings directory, whole: false when absent or unreadable (*BROKEN: unreadable, or too long). */
static bool store_read(const char *name, char *text, size_t size, bool *broken)
{
	char path[512];
	*broken = true;
	if (!settings_path(name, path, sizeof path)) return false;
	FILE *f = fopen(path, "r");
	if (!f) { *broken = errno != ENOENT; return false; }
	size_t n = fread(text, 1, size - 1, f);
	*broken = ferror(f) || fgetc(f) != EOF;
	fclose(f);
	text[n] = 0;
	return !*broken;
}
static void load(void)
{
	static char text[STORE_MAX];
	bool broken;
	if (!store_read("alarms", text, sizeof text, &broken)) {
		if (broken) { unavailable = true; fprintf(stderr, "flip-ui: alarms unreadable\n"); }
		return;
	}
	int skipped = alarm_store_parse(&alarms, text);
	if (skipped < 0) { alarms.count = 0; unavailable = true; fprintf(stderr, "flip-ui: alarms unreadable\n"); }
	else if (skipped) fprintf(stderr, "flip-ui: %d alarm line(s) skipped\n", skipped);
}
static bool save(void)
{
	static char text[STORE_MAX];
	if (unavailable) return false;
	if (alarm_store_format(&alarms, text, sizeof text) >= sizeof text) return false;
	return settings_write_text("alarms", text);
}
/* A change the person makes is kept only if it was saved; otherwise everything is as before (durable-settings). */
static bool commit(const struct alarm_set *before)
{
	if (save()) return true;
	alarms = *before;
	return false;
}

/* ------------------------------------------------------------------------------------------------ timer */
static void update(bool register_all)
{
	static char before[STORE_MAX], after[STORE_MAX];
	alarm_store_format(&alarms, before, sizeof before);
	struct alarm_update result = alarm_set_update(&alarms, now(), silence_minutes(), register_all);
	alarm_store_format(&alarms, after, sizeof after);
	if (strcmp(before, after)) save();
	unsigned firing = result.firing >= 0 ? alarms.items[result.firing].id : 0;
	/* an alarm takes over from the timer's ring (the timer rings again after it); no alarm leaves the timer ringing */
	if (firing ? firing != ringing : ringing && ringing != TIMER_RING) {
		if (ringing) ring_end();
		if (firing) ring_start(firing);
	}
	if (result.missed) apps_notifications_changed();
	if (strcmp(before, after)) list_refresh();          /* nothing changed: the list stays as it is (no refocus) */
	arm();
}
static void clock_was_set(void *unused) { (void)unused; update(true); }
#ifndef CLOCK_POWER_OFF_ALARM
#define CLOCK_POWER_OFF_ALARM 12        /* this kernel's include/uapi/linux/time.h (MediaTek) */
#endif
#define POWER_ON_LEAD_S 120             /* the system up from the restart (about 30 s) with room to spare */
/* The RTC's power-on alarm at DEADLINE - POWER_ON_LEAD_S (none: DEADLINE < 0); written only when it changes. */
static void power_on_alarm(time_t deadline)
{
#ifdef FLIP_HAVE_NATIVE_DRM
	const char *native = getenv("FLIPUI_DRM");
	if (native && !strcmp(native, "1"))
		return;
#endif

	static time_t written = -2;
	time_t at = deadline >= 0 ? deadline - POWER_ON_LEAD_S : 0;
	if (getenv("FLIPUI_MOCK") || at == written) return;     /* host tests: the phone's RTC is not theirs */
	int fd = timerfd_create(CLOCK_POWER_OFF_ALARM, TFD_CLOEXEC);
	struct itimerspec when = {.it_value = {.tv_sec = at > 0 ? at : 0}};
	if (fd >= 0 && !timerfd_settime(fd, 0, &when, NULL)) written = at;
	else fprintf(stderr, "flip-ui: power-on alarm not set: %s\n", strerror(errno));
	if (fd >= 0) close(fd);
}
static void arm(void)
{
	if (timer_fd < 0) return;
	time_t deadline = alarm_set_deadline(&alarms, silence_minutes());
	power_on_alarm(deadline);
	struct itimerspec at = {0};
	if (deadline >= 0 && no_wake) {
		fprintf(stderr, "flip-ui: no wake-up alarm clock (%s): alarms ring only while the phone is awake\n", strerror(no_wake));
		no_wake = 0;
	}
	if (deadline >= 0) at.it_value.tv_sec = deadline - (time_t)test_offset > 0 ? deadline - (time_t)test_offset : 1;
	if (!timerfd_settime(timer_fd, TFD_TIMER_ABSTIME | TFD_TIMER_CANCEL_ON_SET, &at, NULL)) return;
	if (errno == ECANCELED) lv_async_call(clock_was_set, NULL);   /* set between our read and now: armed, but look again */
	else fprintf(stderr, "flip-ui: alarm timer not set: %s\n", strerror(errno));
}
static void timer_ready(int fd, short events, void *user)
{
	(void)events; (void)user;
	uint64_t expirations;
	ssize_t n = read(fd, &expirations, sizeof expirations);
	bool clock_set = n < 0 && errno == ECANCELED;            /* the wall clock was set: AlarmInitReceiver TIME_SET */
	if (n > 0 || clock_set) update(clock_set);
}
static void timer_init(void)
{
	/* no_wake: said when an alarm is set (arm) */
	timer_fd = plat_wake_timer(CLOCK_REALTIME_ALARM, CLOCK_REALTIME, timer_ready, NULL, &no_wake, &timer_watched);
	if (timer_fd >= 0 && !timer_watched) fprintf(stderr, "flip-ui: alarm timer not watched: checked every second instead\n");
}
static void countdown_tick(void);
void clock_tick(void)
{
	countdown_tick();
	if (timer_watched) return;
	time_t deadline = alarm_set_deadline(&alarms, silence_minutes());
	if (deadline >= 0 && now() >= deadline) update(false);
}

/* Test hook (fake framebuffer and mocks only): FLIPUI_ALARM_CLOCK="ms:epoch,..." sets the alarms' clock to epoch
 * from ms after start-up on, the way a network time update would. */
static const char *clock_script;
static long long clock_script_started;
static void clock_script_step(lv_timer_t *timer)
{
	long long started = clock_script_started, at = 0, epoch = 0;
	int used = 0;
	while (clock_script && sscanf(clock_script, "%lld:%lld%n", &at, &epoch, &used) == 2) {
		if (plat_now_ms() - started < at) { lv_timer_set_period(timer, (uint32_t)(at - (plat_now_ms() - started))); return; }
		test_offset = epoch - time(NULL);
		clock_script += used + (clock_script[used] == ',');
		update(true);
	}
	lv_timer_delete(timer);
}
static void clock_script_start(void)
{
	clock_script = getenv("FLIPUI_MOCK") && getenv("FLIPUI_FAKEFB") ? getenv("FLIPUI_ALARM_CLOCK") : NULL;
	clock_script_started = plat_now_ms();
	long long at, epoch; int used = 0;
	if (clock_script && sscanf(clock_script, "%lld:%lld%n", &at, &epoch, &used) == 2 && at == 0) {
		test_offset = epoch - time(NULL);                       /* the clock at start-up: before the first look */
		clock_script += used + (clock_script[used] == ',');
	}
	if (clock_script && *clock_script) lv_timer_create(clock_script_step, 1, NULL);
}

static void zone_changed(void) { if (timer_fd >= 0) update(true); }   /* AlarmInitReceiver TIMEZONE_CHANGED */
static void countdown_start(void);
void clock_start(void)
{
	load();
	timer_init();
	countdown_start();
	plat_watch_time_zone(zone_changed);
	clock_script_start();
	update(true);                                        /* start-up: alarms missed while off, a restart while ringing */
}

/* ------------------------------------------------------------------------------------------------ ringing */
static void buzz_step(lv_timer_t *timer) { (void)timer; plat_vibrate(500); }    /* stock VIBRATE_PATTERN 500 on, 500 off */
static void sound_stop(void)
{
	if (sound_retry) { lv_timer_delete(sound_retry); sound_retry = NULL; }
	job_cancel_user(&sound_job);
	plat_audio_control("alarm-stop\n");
	music_interruption(MUSIC_BY_ALARM, false);           /* stock: the alarm abandons its transient audio focus */
}
static void sound_start(void);
static void sound_retry_due(lv_timer_t *timer) { (void)timer; sound_retry = NULL; sound_start(); }
static void sounded(int status, const char *output, void *user)
{
	(void)user;
	music_interruption(MUSIC_BY_ALARM, false);           /* the alarm's sound ended (or was refused) */
	if (!ringing || silenced) { plat_audio_control("alarm-stop\n"); return; }    /* stopped while the request was on its way */
	if (status && status != 2 && output && strstr(output, "call in progress") && !in_call() && sound_tries < 5 && !sound_retry) {
		timer_once(&sound_retry, 1000, sound_retry_due, NULL);   /* the call is ending: speech closes shortly */
	} else if (status && status != 2 && status != 130) fprintf(stderr, "flip-ui: alarm sound unavailable\n");
}
static const char *ring_sound(void)
{
	if (ringing == TIMER_RING) return timer_sound();
	struct alarm *a = alarm_find(&alarms, ringing);
	return a ? a->sound : "";
}
static void sound_start(void)
{
	const char *sound = ring_sound();
	if (!ringing || silenced || !sound[0] || in_call()) return;
	sound_tries++;
	music_interruption(MUSIC_BY_ALARM, true);            /* stock AsyncRingtonePlayer: AUDIOFOCUS_GAIN_TRANSIENT */
	const char *args[] = {"flip-audio-native", "alarm", sound, NULL};
	job_run_argv(args, sounded, &sound_job, true);
}
static void keep_awake(void) { plat_keep_awake(ringing && !silenced); shell_keep_screen_on(ringing != 0); }
static void ring_softkeys(void)
{
	if (ring_page && ringing == TIMER_RING) page_set_softkeys(ring_page, "", "Stop", "");    /* stock ExpiredTimersActivity */
	else if (ring_page) page_set_softkeys(ring_page, "Stop", "Snooze", silenced ? "" : "Silence");
}
static void silence(void)
{
	if (!ringing || silenced) return;
	silenced = true;
	sound_stop();
	if (buzz) { lv_timer_delete(buzz); buzz = NULL; }
	plat_vibrate(0);
	keep_awake();
	ring_softkeys();
}
enum ring_action { RING_STOP, RING_SNOOZE };
static void act(enum ring_action action)
{
	if (ringing == TIMER_RING) { timer_stopped(); return; }  /* the timer has Stop alone: every way out stops it */
	struct alarm *a = alarm_find(&alarms, ringing);
	if (!a) return;
	time_t t = now();
	int minutes = snooze_minutes();
	if (action == RING_SNOOZE) alarm_snooze(a, t, minutes); else alarm_stop(a, t);
	save();
	ring_end();
	if (action == RING_SNOOZE) {
		char text[48];
		snprintf(text, sizeof text, "Snoozing for %d minutes", minutes);      /* stock alarm_alert_snooze_set */
		shell_toast_outcome(text);
	}
	list_refresh();
	arm();
}
static void ring_stop(page_t *p) { (void)p; act(RING_STOP); }
static void ring_silence(page_t *p) { (void)p; silence(); }
static bool ring_key(page_t *p, int code)
{
	(void)p;
	if (code == K_OK) { act(RING_SNOOZE); return true; }
	if (code == K_BACK) { act(RING_STOP); return true; }        /* stock AlarmActivity.onKeyUp KEYCODE_BACK: dismiss */
	return code != K_SOFT_LEFT && code != K_SOFT_RIGHT;          /* nothing else under a ringing alarm */
}
static void ring_pop(void *page)
{
	if (page == ring_page && page_top() == ring_page && !ringing) page_pop();
}
static void ring_shown(page_t *p) { if (!ringing) lv_async_call(ring_pop, p); }
static void ring_destroyed(page_t *p)
{
	if (ring_page != p) return;
	ring_page = NULL; ring_time = ring_ampm = ring_label = NULL;
	if (ringing && plat_exit_code < 0) act(RING_STOP);          /* End took every page away: stock Home = dismiss */
}
/* A: the alarm ringing; NULL: the timer (its length and "Time's up", stock timer_times_up) */
static void ring_page_open(const struct alarm *a)
{
	page_t *p = page_push_urgent(a ? "Alarm" : "Timer");
	if (!p) return;
	ring_page = p;
	p->on_key = ring_key;
	if (a) { p->on_left = ring_stop; p->on_right = ring_silence; }
	p->on_destroy = ring_destroyed; p->on_show = ring_shown;
	lv_obj_set_flex_align(p->root, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	page_clock_face(p, false, &ring_time, &ring_ampm, &ring_label);
	char time[16];
	if (a) time_text(a->at.hour, a->at.minute, time, sizeof time, false); else timer_text(timer.length_ms, time, sizeof time);
	lv_label_set_text(ring_time, time);
	lv_label_set_text(ring_ampm, !a || shell_24_hour_time() ? "" : a->at.hour < 12 ? "AM" : "PM");
	lv_label_set_text(ring_label, a ? label_of(a) : "Time's up");
	ring_softkeys();
}
static void ring_start(unsigned id)
{
	struct alarm *a = id == TIMER_RING ? NULL : alarm_find(&alarms, id);
	if (!a && id != TIMER_RING) return;
	if (a && call_incoming()) {                                   /* stock: a call snoozes a ringing alarm */
		char text[48];
		alarm_snooze(a, now(), snooze_minutes());
		save();
		snprintf(text, sizeof text, "Snoozing for %d minutes", snooze_minutes());
		shell_toast_outcome(text);                                /* said when the call page closes */
		return;
	}
	ringing = id; silenced = false; sound_tries = 0;
	keep_awake();
	shell_notice_hide();
	shell_wake_for_notice();                                      /* main display, or the outer one if the lid is closed */
	ring_page_open(a);
	sound_start();
	if (a ? a->vibrate : timer_vibrate()) { buzz = lv_timer_create(buzz_step, 1000, NULL); plat_vibrate(500); }
	outer_draw();                       /* lit now if the lid is closed, and current when it closes later */
}
static void ring_end(void)
{
	if (!ringing) return;
	ringing = 0;
	sound_stop();
	if (buzz) { lv_timer_delete(buzz); buzz = NULL; }
	plat_vibrate(0);
	keep_awake();
	if (ring_page && page_top() == ring_page) page_pop();         /* else it closes when it is shown again */
	outer_draw();
	if (timer.phase == TIMER_EXPIRED) lv_async_call(countdown_later, NULL);   /* a timer that ran out meanwhile */
}
/* Stock AlarmService.PhoneStateChangeListener: a call that starts while an alarm rings snoozes it. An alarm that
 * began during a call rings without sound (the call holds audio) and gets its sound when the call ends. */
void clock_call_state(int state)
{
	bool started = state >= 0 && call_state < 0, ended = state < 0 && call_state >= 0;
	call_state = state;
	if (started && ringing == TIMER_RING) silence();              /* the call has the sound; Time's up stays */
	else if (started && ringing) act(RING_SNOOZE);
	if (ended && ringing && !silenced) { sound_tries = 0; sound_start(); }
}
void clock_lid_changed(bool closed) { if (ringing && closed) act(RING_STOP); }   /* stock ClamShellBroadcastReceiver */
bool clock_volume_key(int code)
{
	(void)code;
	if (!ringing) return false;
	int keys = volume_keys();                                     /* stock "Volume buttons" */
	if (keys == 1) act(RING_SNOOZE); else if (keys == 2) act(RING_STOP); else silence();
	return true;
}
bool clock_outer(const char *time_now)
{
	if (ringing == TIMER_RING) {
		char length[16];
		timer_text(timer.length_ms, length, sizeof length);
		outer_card(LV_SYMBOL_BELL, "Time's up", length, time_now);
		return true;
	}
	struct alarm *a = ringing ? alarm_find(&alarms, ringing) : NULL;
	if (!a) return false;
	char time[16];
	time_text(a->at.hour, a->at.minute, time, sizeof time, true);
	outer_card(LV_SYMBOL_BELL, label_of(a), time, time_now);    /* stock KeyguardSmallAlarmView */
	return true;
}

/* ------------------------------------------------------------------------------------------------ missed */
unsigned clock_missed_count(void)
{
	unsigned n = 0;
	for (unsigned i = 0; i < alarms.count; i++) n += alarm_missed_shown(&alarms.items[i], now());
	return n;
}
static void missed_open(lv_event_t *event)
{
	struct alarm *a = alarm_find(&alarms, (unsigned)(uintptr_t)lv_event_get_user_data(event));
	if (a) { a->missed = (struct alarm_when){0}; save(); }
	alarm_tab();
}
void clock_notification_rows(page_t *page, lv_obj_t *list)
{
	for (unsigned i = 0; i < alarms.count; i++) {
		const struct alarm *a = &alarms.items[i];
		if (!alarm_missed_shown(a, now())) continue;
		char time[16], text[160];
		time_text(a->missed.hour, a->missed.minute, time, sizeof time, true);
		snprintf(text, sizeof text, "Missed alarm\n%s - %s", time, label_of(a));     /* stock alarm_missed_text */
		list_item(page, list, LV_SYMBOL_BELL, text, missed_open, (void *)(uintptr_t)a->id);
	}
}
void clock_notifications_clear(void)
{
	bool cleared = false;
	for (unsigned i = 0; i < alarms.count; i++)
		if (alarms.items[i].missed.year) { alarms.items[i].missed = (struct alarm_when){0}; cleared = true; }
	if (cleared) save();
}

/* ------------------------------------------------------------------------------------------------ list */
static void summary_text(const struct alarm *a, char *out, size_t size)
{
	char when[64] = "", repeat[48];
	time_t t = now();
	if (a->state == ALARM_SNOOZED) {
		char time[16];
		time_text(a->at.hour, a->at.minute, time, sizeof time, true);
		snprintf(when, sizeof when, "Snoozing until %s", time);              /* stock alarm_alert_snooze_until */
	} else if ((a->days & ALARM_ALL_DAYS)) {
		alarm_repeat_text(a->days, repeat, sizeof repeat);
		snprintf(when, sizeof when, "%s", repeat);
	} else if (a->state == ALARM_SET) {
		struct alarm_when today = alarm_when_of(t), tomorrow = alarm_when_of(t + 86400);
		bool is_today = a->at.year == today.year && a->at.month == today.month && a->at.day == today.day;
		bool is_tomorrow = a->at.year == tomorrow.year && a->at.month == tomorrow.month && a->at.day == tomorrow.day;
		struct tm date = {.tm_year = a->at.year - 1900, .tm_mon = a->at.month - 1, .tm_mday = a->at.day, .tm_hour = 12};
		if (is_today) snprintf(when, sizeof when, "Today");
		else if (is_tomorrow) snprintf(when, sizeof when, "Tomorrow");
		else { time_t noon = timegm(&date); gmtime_r(&noon, &date); strftime(when, sizeof when, "%a %d %b", &date); }
	}
	snprintf(out, size, "%s", when);
}
static void editor_open(unsigned id);
static void settings_page(void);
static void option_new(void *user) { (void)user; editor_open(0); }
static void option_edit(void *user) { editor_open((unsigned)(uintptr_t)user); }
static void option_settings(void *user) { (void)user; settings_page(); }
static void option_dismiss(void *user)
{
	struct alarm *a = alarm_find(&alarms, (unsigned)(uintptr_t)user);
	if (!a) return;
	struct alarm_set before = alarms;
	char time[16], text[64];
	time_text(a->at.hour, a->at.minute, time, sizeof time, true);
	alarm_stop(a, now());
	if (!commit(&before)) return;
	snprintf(text, sizeof text, "%s alarm dismissed", time);                     /* stock alarm_is_dismissed */
	shell_toast_outcome(text);
	list_refresh(); arm();
}
static void delete_confirmed(void *user)
{
	struct alarm_set before = alarms;
	if (!alarm_remove(&alarms, (unsigned)(uintptr_t)user) || !commit(&before)) return;
	shell_toast_outcome("Alarm deleted");                                         /* stock alarm_deleted */
	list_refresh(); arm();
}
static void option_delete(void *user)
{
	struct alarm *a = alarm_find(&alarms, (unsigned)(uintptr_t)user);
	if (!a) return;
	char time[16];
	time_text(a->hour, a->minute, time, sizeof time, true);
	page_confirm("Delete this alarm?", time, "Delete", delete_confirmed, user);   /* stock alarm_delete_question */
}
static void row_options(void *user)
{
	struct alarm *a = alarm_find(&alarms, (unsigned)(uintptr_t)user);
	if (!a) return;
	struct page_option items[5]; unsigned n = 0;
	if (alarm_dismissable(a, now())) items[n++] = (struct page_option){LV_SYMBOL_CLOSE, "Dismiss", option_dismiss};
	items[n++] = (struct page_option){LV_SYMBOL_EDIT, "Edit", option_edit};
	items[n++] = (struct page_option){LV_SYMBOL_TRASH, "Delete", option_delete};
	items[n++] = (struct page_option){LV_SYMBOL_PLUS, "New", option_new};
	items[n++] = (struct page_option){LV_SYMBOL_SETTINGS, "Settings", option_settings};
	page_options(items, n, user);
}
static const char *row_centre(void *user) { (void)user; return "Change"; }
static const struct page_row_keys ROW_KEYS = {row_options, row_centre};
static void row_clicked(lv_event_t *event)
{
	struct alarm *a = alarm_find(&alarms, (unsigned)(uintptr_t)lv_event_get_user_data(event));
	if (!a || unavailable) return;
	struct alarm_set before = alarms;
	alarm_enable(a, !a->enabled, now());
	if (!commit(&before)) { list_refresh(); return; }
	if (a->enabled) {
		char text[96];
		alarm_until_text(alarm_deadline(a, silence_minutes()), now(), text, sizeof text);    /* stock popAlarmSetToast */
		shell_toast(text);
	}
	list_refresh(); arm();
}
/* ------------------------------------------------------------------------------------------------ tabs */
static void alarm_tab(void), timer_tab(void), stopwatch_tab(void);
static void (*const TAB_OPEN[])(void) = {alarm_tab, timer_tab, stopwatch_tab};
static const char *const TAB_NAMES[] = {"Alarm", "Timer", "Stopwatch"};     /* stock menu_alarm, menu_timer, menu_stopwatch */
static const struct page_tabs CLOCK_TABS = {3, TAB_NAMES, TAB_OPEN};
static unsigned last_tab;                  /* Clock opens where it was left (stock DeskClock: the selected tab) */

static bool alarm_key(page_t *p, int code)
{
	(void)p;
	if (page_tabs_key(&CLOCK_TABS, 0, code)) return true;
	if (code != K_OK || unavailable || alarms.count) return false;
	editor_open(0);                                                       /* No alarms: the centre key is New */
	return true;
}
static void empty_settings(page_t *p) { (void)p; settings_page(); }
static int by_time(const void *x, const void *y)
{
	const struct alarm *a = *(const struct alarm *const *)x, *b = *(const struct alarm *const *)y;
	int order = a->hour * 60 + a->minute - (b->hour * 60 + b->minute);         /* stock: ORDER BY hour, minutes */
	return order ? order : a->id < b->id ? -1 : a->id > b->id;
}
static void list_build(page_t *p)
{
	struct page_place place = page_place_note(p);
	unsigned focused = 0;
	lv_obj_t *row = lv_group_get_focused(p->group);
	if (row) for (uint32_t i = 0; i < lv_obj_get_event_count(row); i++) {
		lv_event_dsc_t *entry = lv_obj_get_event_dsc(row, i);
		if (lv_event_dsc_get_cb(entry) == row_clicked) focused = (unsigned)(uintptr_t)lv_event_dsc_get_user_data(entry);
	}
	lv_obj_clean(p->root);
	p->list = NULL; p->on_key = alarm_key; p->on_left = NULL;
	page_tabs_strip(p, &CLOCK_TABS, 0);
	if (unavailable || !alarms.count) {
		page_empty(p->root, unavailable ? "Alarms unavailable" : "No alarms");     /* stock no_alarms */
		if (!unavailable) p->on_left = empty_settings;
		page_set_softkeys(p, unavailable ? "" : "Settings", unavailable ? "" : "New", "Back");
		return;
	}
	const struct alarm *order[ALARM_MAX];
	for (unsigned i = 0; i < alarms.count; i++) order[i] = &alarms.items[i];
	qsort(order, alarms.count, sizeof order[0], by_time);
	lv_obj_t *list = page_list(p), *same = NULL;
	for (unsigned i = 0; i < alarms.count; i++) {
		const struct alarm *a = order[i];
		char time[16], title[24 + ALARM_LABEL_MAX], summary[96];
		time_text(a->hour, a->minute, time, sizeof time, true);
		snprintf(title, sizeof title, "%s%s%s", time, a->label[0] ? "  " : "", a->label);   /* stock: time and title */
		summary_text(a, summary, sizeof summary);
		lv_obj_t *text, *sub, *toggle;
		lv_obj_t *item = page_setting_row(p, list, LV_SYMBOL_BELL, title, true, &text, &sub, &toggle);
		if (a->enabled) lv_obj_add_state(toggle, LV_STATE_CHECKED);
		lv_label_set_text(sub, summary);
		if (!summary[0]) lv_obj_add_flag(sub, LV_OBJ_FLAG_HIDDEN);
		page_add_focusable(p, item);
		lv_obj_add_event_cb(item, row_clicked, LV_EVENT_CLICKED, (void *)(uintptr_t)a->id);
		page_row_keys(item, &ROW_KEYS, (void *)(uintptr_t)a->id);
		if (a->id == focused) same = item;
	}
	page_place_restore(p, place, same);
	page_set_softkeys(p, "", "Change", "Back");
}
static void list_refresh(void) { if (list_page && page_top() == list_page) list_build(list_page); }
static void list_destroyed(page_t *p) { if (list_page == p) list_page = NULL; }
static void alarm_tab(void)
{
	if (list_page) { page_reveal(list_page); list_build(list_page); return; }
	page_t *p = page_push("Clock");
	if (!p) return;
	list_page = p; last_tab = 0;
	p->on_show = list_build; p->on_destroy = list_destroyed;
	list_build(p);
}
void clock_open(void) { TAB_OPEN[last_tab](); }

/* ------------------------------------------------------------------------------------------- timer, stopwatch */
/* Their store: "timer" and "stopwatch" in the settings directory, written at each change of phase (never while
 * they count). The timer's end is a wake-up timer on the boot clock, so it rings from suspend and a wall-clock
 * change does not move it. A tab redraws only while it is on top and the screen is on (resumed by clock_tick). */
#define TIMER_TONE_DEFAULT 2                /* Kitchen Bell: stock's own timer sound is not ours to ship */
static struct stopwatch stopwatch;
static int countdown_fd = -1, countdown_no_wake;
static bool countdown_watched;
static page_t *timer_page, *stopwatch_page;
static lv_obj_t *count_big, *count_under, *lap_list;
static lv_timer_t *count_redraw;
static char typed[7];                       /* digits typed on the Timer while it is set up, hhmmss from the right */

static struct timer_now timer_now(void)
{
	static char boot[TIMER_BOOT_ID];
	if (!boot[0]) {
		FILE *f = fopen("/proc/sys/kernel/random/boot_id", "r");
		if (f) { if (!fgets(boot, sizeof boot, f)) boot[0] = 0; fclose(f); }
		boot[strcspn(boot, "\n")] = 0;
	}
	struct timespec up, wall;
	clock_gettime(CLOCK_BOOTTIME, &up); clock_gettime(CLOCK_REALTIME, &wall);
	struct timer_now n = {up.tv_sec * 1000LL + up.tv_nsec / 1000000, wall.tv_sec * 1000LL + wall.tv_nsec / 1000000, boot};
	/* test hook (fake framebuffer and mocks only): FLIPUI_TIMER_CLOCK=MS pins the boot clock at MS, so a running timer
	 * or stopwatch of a seeded store shows the same time in every capture; MS+ starts it there and lets it run */
	const char *pinned = getenv("FLIPUI_MOCK") && getenv("FLIPUI_FAKEFB") ? getenv("FLIPUI_TIMER_CLOCK") : NULL;
	static long long first = -1;
	if (pinned) {
		if (first < 0) first = n.boot_ms;
		n.boot_ms = atoll(pinned) + (pinned[strlen(pinned) - 1] == '+' ? n.boot_ms - first : 0);
	}
	return n;
}
static void timer_save(void)
{
	char text[160];
	if (timer_format(&timer, text, sizeof text) < sizeof text) settings_write_text("timer", text);
}
static void stopwatch_save(void)
{
	char text[STOPWATCH_LAPS * 24 + 128];
	if (stopwatch_format(&stopwatch, text, sizeof text) < sizeof text) settings_write_text("stopwatch", text);
}
static int tone_choice(void)
{
	int tone = settings_read_int("timer_sound", TIMER_TONE_DEFAULT);         /* 0: Silent, else a licensed tone */
	return tone_or(tone, TIMER_TONE_DEFAULT);
}
static const char *timer_sound(void)
{
	static char path[160];
	return tone_get(tone_choice(), false, path, sizeof path, NULL, 0) ? path : "";
}
static bool timer_vibrate(void) { return settings_read_int("timer_vibrate", 0) == 1; }      /* AOSP: off */

static void timer_refresh(void)
{
	if (!timer_page || !count_big) return;
	struct timer_now n = timer_now();
	char text[32], digits[8];
	if (timer.phase == TIMER_IDLE) {
		if (typed[0]) snprintf(digits, sizeof digits, "%s", typed); else timer_ms_digits(timer.length_ms, digits, sizeof digits);
		timer_digits_text(digits, text, sizeof text);
	} else timer_text(timer_left(&timer, &n), text, sizeof text);
	page_time_face_set(count_big, text);
	lv_label_set_text(count_under, timer.phase == TIMER_PAUSED ? "Paused" : timer.phase == TIMER_EXPIRED ? "Time's up" : "");
	long long set = typed[0] ? timer_digits_ms(typed) : timer.length_ms;
	switch (timer.phase) {
	case TIMER_IDLE: page_set_softkeys(timer_page, "Settings", set > 0 ? "Start" : "", typed[0] ? "Erase" : "Back"); break;
	case TIMER_RUNNING: page_set_softkeys(timer_page, "Reset", "Pause", "Back"); break;     /* stock updateMenuBar */
	case TIMER_PAUSED: page_set_softkeys(timer_page, "Reset", "Resume", "Back"); break;
	case TIMER_EXPIRED: page_set_softkeys(timer_page, "", "Stop", "Back"); break;
	}
}
static void laps_build(void)
{
	if (!lap_list) return;
	lv_obj_clean(lap_list);
	for (unsigned i = stopwatch.laps; i-- > 0;) {                              /* the newest first (AOSP LapsAdapter) */
		char name[16], lap[24], total[24], value[56];
		snprintf(name, sizeof name, "Lap %u", i + 1);                       /* stock lap_number_single_digit */
		stopwatch_text(stopwatch.lap_ms[i] - (i ? stopwatch.lap_ms[i - 1] : 0), lap, sizeof lap);
		stopwatch_text(stopwatch.lap_ms[i], total, sizeof total);
		snprintf(value, sizeof value, "%s   %s", lap, total);
		page_info_row(lap_list, name, value);
	}
}
static void stopwatch_refresh(void)
{
	if (!stopwatch_page || !count_big) return;
	struct timer_now n = timer_now();
	char text[32];
	stopwatch_text(stopwatch_total(&stopwatch, &n), text, sizeof text);
	page_time_face_set(count_big, text);
	switch (stopwatch.phase) {                                               /* stock flashMenubar */
	case STOPWATCH_RESET: page_set_softkeys(stopwatch_page, "", "Start", "Back"); break;
	case STOPWATCH_RUNNING: page_set_softkeys(stopwatch_page, stopwatch.laps < STOPWATCH_LAPS ? "Lap" : "", "Pause", "Back"); break;
	case STOPWATCH_PAUSED: page_set_softkeys(stopwatch_page, "Reset", "Resume", "Back"); break;
	}
}
static bool counting(void)
{
	page_t *top = page_top();
	return (top && top == timer_page && timer.phase == TIMER_RUNNING) ||
	       (top && top == stopwatch_page && stopwatch.phase == STOPWATCH_RUNNING);
}
static void count_redraw_step(lv_timer_t *step)
{
	if (!plat_screen_on() || !counting()) { lv_timer_pause(step); return; }   /* resumed by clock_tick */
	timer_refresh(); stopwatch_refresh();
}
static void count_redraw_follow(void)
{
	if (!count_redraw) count_redraw = lv_timer_create(count_redraw_step, 100, NULL);
	lv_timer_set_period(count_redraw, page_top() == stopwatch_page ? 100 : 250);     /* tenths; a second's turn */
	if (counting() && plat_screen_on()) lv_timer_resume(count_redraw); else lv_timer_pause(count_redraw);
}

/* the timer's end: armed on the boot clock as what is left from now (relative: counts suspend, and a pinned test
 * clock cannot make it fire at once), or nothing */
static void countdown_arm(void)
{
	if (countdown_fd < 0) return;
	struct timer_now n = timer_now();
	long long at = timer_deadline(&timer, &n), left = at - n.boot_ms;
	struct itimerspec when = {0};
	if (at >= 0) { left = left > 0 ? left : 1; when.it_value = (struct timespec){left / 1000, left % 1000 * 1000000}; }
	if (timerfd_settime(countdown_fd, 0, &when, NULL)) fprintf(stderr, "flip-ui: timer not set: %s\n", strerror(errno));
	if (at >= 0 && countdown_no_wake) {
		fprintf(stderr, "flip-ui: no wake-up clock for the timer (%s): it rings only while the phone is awake\n", strerror(countdown_no_wake));
		countdown_no_wake = 0;
	}
}
static void countdown_check(void)
{
	struct timer_now n = timer_now();
	if (timer_check(&timer, &n)) timer_save();
	if (timer.phase == TIMER_EXPIRED && !ringing) ring_start(TIMER_RING);
	countdown_arm();
	timer_refresh();
}
static void countdown_later(void *unused) { (void)unused; countdown_check(); }
static void countdown_fired(int fd, short events, void *user)
{
	(void)events; (void)user;
	uint64_t expirations;
	if (read(fd, &expirations, sizeof expirations) > 0) countdown_check();
}
static void countdown_start(void)
{
	char text[STOPWATCH_LAPS * 24 + 128];
	bool broken;
	if (store_read("timer", text, sizeof text, &broken) && !timer_parse(&timer, text)) broken = true;
	if (broken) fprintf(stderr, "flip-ui: the timer's store is unreadable: it starts afresh\n");
	if (store_read("stopwatch", text, sizeof text, &broken) && !stopwatch_parse(&stopwatch, text)) broken = true;
	if (broken) fprintf(stderr, "flip-ui: the stopwatch's store is unreadable: it starts afresh\n");
	countdown_fd = plat_wake_timer(CLOCK_BOOTTIME_ALARM, CLOCK_BOOTTIME, countdown_fired, NULL, &countdown_no_wake, &countdown_watched);
	countdown_check();                      /* ran out while the interface was not running (a restart): it rings now */
}
static void countdown_tick(void)
{
	if (!countdown_watched && timer.phase == TIMER_RUNNING) countdown_check();
	if (count_redraw && counting() && plat_screen_on()) lv_timer_resume(count_redraw);
}
static void timer_stopped(void)
{
	timer_reset(&timer);
	timer_save();
	if (ringing == TIMER_RING) ring_end();      /* waiting behind an alarm: that one keeps ringing */
	countdown_arm();
	timer_refresh();
}

/* the Timer and Stopwatch tabs: the strip, the time, a line under it; the stopwatch's laps */
static void count_destroyed(page_t *p)
{
	if (p == timer_page) timer_page = NULL;
	if (p == stopwatch_page) stopwatch_page = NULL;
	count_big = count_under = lap_list = NULL;
	if (count_redraw) lv_timer_pause(count_redraw);
}
static void count_hidden(page_t *p) { (void)p; if (count_redraw) lv_timer_pause(count_redraw); }
static void count_shown(page_t *p) { (void)p; timer_refresh(); stopwatch_refresh(); count_redraw_follow(); }
static page_t *count_page(unsigned tab, page_t **slot)
{
	page_t *p = page_push("Clock");
	if (!p) return NULL;
	*slot = p; last_tab = tab;
	p->on_destroy = count_destroyed; p->on_hide = count_hidden; p->on_show = count_shown;
	page_tabs_strip(p, &CLOCK_TABS, tab);
	count_big = page_time_face(p, &count_under);
	return p;
}

static void timer_start_now(void)
{
	struct timer_now n = timer_now();
	if (timer.phase == TIMER_IDLE && typed[0]) {
		if (!timer_set(&timer, timer_digits_ms(typed))) return;
		typed[0] = 0;
	}
	if (!timer_start(&timer, &n)) return;
	timer_save(); countdown_arm(); timer_refresh(); count_redraw_follow();
}
static bool timer_key(page_t *p, int code)
{
	(void)p;
	if (page_tabs_key(&CLOCK_TABS, 1, code)) return true;
	struct timer_now n = timer_now();
	if (code == K_OK) {
		if (timer.phase == TIMER_RUNNING) { if (timer_pause(&timer, &n)) { timer_save(); countdown_arm(); } }
		else if (timer.phase == TIMER_EXPIRED) { if (ringing == TIMER_RING) act(RING_STOP); else timer_stopped(); }
		else timer_start_now();
		timer_refresh(); count_redraw_follow();
		return true;
	}
	if (timer.phase == TIMER_IDLE && (code == K_BACK && typed[0])) { typed[strlen(typed) - 1] = 0; timer_refresh(); return true; }
	int digit = code >= K_1 && code <= K_1 + 8 ? code - K_1 + 1 : code == K_0 ? 0 : -1;
	if (timer.phase != TIMER_IDLE || digit < 0) return false;
	size_t n_typed = strlen(typed);
	if (n_typed < 6 && (n_typed || digit)) { typed[n_typed] = (char)('0' + digit); typed[n_typed + 1] = 0; }   /* a first 0 is nothing */
	timer_refresh();
	return true;
}
static void timer_left_key(page_t *p)
{
	(void)p;
	if (timer.phase == TIMER_IDLE) { settings_page(); return; }
	if (timer.phase != TIMER_RUNNING && timer.phase != TIMER_PAUSED) return;
	timer_reset(&timer);
	timer_save(); countdown_arm(); timer_refresh(); count_redraw_follow();
}
static void timer_right_key(page_t *p)
{
	(void)p;
	if (timer.phase == TIMER_IDLE && typed[0]) { typed[strlen(typed) - 1] = 0; timer_refresh(); return; }   /* Erase */
	page_pop();
}
static void timer_tab(void)
{
	if (timer_page) { page_reveal(timer_page); return; }
	page_t *p = count_page(1, &timer_page);
	if (!p) return;
	p->on_key = timer_key; p->on_left = timer_left_key; p->on_right = timer_right_key;
	typed[0] = 0;
	timer_refresh(); count_redraw_follow();
}

static bool stopwatch_key(page_t *p, int code)
{
	if (page_tabs_key(&CLOCK_TABS, 2, code)) return true;
	if ((code == K_UP || code == K_DOWN) && lap_list) { page_scroll_step(lap_list, code == K_UP ? -40 : 40); return true; }   /* the laps */
	if (code != K_OK) return false;
	struct timer_now n = timer_now();
	if (stopwatch.phase == STOPWATCH_RUNNING ? stopwatch_pause(&stopwatch, &n) : stopwatch_start(&stopwatch, &n)) stopwatch_save();
	stopwatch_refresh(); count_redraw_follow();
	return true;
}
static void stopwatch_left_key(page_t *p)
{
	(void)p;
	struct timer_now n = timer_now();
	bool changed = stopwatch.phase == STOPWATCH_RUNNING ? stopwatch_lap(&stopwatch, &n) : stopwatch_reset(&stopwatch);
	if (!changed) return;
	stopwatch_save(); laps_build(); stopwatch_refresh(); count_redraw_follow();
}
static void stopwatch_tab(void)
{
	if (stopwatch_page) { page_reveal(stopwatch_page); return; }
	page_t *p = count_page(2, &stopwatch_page);
	if (!p) return;
	p->on_key = stopwatch_key; p->on_left = stopwatch_left_key;
	lap_list = page_list(p);
	laps_build(); stopwatch_refresh(); count_redraw_follow();
}

/* ------------------------------------------------------------------------------------------------ editor */
struct editor { unsigned id; struct alarm draft; lv_obj_t *time, *repeat, *sound, *label, *vibrate; };
static const char *sound_name(const char *path, char *out, size_t size)
{
	if (!path[0]) return "Silent";                                                /* stock silent_ringtone_title */
	int number = tone_of(path);
	if (number) return tone_get(number, false, NULL, 0, out, size) ? out : "Default";       /* removed: the audio service's own tone */
	const char *base = strrchr(path, '/');
	snprintf(out, size, "%s", base ? base + 1 : path);
	char *dot = strrchr(out, '.');
	if (dot && !strcmp(dot, ".wav")) *dot = 0;
	return out;
}
static void editor_summaries(page_t *p)
{
	struct editor *e = p->ctx;
	char text[96], name[64];
	time_text(e->draft.hour, e->draft.minute, text, sizeof text, true);
	lv_label_set_text(e->time, text);
	alarm_repeat_text(e->draft.days, text, sizeof text);
	lv_label_set_text(e->repeat, text[0] ? text : "Never");                       /* stock alarm_add_repeat_never */
	lv_label_set_text(e->sound, sound_name(e->draft.sound, name, sizeof name));
	lv_label_set_text(e->label, e->draft.label);
	if (e->draft.label[0]) lv_obj_remove_flag(e->label, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(e->label, LV_OBJ_FLAG_HIDDEN);
	if (e->draft.vibrate) lv_obj_add_state(e->vibrate, LV_STATE_CHECKED); else lv_obj_remove_state(e->vibrate, LV_STATE_CHECKED);
}
static void editor_save(page_t *p)
{
	struct editor *e = p->ctx;
	if (unavailable) { shell_toast("Alarms unavailable"); return; }
	struct alarm_set before = alarms;
	struct alarm *a = e->id ? alarm_find(&alarms, e->id) : NULL;
	if (e->id && !a) { page_pop(); return; }                                       /* deleted meanwhile */
	if (!a) {
		if (alarms.count >= ALARM_MAX) { shell_toast("No room for more alarms"); return; }
		e->draft.id = alarm_new_id(&alarms);
		a = &alarms.items[alarms.count++];
	}
	*a = e->draft;
	alarm_enable(a, true, now());                                                 /* a saved alarm is on (stock) */
	if (!commit(&before)) return;
	char text[96];
	alarm_until_text(alarm_deadline(a, silence_minutes()), now(), text, sizeof text);
	page_pop();
	shell_toast_outcome(text);
	list_refresh(); arm();
}
static void editor_destroyed(page_t *p) { free(p->ctx); }
/* Set time: hour, minute (and AM/PM) columns */
static void time_chosen(page_t *p)
{
	struct editor *e = p->ctx;
	unsigned hour = page_columns_selected(p, 0), minute = page_columns_selected(p, 1);
	if (!shell_24_hour_time()) hour = (hour + 1) % 12 + (page_columns_selected(p, 2) ? 12 : 0);   /* 1..12 + AM/PM */
	e->draft.hour = (int)hour; e->draft.minute = (int)minute;
	page_pop();
}
static void time_open(struct editor *e)
{
	static char hours12[64], hours24[128], minutes[256];
	if (!minutes[0]) {
		size_t used = 0;
		for (int i = 1; i <= 12; i++) used += (size_t)snprintf(hours12 + used, sizeof hours12 - used, "%s%d", i > 1 ? "\n" : "", i);
		used = 0;
		for (int i = 0; i < 24; i++) used += (size_t)snprintf(hours24 + used, sizeof hours24 - used, "%s%02d", i ? "\n" : "", i);
		used = 0;
		for (int i = 0; i < 60; i++) used += (size_t)snprintf(minutes + used, sizeof minutes - used, "%s%02d", i ? "\n" : "", i);
	}
	page_t *p = page_push("Set time");                                            /* stock alarm_add_time_set */
	if (!p) return;
	p->ctx = e;
	bool twelve = !shell_24_hour_time();
	struct page_column columns[3] = {
		{twelve ? hours12 : hours24, true, twelve ? (unsigned)((e->draft.hour + 11) % 12) : (unsigned)e->draft.hour},
		{minutes, true, (unsigned)e->draft.minute},
		{"AM\nPM", false, e->draft.hour >= 12},
	};
	page_columns(p, columns, twelve ? 3 : 2, ":", time_chosen);
	page_set_softkeys(p, "", "Select", "Back");
}
/* Repeat: the days, Sunday first */
static void day_clicked(lv_event_t *event)
{
	lv_obj_t *row = lv_event_get_target(event);
	page_t *p = page_top();
	struct editor *e = p ? p->ctx : NULL;
	if (!e) return;
	unsigned day = (unsigned)(uintptr_t)lv_event_get_user_data(event);
	e->draft.days ^= 1u << day;
	lv_obj_t *toggle = lv_obj_get_child(row, -1);
	if (e->draft.days & 1u << day) lv_obj_add_state(toggle, LV_STATE_CHECKED); else lv_obj_remove_state(toggle, LV_STATE_CHECKED);
}
static void repeat_open(struct editor *e)
{
	static const char *const days[7] = {"Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"};
	page_t *p = page_push("Repeat");                                              /* stock alarm_add_repeat */
	if (!p) return;
	p->ctx = e;
	lv_obj_t *list = page_list(p);
	for (unsigned d = 0; d < 7; d++) {
		lv_obj_t *text, *sub, *toggle;
		lv_obj_t *row = page_setting_row(p, list, "", days[d], true, &text, &sub, &toggle);
		lv_obj_add_flag(sub, LV_OBJ_FLAG_HIDDEN);
		if (e->draft.days & 1u << d) lv_obj_add_state(toggle, LV_STATE_CHECKED);
		page_add_focusable(p, row);
		lv_obj_add_event_cb(row, day_clicked, LV_EVENT_CLICKED, (void *)(uintptr_t)d);
	}
	page_set_softkeys(p, "", "Change", "Back");
}
/* Sound: Silent, the licensed tones, the stock alarm sounds if extracted */
struct sound_choice { struct editor *e; unsigned count; char path[TONES_MAX + 21][160]; };
static bool sound_chosen(unsigned index, void *user)
{
	struct sound_choice *c = user;
	if (index < c->count) snprintf(c->e->draft.sound, sizeof c->e->draft.sound, "%s", c->path[index]);
	return true;
}
static void sound_added(int number, void *user)
{
	struct sound_choice *c = user;
	tone_get(number, false, c->e->draft.sound, sizeof c->e->draft.sound, NULL, 0);
	page_t *p = page_top();
	if (p && p->ctx == c->e) editor_summaries(p);
}
static int by_name(const void *a, const void *b) { return strcmp(*(char *const *)a, *(char *const *)b); }
static void sound_open(struct editor *e)
{
	static struct sound_choice c;
	static char names[TONES_MAX + 21][48];
	struct page_sound sounds[TONES_MAX + 21]; int numbers[TONES_MAX + 1];
	c.e = e; c.count = 0;
	sounds[c.count] = (struct page_sound){"Silent", NULL}; c.path[c.count++][0] = 0;
	for (unsigned end = tone_rows(sounds, numbers, 1, 1, false); c.count < end; c.count++)
		snprintf(c.path[c.count], sizeof c.path[0], "%s", sounds[c.count].path);
	DIR *d = opendir(STOCK_ALARMS);
	char *files[20]; unsigned found = 0;
	for (struct dirent *f; d && (f = readdir(d)) && found < 20;) {
		size_t n = strlen(f->d_name);
		char *copy = n > 4 && n < 40 && !strcmp(f->d_name + n - 4, ".wav") && f->d_name[0] != '.' ? strdup(f->d_name) : NULL;
		if (copy) files[found++] = copy;
	}
	if (d) closedir(d);
	qsort(files, found, sizeof files[0], by_name);
	for (unsigned i = 0; i < found; i++) {
		snprintf(c.path[c.count], sizeof c.path[0], "%s/%s", STOCK_ALARMS, files[i]);
		sound_name(c.path[c.count], names[c.count], sizeof names[0]);
		sounds[c.count] = (struct page_sound){names[c.count], c.path[c.count]}; c.count++;
		free(files[i]);
	}
	unsigned selected = c.count;
	for (unsigned i = 0; i < c.count; i++) if (!strcmp(c.path[i], e->draft.sound)) selected = i;
	page_sound_picker("Sound", sounds, c.count, selected, sound_chosen, &c);       /* stock alarm_add_ringtone / sound */
	page_sound_more("Select", sound_added);
}
/* Label */
static void label_save(page_t *p)
{
	struct editor *e = p->ctx;
	lv_obj_t *field = lv_group_get_focused(p->group);
	const char *text = field ? lv_textarea_get_text(field) : "";
	size_t n = strlen(text);
	if (n >= sizeof e->draft.label) {                        /* cut at a character, never inside one */
		n = sizeof e->draft.label - 1;
		while (n && ((unsigned char)text[n] & 0xC0) == 0x80) n--;
	}
	memcpy(e->draft.label, text, n); e->draft.label[n] = 0;
	alarm_text_clean(e->draft.label);
	page_pop();
}
static void label_ready(lv_event_t *event) { label_save(lv_event_get_user_data(event)); }
static bool label_key(page_t *p, int code) { if (code != K_OK) return false; label_save(p); return true; }
static void label_open(struct editor *e)
{
	page_t *p = page_push("Label");                                               /* stock label */
	if (!p) return;
	p->ctx = e; p->on_key = label_key;
	lv_obj_t *field = page_textarea(p, p->root, "Label", false, false, true);
	lv_textarea_set_max_length(field, 20);
	lv_textarea_set_text(field, e->draft.label);
	lv_obj_add_event_cb(field, label_ready, LV_EVENT_READY, p);
	page_set_softkeys(p, "", "Save", "Back");
}
enum { ROW_TIME, ROW_REPEAT, ROW_SOUND, ROW_VIBRATE, ROW_LABEL };
static void editor_row(lv_event_t *event)
{
	page_t *p = page_top();
	struct editor *e = p ? p->ctx : NULL;
	if (!e || p->on_left != editor_save) return;
	switch ((int)(intptr_t)lv_event_get_user_data(event)) {
	case ROW_TIME: time_open(e); break;
	case ROW_REPEAT: repeat_open(e); break;
	case ROW_SOUND: sound_open(e); break;
	case ROW_VIBRATE: e->draft.vibrate = !e->draft.vibrate; editor_summaries(p); break;
	case ROW_LABEL: label_open(e); break;
	}
}
static void editor_open(unsigned id)
{
	if (unavailable) { shell_toast("Alarms unavailable"); return; }
	struct alarm *existing = id ? alarm_find(&alarms, id) : NULL;
	if (id && !existing) return;
	struct editor *e = calloc(1, sizeof *e);
	if (!e) { shell_toast("Memory unavailable"); return; }
	e->id = id;
	if (existing) e->draft = *existing;
	else {                                                                        /* stock: now, vibrate on */
		struct alarm_when w = alarm_when_of(now());
		e->draft.hour = w.hour; e->draft.minute = w.minute; e->draft.vibrate = true;
		snprintf(e->draft.sound, sizeof e->draft.sound, "/usr/share/flip/ringtones/1.wav");
	}
	page_t *p = page_push(id ? "Edit alarm" : "New alarm");                     /* stock alarm_add_new_alarm */
	if (!p) { free(e); return; }
	p->ctx = e; p->on_destroy = editor_destroyed; p->on_left = editor_save; p->on_show = editor_summaries;
	lv_obj_t *list = page_list(p);
	static const char *const titles[] = {"Time", "Repeat", "Sound", "Vibrate", "Label"};
	lv_obj_t **values[] = {&e->time, &e->repeat, &e->sound, NULL, &e->label};
	for (int r = ROW_TIME; r <= ROW_LABEL; r++) {
		lv_obj_t *text, *sub, *toggle = NULL;
		lv_obj_t *row = page_setting_row(p, list, "", titles[r], r == ROW_VIBRATE, &text, &sub, &toggle);
		if (values[r]) *values[r] = sub; else { e->vibrate = toggle; lv_obj_add_flag(sub, LV_OBJ_FLAG_HIDDEN); }
		page_add_focusable(p, row);
		lv_obj_add_event_cb(row, editor_row, LV_EVENT_CLICKED, (void *)(intptr_t)r);
	}
	editor_summaries(p);
	page_set_softkeys(p, "Save", "Change", "Back");   /* softkey-lint: ok OK opens the focused row (stock AlarmAddActivity: Select on the centre, Save on a softkey) */
}

/* ------------------------------------------------------------------------------------------------ settings */
static void setting_changed(lv_event_t *event, const char *name, const int *values, unsigned count, int current)
{
	lv_obj_t *dropdown = lv_event_get_target(event);
	unsigned index = lv_dropdown_get_selected(dropdown);
	if (index >= count || !settings_write_int(name, values[index]))
		for (unsigned i = 0; i < count; i++) if (values[i] == current) lv_dropdown_set_selected(dropdown, i);
}
static void silence_changed(lv_event_t *event) { setting_changed(event, "alarm_silence", SILENCES, 6, silence_minutes()); arm(); }
static void snooze_changed(lv_event_t *event) { setting_changed(event, "alarm_snooze", SNOOZES, 4, snooze_minutes()); }
static void keys_changed(lv_event_t *event) { setting_changed(event, "alarm_volume_keys", KEYS, 3, volume_keys()); }
static int timer_tones[TONES_MAX + 1]; static unsigned timer_tone_count;       /* 0: Silent */
static const int SWITCH[] = {0, 1};
static void tone_changed(lv_event_t *event) { setting_changed(event, "timer_sound", timer_tones, timer_tone_count, tone_choice()); }
static void vibrate_changed(lv_event_t *event) { setting_changed(event, "timer_vibrate", SWITCH, 2, timer_vibrate()); }
static unsigned index_of(const int *values, unsigned count, int value)
{
	for (unsigned i = 0; i < count; i++) if (values[i] == value) return i;
	return 0;
}
static void settings_page(void)
{
	page_t *p = page_push("Settings");
	if (!p) return;
	page_controls(p, true);
	page_choice_row(p, "Silence after", "1 minute\n5 minutes\n10 minutes\n15 minutes\n20 minutes\n25 minutes",
			index_of(SILENCES, 6, silence_minutes()), silence_changed);           /* stock auto_silence */
	page_choice_row(p, "Snooze length", "5 minutes\n10 minutes\n15 minutes\n20 minutes",
			index_of(SNOOZES, 4, snooze_minutes()), snooze_changed);              /* stock settings_snooze */
	page_choice_row(p, "Volume buttons", "Silence\nSnooze\nStop", (unsigned)volume_keys(), keys_changed);
	struct page_sound rows[TONES_MAX + 1];
	char tones[(TONES_MAX + 1) * TONE_NAME] = "Silent";                          /* stock TIMER: Sound, Vibrate */
	timer_tone_count = tone_rows(rows, timer_tones, 1, 1, false);
	for (unsigned i = 1; i < timer_tone_count; i++) snprintf(tones + strlen(tones), sizeof tones - strlen(tones), "\n%s", rows[i].name);
	page_choice_row(p, "Timer sound", tones, index_of(timer_tones, timer_tone_count, tone_choice()), tone_changed);
	page_choice_row(p, "Timer vibrate", "Off\nOn", timer_vibrate(), vibrate_changed);
	page_set_softkeys(p, "", "", "Back");
}

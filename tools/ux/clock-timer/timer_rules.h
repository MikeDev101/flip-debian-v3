/* Clock's Timer and Stopwatch: their states, store and words, without LVGL or I/O (host-tested).
 *
 * Modelled on the stock clock (FPDeskClock: AOSP DeskClock's Timer and Stopwatch with TCL's soft keys; README):
 * a running timer or stopwatch is an instant on the boot clock (counts suspend; a wall-clock change does not move
 * it) and the same instant on the wall clock. In the same boot the boot clock decides; after a restart of the phone
 * the wall clock does (AOSP Timer/Stopwatch.updateAfterReboot), and a wall clock that went back counts as no time.
 * Times are milliseconds. Nothing here reads a clock or the disk: the caller passes `now`.
 */
#ifndef FLIP_TIMER_RULES_H
#define FLIP_TIMER_RULES_H
#include <stdbool.h>
#include <stddef.h>

#define TIMER_MAX_MS ((99LL * 3600 + 59 * 60 + 59) * 1000)    /* stock NewTimerSetupView: 99:59:59 */
#define STOPWATCH_LAPS 98                                       /* AOSP Stopwatch: canAddMoreLaps */
#define TIMER_BOOT_ID 40

struct timer_now { long long boot_ms, wall_ms; const char *boot; };   /* CLOCK_BOOTTIME, CLOCK_REALTIME, boot_id */

/* An instant kept across restarts: the boot clock with its boot, and the wall clock. */
struct timer_mark { long long boot_ms, wall_ms; char boot[TIMER_BOOT_ID]; };

enum timer_phase { TIMER_IDLE, TIMER_RUNNING, TIMER_PAUSED, TIMER_EXPIRED };
struct timer {
	enum timer_phase phase;
	long long length_ms;              /* what was set: Reset and Stop come back to it */
	long long left_ms;                /* IDLE, PAUSED: what is left; RUNNING, EXPIRED: what was left at `since` */
	struct timer_mark since;          /* RUNNING, EXPIRED: when it (re)started */
};

enum stopwatch_phase { STOPWATCH_RESET, STOPWATCH_RUNNING, STOPWATCH_PAUSED };
struct stopwatch {
	enum stopwatch_phase phase;
	long long kept_ms;                /* the time before `since` */
	struct timer_mark since;          /* RUNNING: when it (re)started */
	unsigned laps;
	long long lap_ms[STOPWATCH_LAPS]; /* the total time at each lap, in order */
};

/* Milliseconds from MARK to NOW: the boot clock in the same boot, else the wall clock (0 if it went back). */
long long timer_since(const struct timer_mark *mark, const struct timer_now *now);
struct timer_mark timer_mark_of(const struct timer_now *now);

/* Timer. set: IDLE only, 1 ms .. TIMER_MAX_MS. start: IDLE or PAUSED with time left. pause: RUNNING. reset: back to
 * IDLE with its length (from any phase). Each returns false and changes nothing when it does not apply. */
bool timer_set(struct timer *t, long long length_ms);
bool timer_start(struct timer *t, const struct timer_now *now);
bool timer_pause(struct timer *t, const struct timer_now *now);
void timer_reset(struct timer *t);
long long timer_left(const struct timer *t, const struct timer_now *now);     /* <= 0 once it has run out */
/* RUNNING and run out: EXPIRED (true once, when it happens). Stock: the timer then rings until Stop (= reset). */
bool timer_check(struct timer *t, const struct timer_now *now);
/* RUNNING: the boot-clock instant it runs out; else -1. */
long long timer_deadline(const struct timer *t, const struct timer_now *now);

/* Stopwatch. start: RESET or PAUSED. pause, lap: RUNNING (lap: up to STOPWATCH_LAPS). reset: PAUSED. */
bool stopwatch_start(struct stopwatch *s, const struct timer_now *now);
bool stopwatch_pause(struct stopwatch *s, const struct timer_now *now);
bool stopwatch_lap(struct stopwatch *s, const struct timer_now *now);
bool stopwatch_reset(struct stopwatch *s);
long long stopwatch_total(const struct stopwatch *s, const struct timer_now *now);

/* Words. Timer: "H:MM:SS" (stock hours_minutes_seconds), minutes and seconds alone under an hour ("4:59"), a time
 * left rounded up to the second (a timer shows 0:01 until it ends). Setting: the digits typed, "00h 05m 00s".
 * Stopwatch: "MM:SS.T" with tenths, "H:MM:SS.T" from an hour on. */
void timer_text(long long ms, char *out, size_t size);
void timer_digits_text(const char *digits, char *out, size_t size);
long long timer_digits_ms(const char *digits);                 /* up to 6 digits hhmmss, typed from the right */
void timer_ms_digits(long long ms, char *out, size_t size);    /* the six digits of a length: 5 minutes "000500" */
void stopwatch_text(long long ms, char *out, size_t size);

/* Store: one line each, "timer 1 PHASE LENGTH LEFT BOOT_MS WALL_MS BOOT" and
 * "stopwatch 1 PHASE KEPT BOOT_MS WALL_MS BOOT LAPS L1,L2,..."; parse refuses anything else (false, unchanged). */
size_t timer_format(const struct timer *t, char *out, size_t size);
bool timer_parse(struct timer *t, const char *text);
size_t stopwatch_format(const struct stopwatch *s, char *out, size_t size);
bool stopwatch_parse(struct stopwatch *s, const char *text);
#endif

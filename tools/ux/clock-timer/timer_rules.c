/* Clock's Timer and Stopwatch rules (timer_rules.h). */
#include "timer_rules.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct timer_mark timer_mark_of(const struct timer_now *now)
{
	struct timer_mark m = {.boot_ms = now->boot_ms, .wall_ms = now->wall_ms};
	snprintf(m.boot, sizeof m.boot, "%s", now->boot ? now->boot : "");
	return m;
}

long long timer_since(const struct timer_mark *mark, const struct timer_now *now)
{
	long long gone;
	if (mark->boot[0] && now->boot && !strcmp(mark->boot, now->boot)) gone = now->boot_ms - mark->boot_ms;
	else gone = now->wall_ms - mark->wall_ms;                 /* another boot: the wall clock (AOSP updateAfterReboot) */
	return gone > 0 ? gone : 0;
}

/* ---------------------------------------------------------------------------------------------------- timer */
bool timer_set(struct timer *t, long long length_ms)
{
	if (t->phase != TIMER_IDLE || length_ms <= 0 || length_ms > TIMER_MAX_MS) return false;
	t->length_ms = t->left_ms = length_ms;
	return true;
}
bool timer_start(struct timer *t, const struct timer_now *now)
{
	if ((t->phase != TIMER_IDLE && t->phase != TIMER_PAUSED) || t->left_ms <= 0) return false;
	t->phase = TIMER_RUNNING;
	t->since = timer_mark_of(now);
	return true;
}
long long timer_left(const struct timer *t, const struct timer_now *now)
{
	if (t->phase != TIMER_RUNNING && t->phase != TIMER_EXPIRED) return t->left_ms;
	return t->left_ms - timer_since(&t->since, now);
}
bool timer_pause(struct timer *t, const struct timer_now *now)
{
	if (t->phase != TIMER_RUNNING) return false;
	long long left = timer_left(t, now);
	if (left <= 0) return false;                              /* run out: it rings instead (timer_check) */
	t->left_ms = left;
	t->phase = TIMER_PAUSED;
	t->since = (struct timer_mark){0};
	return true;
}
void timer_reset(struct timer *t)
{
	t->phase = TIMER_IDLE;
	t->left_ms = t->length_ms;
	t->since = (struct timer_mark){0};
}
bool timer_check(struct timer *t, const struct timer_now *now)
{
	if (t->phase != TIMER_RUNNING || timer_left(t, now) > 0) return false;
	t->phase = TIMER_EXPIRED;
	return true;
}
long long timer_deadline(const struct timer *t, const struct timer_now *now)
{
	if (t->phase != TIMER_RUNNING) return -1;
	long long left = timer_left(t, now);
	return now->boot_ms + (left > 0 ? left : 0);
}

/* ------------------------------------------------------------------------------------------------ stopwatch */
long long stopwatch_total(const struct stopwatch *s, const struct timer_now *now)
{
	return s->kept_ms + (s->phase == STOPWATCH_RUNNING ? timer_since(&s->since, now) : 0);
}
bool stopwatch_start(struct stopwatch *s, const struct timer_now *now)
{
	if (s->phase == STOPWATCH_RUNNING) return false;
	s->phase = STOPWATCH_RUNNING;
	s->since = timer_mark_of(now);
	return true;
}
bool stopwatch_pause(struct stopwatch *s, const struct timer_now *now)
{
	if (s->phase != STOPWATCH_RUNNING) return false;
	s->kept_ms = stopwatch_total(s, now);
	s->phase = STOPWATCH_PAUSED;
	s->since = (struct timer_mark){0};
	return true;
}
bool stopwatch_lap(struct stopwatch *s, const struct timer_now *now)
{
	if (s->phase != STOPWATCH_RUNNING || s->laps >= STOPWATCH_LAPS) return false;
	s->lap_ms[s->laps++] = stopwatch_total(s, now);
	return true;
}
bool stopwatch_reset(struct stopwatch *s)
{
	if (s->phase != STOPWATCH_PAUSED) return false;
	*s = (struct stopwatch){0};
	return true;
}

/* -------------------------------------------------------------------------------------------------- words */
/* S seconds as H:MM:SS from an hour on, else M:SS (MM:SS with PAD); TENTH >= 0 adds ".T" */
static void clock_words(long long s, bool pad, int tenth, char *out, size_t size)
{
	char tail[4] = "";
	if (tenth >= 0) snprintf(tail, sizeof tail, ".%d", tenth % 10);
	if (s >= 3600) snprintf(out, size, "%lld:%02lld:%02lld%s", s / 3600, s / 60 % 60, s % 60, tail);
	else if (pad) snprintf(out, size, "%02lld:%02lld%s", s / 60, s % 60, tail);
	else snprintf(out, size, "%lld:%02lld%s", s / 60, s % 60, tail);
}
void timer_text(long long ms, char *out, size_t size)
{
	clock_words(ms > 0 ? (ms + 999) / 1000 : 0, false, -1, out, size);      /* up: 0:01 until it is over */
}
static void digits_fields(const char *digits, int field[3])
{
	char six[7] = "000000";
	size_t n = strlen(digits);
	if (n > 6) n = 6;
	memcpy(six + 6 - n, digits + strlen(digits) - n, n);      /* typed from the right, as stock's setup view */
	for (int i = 0; i < 3; i++) field[i] = (six[2 * i] - '0') * 10 + (six[2 * i + 1] - '0');
}
void timer_digits_text(const char *digits, char *out, size_t size)
{
	int f[3];
	digits_fields(digits, f);
	snprintf(out, size, "%02dh %02dm %02ds", f[0], f[1], f[2]);
}
long long timer_digits_ms(const char *digits)
{
	for (const char *c = digits; *c; c++) if (*c < '0' || *c > '9') return 0;
	int f[3];
	digits_fields(digits, f);
	return ((long long)f[0] * 3600 + (long long)f[1] * 60 + f[2]) * 1000;   /* 90 seconds typed as 90 is 1:30 */
}
void timer_ms_digits(long long ms, char *out, size_t size)
{
	long long s = ms > 0 ? (ms > TIMER_MAX_MS ? TIMER_MAX_MS : ms) / 1000 : 0;
	snprintf(out, size, "%02lld%02lld%02lld", s / 3600, s / 60 % 60, s % 60);
}
void stopwatch_text(long long ms, char *out, size_t size)
{
	long long t = ms > 0 ? ms / 100 : 0;                      /* tenths, down: it never shows time not yet passed */
	clock_words(t / 10, true, (int)(t % 10), out, size);
}

/* -------------------------------------------------------------------------------------------------- store */
static bool boot_word(const char *word)
{
	if (!*word || !strcmp(word, "-") || strlen(word) >= TIMER_BOOT_ID) return false;   /* "-": none */
	for (const char *c = word; *c; c++) if (!(*c == '-' || (*c >= '0' && *c <= '9') || (*c >= 'a' && *c <= 'f'))) return false;
	return true;
}
static const char *mark_boot(const struct timer_mark *m) { return m->boot[0] ? m->boot : "-"; }
static struct timer_mark mark_read(long long boot_ms, long long wall_ms, const char *boot)   /* boot: a boot_word */
{
	struct timer_mark m = {.boot_ms = boot_ms, .wall_ms = wall_ms};
	memcpy(m.boot, boot, strlen(boot) + 1);
	return m;
}
size_t timer_format(const struct timer *t, char *out, size_t size)
{
	int n = snprintf(out, size, "timer 1 %d %lld %lld %lld %lld %s\n", (int)t->phase, t->length_ms, t->left_ms,
			 t->since.boot_ms, t->since.wall_ms, mark_boot(&t->since));
	return n < 0 ? size : (size_t)n;
}
bool timer_parse(struct timer *t, const char *text)
{
	int phase, used = -1; long long length, left, boot_ms, wall_ms; char boot[TIMER_BOOT_ID + 1];
	if (sscanf(text, "timer 1 %d %lld %lld %lld %lld %40s%n", &phase, &length, &left, &boot_ms, &wall_ms, boot, &used) != 6 ||
	    used < 0 || (text[used] && strcmp(text + used, "\n")))
		return false;
	bool running = phase == TIMER_RUNNING || phase == TIMER_EXPIRED;
	if (phase < TIMER_IDLE || phase > TIMER_EXPIRED || length < 0 || length > TIMER_MAX_MS || left < 0 || left > length ||
	    (running && (!boot_word(boot) || wall_ms <= 0)) || (!running && strcmp(boot, "-")))
		return false;
	*t = (struct timer){.phase = phase, .length_ms = length, .left_ms = left};
	if (running) t->since = mark_read(boot_ms, wall_ms, boot);
	return true;
}
size_t stopwatch_format(const struct stopwatch *s, char *out, size_t size)
{
	size_t at = 0;
	int n = snprintf(out, size, "stopwatch 1 %d %lld %lld %lld %s %u ", (int)s->phase, s->kept_ms, s->since.boot_ms,
			 s->since.wall_ms, mark_boot(&s->since), s->laps);
	if (n < 0) return size;
	at = (size_t)n;
	for (unsigned i = 0; i < s->laps; i++) {
		n = snprintf(at < size ? out + at : NULL, at < size ? size - at : 0, "%s%lld", i ? "," : "", s->lap_ms[i]);
		if (n < 0) return size;
		at += (size_t)n;
	}
	n = snprintf(at < size ? out + at : NULL, at < size ? size - at : 0, "%s\n", s->laps ? "" : "-");
	return n < 0 ? size : at + (size_t)n;
}
bool stopwatch_parse(struct stopwatch *s, const char *text)
{
	int phase, used = -1; long long kept, boot_ms, wall_ms; char boot[TIMER_BOOT_ID + 1]; unsigned laps;
	if (sscanf(text, "stopwatch 1 %d %lld %lld %lld %40s %u %n", &phase, &kept, &boot_ms, &wall_ms, boot, &laps, &used) != 6 ||
	    used < 0)
		return false;
	bool running = phase == STOPWATCH_RUNNING;
	if (phase < STOPWATCH_RESET || phase > STOPWATCH_PAUSED || kept < 0 || laps > STOPWATCH_LAPS ||
	    (running && (!boot_word(boot) || wall_ms <= 0)) || (!running && strcmp(boot, "-")) ||
	    (phase == STOPWATCH_RESET && (kept || laps)))
		return false;
	struct stopwatch read = {.phase = phase, .kept_ms = kept, .laps = laps};
	const char *p = text + used;
	if (!laps) { if (strcmp(p, "-\n") && strcmp(p, "-")) return false; }
	else for (unsigned i = 0; i < laps; i++) {
		char *end;
		long long lap = strtoll(p, &end, 10);
		if (end == p || lap < 0 || (i && lap < read.lap_ms[i - 1])) return false;
		read.lap_ms[i] = lap;
		p = end;
		if (i + 1 < laps) { if (*p != ',') return false; p++; }
	}
	if (laps && strcmp(p, "\n") && *p) return false;
	if (running) read.since = mark_read(boot_ms, wall_ms, boot);
	*s = read;
	return true;
}

/* Host tests of timer_rules.c: the timer's and the stopwatch's phases and what each refuses; suspend counted; a
 * wall-clock change that does not move them; a restart of the phone (wall clock, a clock that went back); expiry
 * once; laps; the words; the store and what it refuses.
 *   cc -O2 -Wall -Wextra -Werror -o t test_timer_rules.c timer_rules.c && ./t      exit status = failures */
#include "timer_rules.h"
#include <stdio.h>
#include <string.h>

static int failures, checks;
#define CHECK(c) do { checks++; if (!(c)) { failures++; fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #c); } } while (0)
#define EQ(a, b) do { long long x_ = (long long)(a), y_ = (long long)(b); checks++; if (x_ != y_) { failures++; \
	fprintf(stderr, "%s:%d: %s == %lld, expected %lld\n", __FILE__, __LINE__, #a, x_, y_); } } while (0)
#define STR(a, b) do { checks++; if (strcmp((a), (b))) { failures++; fprintf(stderr, "%s:%d: \"%s\", expected \"%s\"\n", \
	__FILE__, __LINE__, (a), (b)); } } while (0)

#define BOOT_A "0f1e2d3c-aaaa-4bbb-8ccc-000000000001"
#define BOOT_B "0f1e2d3c-aaaa-4bbb-8ccc-000000000002"
static struct timer_now at(long long boot_ms, long long wall_ms, const char *boot)
{
	return (struct timer_now){boot_ms, wall_ms, boot};
}
static const long long WALL = 1795000000000LL;            /* 2026-11-18, ms */

static void timer_phases(void)
{
	struct timer t = {0};
	struct timer_now n = at(1000, WALL, BOOT_A);
	CHECK(!timer_start(&t, &n));                            /* nothing set */
	CHECK(!timer_set(&t, 0)); CHECK(!timer_set(&t, -5)); CHECK(!timer_set(&t, TIMER_MAX_MS + 1));
	CHECK(timer_set(&t, 5 * 60000));
	EQ(timer_left(&t, &n), 300000);
	CHECK(timer_start(&t, &n)); EQ(t.phase, TIMER_RUNNING);
	CHECK(!timer_set(&t, 1000));                            /* not while running */
	CHECK(!timer_start(&t, &n));
	n = at(61000, WALL + 60000, BOOT_A);
	EQ(timer_left(&t, &n), 240000);
	EQ(timer_deadline(&t, &n), 61000 + 240000);
	CHECK(timer_pause(&t, &n)); EQ(t.phase, TIMER_PAUSED); EQ(t.left_ms, 240000);
	EQ(timer_deadline(&t, &n), -1);
	n = at(9000000, WALL + 9000000, BOOT_A);                /* paused: time does not pass */
	EQ(timer_left(&t, &n), 240000);
	CHECK(!timer_pause(&t, &n)); CHECK(!timer_check(&t, &n));
	CHECK(timer_start(&t, &n));                             /* resume */
	n = at(9000000 + 239000, WALL, BOOT_A);                 /* the wall clock went back: no matter in this boot */
	EQ(timer_left(&t, &n), 1000);
	CHECK(!timer_check(&t, &n));
	n.boot_ms += 1000;
	CHECK(timer_check(&t, &n)); EQ(t.phase, TIMER_EXPIRED);
	CHECK(!timer_check(&t, &n));                            /* once */
	CHECK(!timer_pause(&t, &n)); CHECK(!timer_start(&t, &n));
	EQ(timer_deadline(&t, &n), -1);
	timer_reset(&t);                                        /* Stop: back to what was set */
	EQ(t.phase, TIMER_IDLE); EQ(timer_left(&t, &n), 300000);
	CHECK(timer_set(&t, 1000)); EQ(t.length_ms, 1000);
	/* a pause at the moment it runs out does not leave a paused timer with nothing left */
	CHECK(timer_start(&t, &n)); n.boot_ms += 1000;
	CHECK(!timer_pause(&t, &n)); EQ(t.phase, TIMER_RUNNING);
	CHECK(timer_check(&t, &n));
}

static void timer_suspend_and_reboot(void)
{
	struct timer t = {0};
	struct timer_now n = at(5000, WALL, BOOT_A);
	timer_set(&t, 3600000); timer_start(&t, &n);
	n = at(5000 + 1800000, WALL + 1800000, BOOT_A);         /* half an hour asleep: the boot clock counts it */
	EQ(timer_left(&t, &n), 1800000);
	n = at(20000, WALL + 1800000 + 60000, BOOT_B);          /* restarted: the wall clock decides */
	EQ(timer_left(&t, &n), 3600000 - 1860000);
	n = at(20000, WALL - 5000, BOOT_B);                     /* restarted with a clock that went back: no time */
	EQ(timer_left(&t, &n), 3600000);
	n = at(20000, WALL + 7200000, BOOT_B);                  /* ran out while off: it rings when asked */
	CHECK(timer_check(&t, &n));
}

static void stopwatch_phases(void)
{
	struct stopwatch s = {0};
	struct timer_now n = at(1000, WALL, BOOT_A);
	CHECK(!stopwatch_pause(&s, &n)); CHECK(!stopwatch_lap(&s, &n)); CHECK(!stopwatch_reset(&s));
	CHECK(stopwatch_start(&s, &n)); CHECK(!stopwatch_start(&s, &n)); CHECK(!stopwatch_reset(&s));
	n.boot_ms += 12345;
	EQ(stopwatch_total(&s, &n), 12345);
	CHECK(stopwatch_lap(&s, &n)); EQ(s.laps, 1); EQ(s.lap_ms[0], 12345);
	n.boot_ms += 1000;
	CHECK(stopwatch_pause(&s, &n)); EQ(stopwatch_total(&s, &n), 13345);
	CHECK(!stopwatch_lap(&s, &n));
	n.boot_ms += 50000;
	EQ(stopwatch_total(&s, &n), 13345);
	CHECK(stopwatch_start(&s, &n)); n.boot_ms += 655;
	EQ(stopwatch_total(&s, &n), 14000);
	n = at(10, WALL + 3600000, BOOT_B);                     /* restarted: the wall clock since the last start */
	EQ(stopwatch_total(&s, &n), 13345 + 3600000);
	for (unsigned i = 1; i < STOPWATCH_LAPS; i++) CHECK(stopwatch_lap(&s, &n));
	EQ(s.laps, STOPWATCH_LAPS); CHECK(!stopwatch_lap(&s, &n));
	CHECK(stopwatch_pause(&s, &n)); CHECK(stopwatch_reset(&s));
	EQ(s.phase, STOPWATCH_RESET); EQ(s.laps, 0); EQ(stopwatch_total(&s, &n), 0);
}

static void words(void)
{
	char b[40];
	timer_text(300000, b, sizeof b); STR(b, "5:00");
	timer_text(299001, b, sizeof b); STR(b, "5:00");        /* rounded up */
	timer_text(299000, b, sizeof b); STR(b, "4:59");
	timer_text(1, b, sizeof b); STR(b, "0:01");
	timer_text(0, b, sizeof b); STR(b, "0:00");
	timer_text(-4000, b, sizeof b); STR(b, "0:00");
	timer_text(3600000, b, sizeof b); STR(b, "1:00:00");
	timer_text(TIMER_MAX_MS, b, sizeof b); STR(b, "99:59:59");
	timer_digits_text("", b, sizeof b); STR(b, "00h 00m 00s");
	timer_digits_text("5", b, sizeof b); STR(b, "00h 00m 05s");
	timer_digits_text("500", b, sizeof b); STR(b, "00h 05m 00s");
	timer_digits_text("1234567", b, sizeof b); STR(b, "23h 45m 67s");   /* the last six typed */
	EQ(timer_digits_ms("500"), 300000);
	EQ(timer_digits_ms("90"), 90000);
	EQ(timer_digits_ms("995959"), TIMER_MAX_MS);
	EQ(timer_digits_ms("12a"), 0);
	EQ(timer_digits_ms(""), 0);
	timer_ms_digits(300000, b, sizeof b); STR(b, "000500");
	timer_ms_digits(TIMER_MAX_MS, b, sizeof b); STR(b, "995959");
	timer_ms_digits(0, b, sizeof b); STR(b, "000000");
	EQ(timer_digits_ms("000500"), 300000);                  /* the round trip */
	stopwatch_text(0, b, sizeof b); STR(b, "00:00.0");
	stopwatch_text(12399, b, sizeof b); STR(b, "00:12.3");  /* down */
	stopwatch_text(61000, b, sizeof b); STR(b, "01:01.0");
	stopwatch_text(3600000 + 61500, b, sizeof b); STR(b, "1:01:01.5");
}

static void store(void)
{
	char text[4096];
	struct timer t = {0}, u;
	struct timer_now n = at(77, WALL, BOOT_A);
	timer_set(&t, 90000);
	timer_format(&t, text, sizeof text); STR(text, "timer 1 0 90000 90000 0 0 -\n");
	CHECK(timer_parse(&u, text)); CHECK(!memcmp(&u, &t, sizeof t));
	timer_start(&t, &n);
	timer_format(&t, text, sizeof text);
	STR(text, "timer 1 1 90000 90000 77 1795000000000 " BOOT_A "\n");
	CHECK(timer_parse(&u, text)); EQ(u.phase, TIMER_RUNNING); STR(u.since.boot, BOOT_A); EQ(u.since.wall_ms, WALL);
	EQ(timer_left(&u, &n), 90000);
	const char *bad[] = {"", "timer 2 0 1 1 0 0 -\n", "timer 1 7 1 1 0 0 -\n", "timer 1 0 1 2 0 0 -\n",
			     "timer 1 1 10 10 5 0 " BOOT_A "\n", "timer 1 1 10 10 5 9 -\n", "timer 1 1 10 10 5 9 x/y\n",
			     "timer 1 0 1 1 0 0 " BOOT_A "\n", "timer 1 0 1 1 0 0 - extra\n", "timer 1 0 -1 0 0 0 -\n",
			     "timer 1 0 360000000 1 0 0 -\n"};
	for (size_t i = 0; i < sizeof bad / sizeof *bad; i++) {
		u = t;
		CHECK(!timer_parse(&u, bad[i])); CHECK(!memcmp(&u, &t, sizeof t));
	}

	struct stopwatch s = {0}, r;
	stopwatch_format(&s, text, sizeof text); STR(text, "stopwatch 1 0 0 0 0 - 0 -\n");
	CHECK(stopwatch_parse(&r, text)); CHECK(!memcmp(&r, &s, sizeof s));
	stopwatch_start(&s, &n); n.boot_ms += 1500; stopwatch_lap(&s, &n); n.boot_ms += 500; stopwatch_lap(&s, &n);
	stopwatch_format(&s, text, sizeof text);
	STR(text, "stopwatch 1 1 0 77 1795000000000 " BOOT_A " 2 1500,2000\n");
	CHECK(stopwatch_parse(&r, text)); CHECK(!memcmp(&r, &s, sizeof s));
	stopwatch_pause(&s, &n);
	stopwatch_format(&s, text, sizeof text); STR(text, "stopwatch 1 2 2000 0 0 - 2 1500,2000\n");
	CHECK(stopwatch_parse(&r, text)); CHECK(!memcmp(&r, &s, sizeof s));
	char small[16];                                         /* a short buffer: the length it needs, nothing overrun */
	CHECK(stopwatch_format(&s, small, sizeof small) >= sizeof small);
	const char *wrong[] = {"stopwatch 1 0 5 0 0 - 0 -\n", "stopwatch 1 2 9 0 0 - 2 5,4\n", "stopwatch 1 2 9 0 0 - 2 5\n",
			       "stopwatch 1 2 9 0 0 - 1 5,6\n", "stopwatch 1 2 9 0 0 - 99 -\n", "stopwatch 1 1 9 0 0 - 0 -\n",
			       "stopwatch 1 2 9 0 0 - 0 x\n", "stopwatch 1 2 9 0 0 - 1 -3\n"};
	for (size_t i = 0; i < sizeof wrong / sizeof *wrong; i++) {
		r = s;
		CHECK(!stopwatch_parse(&r, wrong[i])); CHECK(!memcmp(&r, &s, sizeof s));
	}
}

int main(void)
{
	timer_phases();
	timer_suspend_and_reboot();
	stopwatch_phases();
	words();
	store();
	printf("%d checks, %d failures\n", checks, failures);
	return failures;
}

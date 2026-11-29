/* Hardware-clock operation against a simulated RTC driver (nitz.c is compiled with ioctl replaced by fake_ioctl):
 * read first, write only when the time differs, verify by reading back, report every failure.
 * The manual set (Settings > Date & time) also runs against a simulated system clock (clock_settime and
 * clock_gettime replaced): the RTC is written and verified before the system clock, never after a failure.
 * make -C tools/telephony/nitz test */
#define _GNU_SOURCE
#include "nitz.h"
#include <errno.h>
#include <linux/rtc.h>
#include <stdarg.h>
#include <stdio.h>
#include <time.h>

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%s:%d: CHECK(%s)\n", __FILE__, __LINE__, #c); } } while (0)

static long long chip;                 /* the simulated RTC, seconds since the epoch */
static int reads, writes;
static enum { GOOD, READ_FAILS, WRITE_FAILS, CLAMPS, SECOND_READ_FAILS, SECOND_WRITE_FAILS } driver;
static long long system_clock;         /* the simulated system clock */
static int clock_refuses, clock_sets, rtc_writes_before_clock;

int fake_clock_settime(clockid_t id, const struct timespec *t)
{
	if (id != CLOCK_REALTIME) { errno = EINVAL; return -1; }
	rtc_writes_before_clock = writes;
	if (clock_refuses) { errno = EPERM; return -1; }
	clock_sets++; system_clock = (long long)t->tv_sec;
	return 0;
}
int fake_clock_gettime(clockid_t id, struct timespec *t)
{
	(void)id; t->tv_sec = (time_t)system_clock; t->tv_nsec = 0;
	return 0;
}

int fake_ioctl(int fd, unsigned long request, ...)
{
	(void)fd;
	va_list list; va_start(list, request); struct rtc_time *r = va_arg(list, struct rtc_time *); va_end(list);
	if (request == RTC_RD_TIME) {
		reads++;
		if (driver == READ_FAILS || (driver == SECOND_READ_FAILS && reads > 1)) { errno = EIO; return -1; }
		time_t t = (time_t)chip; struct tm tm; gmtime_r(&t, &tm);
		r->tm_year = tm.tm_year; r->tm_mon = tm.tm_mon; r->tm_mday = tm.tm_mday;
		r->tm_hour = tm.tm_hour; r->tm_min = tm.tm_min; r->tm_sec = tm.tm_sec;
		return 0;
	}
	if (request == RTC_SET_TIME) {
		writes++;
		if (driver == WRITE_FAILS || (driver == SECOND_WRITE_FAILS && writes > 1)) { errno = EACCES; return -1; }
		if (driver == CLAMPS) return 0;                          /* accepts the call, keeps its own time */
		struct tm tm = {.tm_year = r->tm_year, .tm_mon = r->tm_mon, .tm_mday = r->tm_mday,
				.tm_hour = r->tm_hour, .tm_min = r->tm_min, .tm_sec = r->tm_sec};
		chip = (long long)timegm(&tm);
		return 0;
	}
	errno = ENOTTY; return -1;
}

static int sync_with(int kind, long long before, long long utc)
{
	driver = kind; chip = before; reads = writes = 0; errno = 0;
	return nitz_rtc_sync("/dev/null", utc);                         /* any openable path: ioctl is simulated */
}

int main(void)
{
	const long long now = 1794859445, y2010 = 1262304000;
	CHECK(sync_with(GOOD, y2010, now) == 1 && chip == now && writes == 1 && reads == 2);       /* the handset case */
	CHECK(sync_with(GOOD, now, now) == 0 && writes == 0 && chip == now);                      /* already right: no write */
	CHECK(sync_with(GOOD, now + 2, now) == 0 && writes == 0 && chip == now + 2);              /* within the threshold */
	CHECK(sync_with(GOOD, now - 3, now) == 1 && chip == now);
	CHECK(sync_with(GOOD, now + 3600, now) == 1 && chip == now);                              /* RTC ahead is corrected too */
	CHECK(sync_with(GOOD, y2010, 1798761599 /* 2026-12-31 23:59:59 */) == 1 && chip == 1798761599);
	CHECK(sync_with(GOOD, y2010, 1835395200 /* 2028-02-29 */) == 1 && chip == 1835395200);    /* leap day round trip */
	CHECK(sync_with(READ_FAILS, y2010, now) == -1 && errno == EIO && writes == 0 && chip == y2010);   /* unreadable: never written blind */
	CHECK(sync_with(WRITE_FAILS, y2010, now) == -1 && errno == EACCES && chip == y2010);
	CHECK(sync_with(CLAMPS, y2010, now) == -1 && errno == ERANGE && writes == 1);              /* accepted but not kept */
	CHECK(sync_with(SECOND_READ_FAILS, y2010, now) == -1 && errno == EIO && writes == 1);      /* cannot be verified */
	CHECK(nitz_rtc_sync("/nonexistent/rtc", now) == -1 && errno == ENOENT);

	/* Manual set. */
	int rtc_state, clock_state;
	const long long wanted = 1795080600 /* 2026-11-19 09:30 UTC */, before = now;
#define MANUAL(kind, refuses, rtc) (driver = (kind), chip = y2010, system_clock = before, clock_refuses = (refuses), \
	reads = writes = clock_sets = 0, rtc_writes_before_clock = -1, errno = 0, \
	nitz_manual_set((rtc), wanted, &rtc_state, &clock_state))
	CHECK(MANUAL(GOOD, 0, "/dev/null") == 0 && rtc_state == 1 && clock_state == 1 && chip == wanted && system_clock == wanted);
	CHECK(rtc_writes_before_clock == 1);                                           /* RTC first, then the clock */
	chip = wanted; driver = GOOD; system_clock = before; clock_refuses = 0; writes = 0;
	CHECK(nitz_manual_set("/dev/null", wanted, &rtc_state, &clock_state) == 0 && rtc_state == 0 && writes == 0 &&
	      system_clock == wanted);                                                 /* RTC already right: clock only */
	CHECK(MANUAL(WRITE_FAILS, 0, "/dev/null") == -1 && errno == EACCES && rtc_state == -1 && clock_state == 0 &&
	      clock_sets == 0 && system_clock == before && chip == y2010);             /* failed write: nothing changed */
	CHECK(MANUAL(CLAMPS, 0, "/dev/null") == -1 && errno == ERANGE && clock_state == 0 && clock_sets == 0 &&
	      system_clock == before);                                                 /* readback mismatch: nothing set */
	CHECK(MANUAL(SECOND_READ_FAILS, 0, "/dev/null") == -1 && errno == EIO && clock_sets == 0 && system_clock == before);
	CHECK(MANUAL(READ_FAILS, 0, "/dev/null") == -1 && writes == 0 && clock_sets == 0 && system_clock == before);
	CHECK(MANUAL(GOOD, 0, "/nonexistent/rtc") == -1 && errno == ENOENT && clock_sets == 0 && system_clock == before);
	CHECK(MANUAL(GOOD, 1, "/dev/null") == -1 && errno == EPERM && clock_state == -1 && rtc_state == 2 &&
	      chip == before && writes == 2);                                          /* clock refused: RTC given back */
	CHECK(MANUAL(SECOND_WRITE_FAILS, 1, "/dev/null") == -1 && errno == EPERM && clock_state == -1 && rtc_state == -1 &&
	      chip == wanted);                                                         /* could not give it back: said */
	CHECK(MANUAL(GOOD, 0, NULL) == 0 && rtc_state == -2 && clock_state == 1 && system_clock == wanted && reads == 0);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}

#define _GNU_SOURCE
#include "nitz.h"
#include "mcc_iso.h"
#include "../../platform/settings/flip_read_setting.h"

#include <errno.h>
#include <fcntl.h>
#include <linux/rtc.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

const char *nitz_country(int mcc)
{
	for (size_t i = 0; i < sizeof mcc_iso / sizeof *mcc_iso; i++)
		if (mcc_iso[i].mcc == mcc) return mcc_iso[i].iso;
	return NULL;
}

static int zone_at(const char *zoneinfo, const char *zone, int64_t when, int *offset, int *is_dst)
{
	char spec[256];
	if (snprintf(spec, sizeof spec, "%s/%s", zoneinfo, zone) >= (int)sizeof spec || access(spec, R_OK)) return -1;
	memmove(spec + 1, spec, strlen(spec) + 1);
	spec[0] = ':';
	setenv("TZ", spec, 1);
	tzset();
	time_t t = (time_t)when;
	struct tm tm;
	if (!localtime_r(&t, &tm)) return -1;
	*offset = (int)tm.tm_gmtoff;
	*is_dst = tm.tm_isdst > 0;
	return 0;
}

/* Walk zone1970.tab: rows "CC[,CC...]\tcoords\tZone\tcomment", most populous first within a country. */
typedef int (*zone_fn)(const char *zone, void *arg);
static void each_zone(const char *zoneinfo, const char *iso, zone_fn fn, void *arg)
{
	char path[256], line[512], cc[3] = {0};
	if (iso && iso[0] && iso[1]) { cc[0] = iso[0] & ~0x20; cc[1] = iso[1] & ~0x20; }
	if (snprintf(path, sizeof path, "%s/zone1970.tab", zoneinfo) >= (int)sizeof path) return;
	FILE *f = fopen(path, "r");
	if (!f) return;
	while (fgets(line, sizeof line, f)) {
		if (line[0] == '#') continue;
		char *codes = line, *tab1 = strchr(line, '\t'), *tab2 = tab1 ? strchr(tab1 + 1, '\t') : NULL;
		if (!tab2) continue;
		*tab1 = 0;
		char *zone = tab2 + 1;
		zone[strcspn(zone, "\t\r\n")] = 0;
		if (!nitz_zone_name_ok(zone)) continue;
		int match = !cc[0];
		for (char *c = codes; !match && c[0] && c[1]; c += c[2] == ',' ? 3 : 2)
			if (c[0] == cc[0] && c[1] == cc[1]) match = 1;
		if (match && fn(zone, arg)) break;
	}
	fclose(f);
}

struct pick {
	const char *zoneinfo;
	int64_t when;
	int want_offset, want_dst;  /* want_dst -1 = any */
	int seen, differ, first_offset;
	const char *current;        /* zone in use, "" = none */
	int current_listed, current_fits;
	char first[64], match[64];
};

static int visit(const char *zone, void *arg)
{
	struct pick *p = arg;
	int offset, is_dst;
	if (zone_at(p->zoneinfo, zone, p->when, &offset, &is_dst)) return 0;
	if (!p->seen++) { snprintf(p->first, sizeof p->first, "%s", zone); p->first_offset = offset; }
	else if (offset != p->first_offset) p->differ = 1;
	int fits = offset == p->want_offset && (p->want_dst < 0 || is_dst == (p->want_dst > 0));
	if (!p->match[0] && fits) snprintf(p->match, sizeof p->match, "%s", zone);
	if (p->current[0] && !strcmp(zone, p->current)) { p->current_listed = 1; p->current_fits = fits; }
	return 0;
}

void nitz_decide(const nitz_data *nitz, const char *iso, const char *current, int64_t age_ms, int64_t now,
		 const char *zoneinfo, nitz_decision *out)
{
	memset(out, 0, sizeof *out);
	if (!current || !nitz_zone_name_ok(current)) current = "";
	char *saved = getenv("TZ");
	saved = saved ? strdup(saved) : NULL;
	int have_country = iso && iso[0], test_network = iso && !iso[0];
	if (nitz && age_ms >= 0) {
		out->have_time = 1;
		out->utc = nitz->utc + age_ms / 1000;
		now = out->utc;
	}
	struct pick p = {.zoneinfo = zoneinfo, .when = now, .want_offset = nitz ? nitz->offset : 1 << 30,
			 .want_dst = nitz ? nitz->dst : -1, .current = current};
	int offset, is_dst;
	if (nitz && nitz->zone[0] && !zone_at(zoneinfo, nitz->zone, now, &offset, &is_dst) && offset == nitz->offset) {
		snprintf(out->zone, sizeof out->zone, "%s", nitz->zone);        /* network named the zone */
	} else if (have_country) {
		each_zone(zoneinfo, iso, visit, &p);
		/* Stock "NITZ signal looks bogus": UTC, no DST, in a country that is not on UTC. */
		int bogus = nitz && nitz->offset == 0 && nitz->dst <= 0 && p.seen && !p.match[0];
		if (nitz && !bogus && p.match[0]) snprintf(out->zone, sizeof out->zone, "%s", p.current_fits ? current : p.match);
		else if (p.seen && !p.differ) snprintf(out->zone, sizeof out->zone, "%s", p.current_listed ? current : p.first); /* one offset */
		if (bogus) out->have_time = 0;
	} else if (nitz && test_network) {
		each_zone(zoneinfo, NULL, visit, &p);                             /* MCC 001: offset is all there is */
		if (p.match[0]) snprintf(out->zone, sizeof out->zone, "%s", p.current_fits ? current : p.match);
	}                                                                         /* country unknown: zone untouched */
	if (saved) { setenv("TZ", saved, 1); free(saved); } else unsetenv("TZ");
	tzset();
}

int nitz_rtc_due(int64_t rtc_utc, int64_t utc)
{
	int64_t diff = rtc_utc - utc;
	return diff > NITZ_CLOCK_THRESHOLD_S || diff < -NITZ_CLOCK_THRESHOLD_S;
}

static int rtc_read(int fd, int64_t *utc)
{
	struct rtc_time r;
	if (ioctl(fd, RTC_RD_TIME, &r)) return -1;
	struct tm tm = {.tm_year = r.tm_year, .tm_mon = r.tm_mon, .tm_mday = r.tm_mday,
			.tm_hour = r.tm_hour, .tm_min = r.tm_min, .tm_sec = r.tm_sec};
	*utc = (int64_t)timegm(&tm);
	return 0;
}

int nitz_rtc_sync(const char *device, int64_t utc)
{
	int fd = open(device, O_RDONLY | O_CLOEXEC), result = -1, saved;
	int64_t before, after;
	if (fd < 0) return -1;
	if (rtc_read(fd, &before)) goto done;
	if (!nitz_rtc_due(before, utc)) { result = 0; goto done; }
	time_t t = (time_t)utc;
	struct tm tm;
	if (!gmtime_r(&t, &tm)) { errno = EOVERFLOW; goto done; }
	struct rtc_time w = {.tm_year = tm.tm_year, .tm_mon = tm.tm_mon, .tm_mday = tm.tm_mday,
			     .tm_hour = tm.tm_hour, .tm_min = tm.tm_min, .tm_sec = tm.tm_sec};
	if (ioctl(fd, RTC_SET_TIME, &w)) goto done;
	/* A driver that accepts the call but keeps another time (range limits) is a failure, not a success. */
	if (rtc_read(fd, &after)) goto done;
	if (nitz_rtc_due(after, utc)) { errno = ERANGE; goto done; }
	result = 1;
done:
	saved = errno;
	close(fd);
	errno = saved;
	return result;
}

int nitz_switch(const char *root, const char *name)
{
	char path[300];
	if (snprintf(path, sizeof path, "%s/etc/flip/%s", root, name) >= (int)sizeof path) return 1;
	return flip_read_setting_int(path, 1) != 0;
}

int nitz_manual_parse(const char *text, struct tm *out)
{
	static const char shape[] = "dddd-dd-dd dd:dd:dd";
	static const int days[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
	if (!text || strlen(text) != sizeof shape - 1) return -1;
	for (size_t i = 0; shape[i]; i++)
		if (shape[i] == 'd' ? text[i] < '0' || text[i] > '9' : text[i] != shape[i]) return -1;
	int year = atoi(text), month = atoi(text + 5), day = atoi(text + 8);
	int hour = atoi(text + 11), minute = atoi(text + 14), second = atoi(text + 17);
	int leap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0;
	if (year < NITZ_MANUAL_MIN_YEAR || year > NITZ_MANUAL_MAX_YEAR || month < 1 || month > 12 || day < 1 ||
	    day > days[month - 1] + (month == 2 && leap) || hour > 23 || minute > 59 || second > 59) return -1;
	memset(out, 0, sizeof *out);
	out->tm_year = year - 1900; out->tm_mon = month - 1; out->tm_mday = day;
	out->tm_hour = hour; out->tm_min = minute; out->tm_sec = second; out->tm_isdst = -1;
	return 0;
}

int nitz_manual_set(const char *rtc, int64_t utc, int *rtc_state, int *clock_state)
{
	*clock_state = 0;
	*rtc_state = rtc ? nitz_rtc_sync(rtc, utc) : -2;
	if (*rtc_state == -1) return -1;                  /* nothing changed: the system clock is not touched */
	struct timespec t = {.tv_sec = (time_t)utc};
	if (!clock_settime(CLOCK_REALTIME, &t)) { *clock_state = 1; return 0; }
	int saved = errno;
	*clock_state = -1;
	if (*rtc_state == 1) {                            /* the RTC already has the new time: give it the old one back */
		struct timespec now;
		*rtc_state = !clock_gettime(CLOCK_REALTIME, &now) && nitz_rtc_sync(rtc, (int64_t)now.tv_sec) >= 0 ? 2 : -1;
	}
	errno = saved;
	return -1;
}

int nitz_record_write(const char *path, int64_t said_boot_ms, int mcc, const char *text)
{
	char temporary[320], line[128];
	if (text && !text[0]) text = NULL;
	int length = snprintf(line, sizeof line, "%lld %d %s\n", (long long)said_boot_ms, mcc, text ? text : "-");
	if (snprintf(temporary, sizeof temporary, "%s.new.%d", path, (int)getpid()) >= (int)sizeof temporary ||
	    length < 0 || length >= (int)sizeof line) { errno = ENAMETOOLONG; return -1; }
	int fd = open(temporary, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC | O_NOFOLLOW, 0644);
	if (fd < 0) return -1;
	errno = 0;
	int error = write(fd, line, (size_t)length) == length ? 0 : errno ? errno : EIO;
	if (close(fd) && !error) error = errno;
	if (!error && rename(temporary, path)) error = errno;
	if (error) { unlink(temporary); errno = error; return -1; }
	return 0;
}

int nitz_record_read(const char *path, int64_t *said_boot_ms, int *mcc, char *text, size_t size)
{
	char line[128], signal[80];
	long long said;
	FILE *f = fopen(path, "re");
	if (!f) return -1;
	int ok = fgets(line, sizeof line, f) && sscanf(line, "%lld %d %79s", &said, mcc, signal) == 3;
	fclose(f);
	if (!ok || *mcc < 0 || *mcc > 999 || strlen(signal) >= size) { errno = EINVAL; return -1; }
	*said_boot_ms = said;
	snprintf(text, size, "%s", strcmp(signal, "-") ? signal : "");
	return 0;
}

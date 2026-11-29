/* make -C tools/telephony/nitz test (uses the host tz database) */
#define _GNU_SOURCE
#include "nitz.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/stat.h>
#include <unistd.h>

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%s:%d: CHECK(%s)\n", __FILE__, __LINE__, #c); } } while (0)
#define ZI "/usr/share/zoneinfo"

static nitz_decision last;
static const char *zone_from(const char *text, const char *iso, const char *current)
{
	nitz_data n;
	if (text && nitz_parse(text, &n)) return "PARSE";
	nitz_decide(text ? &n : NULL, iso, current, 0, 1794859445 /* 2026-11-16 */, ZI, &last);
	return last.zone;
}
static const char *zone(const char *text, const char *iso) { return zone_from(text, iso, ""); }

int main(void)
{
	nitz_data n;
	CHECK(nitz_parse("26/11/16,20:04:05-20,0", &n) == 0 && n.utc == 1794859445 && n.offset == -18000 && n.dst == 0);
	CHECK(nitz_parse("26/07/01,12:00:00+08", &n) == 0 && n.offset == 7200 && n.dst == -1);
	CHECK(nitz_parse("26/07/01,12:00:00-16,1,America!Chicago", &n) == 0 && !strcmp(n.zone, "America/Chicago"));
	CHECK(nitz_parse("26/07/01,12:00:00-16,1,..!..!etc!passwd", &n) == 0 && !n.zone[0]);
	CHECK(nitz_parse("80/01/06,00:00:00+00,0", &n) == -1);       /* unset modem clock (1980) */
	CHECK(nitz_parse("24/12/31,23:59:59+00,0", &n) == -1);       /* before the firmware date */
	CHECK(nitz_parse("", &n) == -1 && nitz_parse("26/13/01,00:00:00+00", &n) == -1 &&
	      nitz_parse("26/11/16,20:04:05", &n) == -1 && nitz_parse("26/11/16,20:04:05+99", &n) == -1 &&
	      nitz_parse("26/11/16 20:04:05+00", &n) == -1 && nitz_parse(NULL, &n) == -1);
	CHECK(!strcmp(nitz_country(311), "us") && !strcmp(nitz_country(302), "ca") && !strcmp(nitz_country(234), "gb") &&
	      !nitz_country(1) && !nitz_country(0));

	/* country + NITZ */
	CHECK(!strcmp(zone("26/11/16,20:04:05-20,0", "us"), "America/New_York"));
	CHECK(!strcmp(zone("26/11/16,20:04:05-24,0", "us"), "America/Chicago"));
	CHECK(!strcmp(zone("26/11/16,20:04:05-32,0", "us"), "America/Los_Angeles"));
	CHECK(!strcmp(zone("26/07/01,12:00:00-28,1", "us"), "America/Los_Angeles")); /* summer PDT */
	CHECK(!strcmp(zone("26/07/01,12:00:00-28,0", "us"), "America/Phoenix"));     /* same offset, no DST */
	CHECK(!strcmp(zone("26/07/01,12:00:00+04,1", "gb"), "Europe/London"));
	CHECK(!strcmp(zone("26/11/16,20:04:05+22,0", "in"), "Asia/Kolkata"));
	CHECK(!strcmp(zone("26/11/16,20:04:05+08,0", "il"), "Asia/Jerusalem"));
	/* bogus UTC signal in a non-UTC single-zone country: zone from the country, time not trusted */
	nitz_decision d;
	CHECK(nitz_parse("26/11/16,20:04:05+00,0", &n) == 0);
	nitz_decide(&n, "il", "", 0, 1794859445, ZI, &d);
	CHECK(!strcmp(d.zone, "Asia/Jerusalem") && !d.have_time);
	/* bogus UTC in a multi-zone country: nothing */
	nitz_decide(&n, "us", "", 0, 1794859445, ZI, &d);
	CHECK(!d.zone[0] && !d.have_time);
	/* real UTC country */
	CHECK(!strcmp(zone("26/11/16,20:04:05+00,0", "gb"), "Europe/London"));
	/* country only (network sends no NITZ) */
	CHECK(!strcmp(zone(NULL, "il"), "Asia/Jerusalem") && !strcmp(zone(NULL, "gb"), "Europe/London"));
	CHECK(!zone(NULL, "us")[0] && !zone(NULL, "ca")[0]);
	CHECK(!zone_from(NULL, "us", "America/New_York")[0]);       /* multi-zone country, no signal: leave it */
	CHECK(!zone_from(NULL, NULL, "America/New_York")[0] && !last.have_time);
	/* Country not known yet (found on the handset 2026-11-16: UTC-5 became America/Eirunepe before the serving
	 * country arrived). The clock is set; no zone is invented, whatever zone is or is not in use. */
	CHECK(!zone_from("26/11/16,20:04:05-20,0", NULL, "America/New_York")[0] && last.have_time && last.utc == 1794859445);
	CHECK(!zone_from("26/11/16,20:04:05-20,0", NULL, "")[0] && last.have_time);
	CHECK(!zone_from("26/11/16,20:04:05+22,0", NULL, "Etc/UTC")[0] && last.have_time);
	/* ...then the country arrives and the same signal is replayed: New York stays New York. */
	CHECK(!strcmp(zone_from("26/11/16,20:04:05-20,0", "us", "America/New_York"), "America/New_York"));
	CHECK(!strcmp(zone_from("26/11/16,20:04:05-20,0", "us", "Etc/UTC"), "America/New_York"));
	CHECK(!strcmp(zone_from("26/11/16,20:04:05-20,0", "us", "America/Eirunepe"), "America/New_York"));  /* repairs it */
	/* Stock bias: a fitting zone of the same country is kept, not replaced by the country's first match. */
	CHECK(!strcmp(zone_from("26/11/16,20:04:05-20,0", "us", "America/Detroit"), "America/Detroit"));
	CHECK(!strcmp(zone_from("26/11/16,20:04:05-24,0", "us", "America/Detroit"), "America/Chicago"));    /* no longer fits */
	CHECK(!strcmp(zone_from("26/07/01,12:00:00-28,0", "us", "America/Los_Angeles"), "America/Phoenix")); /* DST flag differs */
	CHECK(!strcmp(zone_from("26/11/16,20:04:05-20,0", "us", "America/Lima"), "America/New_York"));      /* fits, wrong country */
	CHECK(!strcmp(zone_from("26/11/16,20:04:05-20,0", "us", "../../etc/passwd"), "America/New_York"));
	/* test network (MCC 001, iso ""): the offset is all there is; a fitting current zone is kept */
	CHECK(zone("26/11/16,20:04:05+22,0", "")[0] != 0);
	CHECK(!strcmp(zone_from("26/11/16,20:04:05-20,0", "", "America/New_York"), "America/New_York"));
	CHECK(!zone("26/11/16,20:04:05+01,0", "us")[0]);            /* offset no US zone has */
	/* age advances the time; explicit zone wins when it agrees with the offset */
	CHECK(nitz_parse("26/11/16,20:04:05-20,0", &n) == 0);
	nitz_decide(&n, "us", "", 12500, 0, ZI, &d);
	CHECK(d.have_time && d.utc == 1794859445 + 12);
	CHECK(!strcmp(zone("26/11/16,20:04:05-24,0,America!Chicago", "us"), "America/Chicago"));
	CHECK(!strcmp(zone("26/11/16,20:04:05-20,0,America!Chicago", "us"), "America/New_York")); /* disagrees */
	/* hardware clock: written only when it differs by more than the stock threshold */
	CHECK(!nitz_rtc_due(1794859445, 1794859445) && !nitz_rtc_due(1794859447, 1794859445) && !nitz_rtc_due(1794859443, 1794859445));
	CHECK(nitz_rtc_due(1794859448, 1794859445) && nitz_rtc_due(1794859442, 1794859445) && nitz_rtc_due(1262304000 /* 2010 */, 1794859445));
	CHECK(nitz_rtc_sync("/dev/null", 1794859445) == -1);        /* not an RTC; the driver cases are in test_rtc.c */
	/* TZ of the caller is restored */
	setenv("TZ", "UTC", 1);
	zone("26/11/16,20:04:05-20,0", "us");
	CHECK(!strcmp(getenv("TZ"), "UTC"));

	/* Manual date and time: the stock picker's range and real calendar days only. */
	struct tm tm;
	CHECK(nitz_manual_parse("2026-11-18 09:30:00", &tm) == 0 && tm.tm_year == 126 && tm.tm_mon == 10 && tm.tm_mday == 18 &&
	      tm.tm_hour == 9 && tm.tm_min == 30 && tm.tm_sec == 0 && tm.tm_isdst == -1);
	CHECK(nitz_manual_parse("2028-02-29 00:00:00", &tm) == 0);                        /* leap day */
	CHECK(nitz_manual_parse("2007-01-01 00:00:00", &tm) == 0 && nitz_manual_parse("2037-12-31 23:59:59", &tm) == 0);
	static const char *const invalid[] = {
		"2026-02-29 00:00:00", "2026-02-30 00:00:00", "2026-04-31 12:00:00", "2026-13-01 00:00:00",
		"2026-00-10 00:00:00", "2026-11-00 00:00:00", "2026-11-18 24:00:00", "2026-11-18 23:60:00",
		"2026-11-18 23:59:60", "2006-12-31 23:59:59", "2038-01-01 00:00:00", "2100-02-29 00:00:00",
		"2026-11-18T09:30:00", "2026-11-18 09:30", "2026-11-18 09:30:00 ", "2026-1-18 09:30:00",
		"+026-11-18 09:30:00", "2026-11-18 09:3a:00", "", "garbage"};
	for (size_t i = 0; i < sizeof invalid / sizeof *invalid; i++) {
		int refused = nitz_manual_parse(invalid[i], &tm) == -1;
		CHECK(refused);
		if (!refused) fprintf(stderr, "  accepted: \"%s\"\n", invalid[i]);
	}
	CHECK(nitz_manual_parse(NULL, &tm) == -1);
	/* Switches: missing = on (stock default), "0" = off, anything unreadable = on. */
	char root[] = "/tmp/test-nitz-XXXXXX", path[128];
	CHECK(mkdtemp(root) != NULL);
	CHECK(nitz_switch(root, "auto_time") == 1);
	snprintf(path, sizeof path, "%s/etc", root); mkdir(path, 0755);
	snprintf(path, sizeof path, "%s/etc/flip", root); mkdir(path, 0755);
	snprintf(path, sizeof path, "%s/etc/flip/auto_time", root);
	FILE *f = fopen(path, "w"); fputs("0\n", f); fclose(f);
	CHECK(nitz_switch(root, "auto_time") == 0 && nitz_switch(root, "auto_time_zone") == 1);
	f = fopen(path, "w"); fputs("1\n", f); fclose(f);
	CHECK(nitz_switch(root, "auto_time") == 1);
	f = fopen(path, "w"); fputs("off\n", f); fclose(f);
	CHECK(nitz_switch(root, "auto_time") == 1);                                     /* unreadable value: default */
	unlink(path);
	/* The kept signal: written atomically, read back exactly; "-" = country only. */
	char text[80]; int64_t said; int mcc;
	snprintf(path, sizeof path, "%s/nitz-last", root);
	CHECK(nitz_record_write(path, 95000, 311, "26/11/16,20:04:05-20,0") == 0);
	CHECK(nitz_record_read(path, &said, &mcc, text, sizeof text) == 0 && said == 95000 && mcc == 311 &&
	      !strcmp(text, "26/11/16,20:04:05-20,0"));
	CHECK(nitz_record_write(path, 7, 425, NULL) == 0 && nitz_record_read(path, &said, &mcc, text, sizeof text) == 0 &&
	      said == 7 && mcc == 425 && !text[0]);
	f = fopen(path, "w"); fputs("12 nonsense\n", f); fclose(f);
	CHECK(nitz_record_read(path, &said, &mcc, text, sizeof text) == -1);
	unlink(path);
	CHECK(nitz_record_read(path, &said, &mcc, text, sizeof text) == -1);
	snprintf(path, sizeof path, "%s/missing/nitz-last", root);
	CHECK(nitz_record_write(path, 1, 311, NULL) == -1);                              /* no directory: an error */
	snprintf(path, sizeof path, "%s/etc/flip", root); rmdir(path);
	snprintf(path, sizeof path, "%s/etc", root); rmdir(path);
	CHECK(rmdir(root) == 0);                                                          /* nothing left behind */
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}

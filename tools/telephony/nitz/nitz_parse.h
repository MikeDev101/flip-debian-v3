/* The NITZ string of RIL URC 1008, parsed once for the helper and for the radio adapter (header only).
 * "yy/mm/dd,hh:mm:ss(+|-)tz[,dst[,zone!name]]": UTC date and time; tz in quarter hours; dst in hours. */
#ifndef FLIP_NITZ_PARSE_H
#define FLIP_NITZ_PARSE_H
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define NITZ_MIN_UTC 1735689600LL /* 2025-01-01: older than the firmware = not a real network time */
#define NITZ_CLOCK_THRESHOLD_S 2  /* stock system_clock_update_threshold / nitz_update_diff: 2000 ms */

typedef struct {
	int64_t utc;          /* seconds since the epoch */
	int offset;           /* local = utc + offset, seconds */
	int dst;              /* DST hours, -1 = not given */
	char zone[64];        /* explicit zone name, "" = none */
} nitz_data;

/* nitz_parse: 0 ok, -1 malformed or implausible (before NITZ_MIN_UTC, or yy >= 70). */
static inline int nitz_two(const char **p, int *v)
{
	const char *s = *p;
	if (s[0] < '0' || s[0] > '9' || s[1] < '0' || s[1] > '9') return -1;
	*v = (s[0] - '0') * 10 + (s[1] - '0');
	*p = s + 2;
	return 0;
}

static inline int nitz_zone_name_ok(const char *s)
{
	if (!*s || *s == '/' || strstr(s, "..") || strlen(s) >= 64) return 0;
	for (; *s; s++)
		if (!((*s >= 'A' && *s <= 'Z') || (*s >= 'a' && *s <= 'z') || (*s >= '0' && *s <= '9') ||
		      *s == '/' || *s == '_' || *s == '-' || *s == '+')) return 0;
	return 1;
}

static inline int nitz_parse(const char *text, nitz_data *out)
{
	int v[6];
	static const char sep[6] = {'/', '/', ',', ':', ':', 0};
	if (!text || !out) return -1;
	memset(out, 0, sizeof *out);
	out->dst = -1;
	const char *p = text;
	for (int i = 0; i < 6; i++) {
		if (nitz_two(&p, &v[i])) return -1;
		if (sep[i] && *p++ != sep[i]) return -1;
	}
	if (v[0] >= 70) return -1;                           /* 19xx by the two-digit convention: an unset modem clock */
	if (v[1] < 1 || v[1] > 12 || v[2] < 1 || v[2] > 31 || v[3] > 23 || v[4] > 59 || v[5] > 60) return -1;
	int sign = *p == '+' ? 1 : *p == '-' ? -1 : 0;
	if (!sign) return -1;
	p++;
	char *end;
	long tz = strtol(p, &end, 10);
	if (end == p || end - p > 2 || tz > 56) return -1;   /* +-14 h */
	p = end;
	if (*p == ',') {
		long d = strtol(++p, &end, 10);
		if (end == p || d < 0 || d > 2) return -1;
		out->dst = (int)d;
		p = end;
		if (*p == ',') {
			size_t n = strcspn(++p, ",");
			if (n && n < sizeof out->zone) {
				memcpy(out->zone, p, n);
				for (char *c = out->zone; *c; c++) if (*c == '!') *c = '/';
				if (!nitz_zone_name_ok(out->zone)) out->zone[0] = 0;
			}
			p += n;
		}
	}
	if (*p && *p != ',') return -1;
	struct tm tm = {.tm_year = 100 + v[0], .tm_mon = v[1] - 1, .tm_mday = v[2],
			.tm_hour = v[3], .tm_min = v[4], .tm_sec = v[5]};
	out->utc = (int64_t)timegm(&tm);
	out->offset = sign * (int)tz * 900;
	return out->utc < NITZ_MIN_UTC ? -1 : 0;
}
#endif

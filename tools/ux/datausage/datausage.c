#define _POSIX_C_SOURCE 200809L
#include "datausage.h"

#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

typedef struct {
	char name[16];
	int ifindex;
	char boot[40];
	uint64_t rx, tx;
} iface_snap;

typedef struct {
	char sim[40];
	int day;
	int64_t cycle_start; /* UTC seconds of the current cycle start */
	uint64_t used, prev;
	int warned, limited;
	int64_t last_seen;
	int n_if;
	iface_snap ifs[DU_MAX_IFACES];
} account;

struct du {
	char *path;
	int n;
	account a[DU_MAX_SIMS];
};

/* local civil date -> UTC seconds of local midnight */
static int64_t days_from_civil(int y, int m, int d)
{
	y -= m <= 2;
	int64_t era = (y >= 0 ? y : y - 399) / 400;
	int64_t yoe = y - era * 400, doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1, doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
	return era * 146097 + doe - 719468;
}

static void civil(int64_t days, int *y, int *m, int *d)
{
	days += 719468;
	int64_t era = (days >= 0 ? days : days - 146096) / 146097, doe = days - era * 146097;
	int64_t yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365, doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
	int64_t mp = (5 * doy + 2) / 153;
	*d = (int)(doy - (153 * mp + 2) / 5 + 1);
	*m = (int)(mp < 10 ? mp + 3 : mp - 9);
	*y = (int)(yoe + era * 400 + (*m <= 2));
}

/* start (UTC) of the cycle containing now, for billing day `day` in local time */
static int64_t cycle_start_for(int64_t now_utc, int tz_min, int day)
{
	int64_t local = now_utc + (int64_t)tz_min * 60;
	int64_t ld = local >= 0 ? local / 86400 : (local - 86399) / 86400;
	int y, m, d;
	civil(ld, &y, &m, &d);
	if (d < day) { if (--m < 1) { m = 12; y--; } }
	return days_from_civil(y, m, day) * 86400 - (int64_t)tz_min * 60;
}

static account *account_for(du *d, const char *sim, int create, int64_t now)
{
	for (int i = 0; i < d->n; i++)
		if (!strcmp(d->a[i].sim, sim)) return &d->a[i];
	if (!create) return NULL;
	int i = d->n;
	if (d->n >= DU_MAX_SIMS) { /* drop the account not seen for longest */
		i = 0;
		for (int k = 1; k < d->n; k++)
			if (d->a[k].last_seen < d->a[i].last_seen) i = k;
	} else d->n++;
	memset(&d->a[i], 0, sizeof d->a[i]);
	snprintf(d->a[i].sim, sizeof d->a[i].sim, "%s", sim);
	d->a[i].day = 1;
	d->a[i].last_seen = now;
	return &d->a[i];
}

du *du_open(const char *path)
{
	du *d = calloc(1, sizeof *d);
	if (!d || !(d->path = strdup(path ? path : "/var/lib/flip/data-usage"))) { free(d); return NULL; }
	FILE *f = fopen(d->path, "re");
	if (!f) return d;
	char line[256];
	account *cur = NULL;
	while (fgets(line, sizeof line, f)) {
		char sim[40], name[16], boot[40];
		long long cs, ls;
		unsigned long long used, prev, rx, tx;
		int day, w, l, idx;
		if (sscanf(line, "A %39s %d %lld %llu %llu %d %d %lld", sim, &day, &cs, &used, &prev, &w, &l, &ls) == 8) {
			if (d->n >= DU_MAX_SIMS) { cur = NULL; continue; }
			cur = &d->a[d->n++];
			memset(cur, 0, sizeof *cur);
			snprintf(cur->sim, sizeof cur->sim, "%s", sim);
			cur->day = day >= 1 && day <= 28 ? day : 1;
			cur->cycle_start = cs, cur->used = used, cur->prev = prev, cur->warned = !!w, cur->limited = !!l;
			cur->last_seen = ls;
		} else if (cur && sscanf(line, "I %15s %d %39s %llu %llu", name, &idx, boot, &rx, &tx) == 5 && cur->n_if < DU_MAX_IFACES) {
			iface_snap *s = &cur->ifs[cur->n_if++];
			snprintf(s->name, sizeof s->name, "%s", name);
			snprintf(s->boot, sizeof s->boot, "%s", boot);
			s->ifindex = idx, s->rx = rx, s->tx = tx;
		}
	}
	fclose(f);
	return d;
}

void du_close(du *d)
{
	if (!d) return;
	free(d->path);
	free(d);
}

int du_save(du *d)
{
	if (!d) return -1;
	size_t pl = strlen(d->path);
	char *tmp = malloc(pl + 8);
	if (!tmp) return -1;
	memcpy(tmp, d->path, pl);
	memcpy(tmp + pl, ".XXXXXX", 8);
	int fd = mkstemp(tmp), rc = -1;
	if (fd >= 0) {
		FILE *f = fdopen(fd, "w");
		if (f) {
			for (int i = 0; i < d->n; i++) {
				account *a = &d->a[i];
				fprintf(f, "A %s %d %lld %llu %llu %d %d %lld\n", a->sim, a->day, (long long)a->cycle_start,
					(unsigned long long)a->used, (unsigned long long)a->prev, a->warned, a->limited, (long long)a->last_seen);
				for (int k = 0; k < a->n_if; k++)
					fprintf(f, "I %s %d %s %llu %llu\n", a->ifs[k].name, a->ifs[k].ifindex, a->ifs[k].boot,
						(unsigned long long)a->ifs[k].rx, (unsigned long long)a->ifs[k].tx);
			}
			int ok = fflush(f) == 0 && fsync(fileno(f)) == 0;
			ok = fclose(f) == 0 && ok;
			if (ok && rename(tmp, d->path) == 0) rc = 0;
		} else close(fd);
		if (rc) unlink(tmp);
	}
	free(tmp);
	return rc;
}

void du_set_cycle_day(du *d, const char *sim, int day)
{
	account *a = d && sim ? account_for(d, sim, 1, 0) : NULL;
	if (!a || day < 1 || day > 28) return;
	a->day = day;
	a->cycle_start = 0; /* recomputed at the next sample */
}

static uint64_t delta(uint64_t now, uint64_t old)
{
	if (now >= old) return now - old;
	if (old >= 0xC0000000ull && old <= 0xFFFFFFFFull && now <= 0xFFFFFFFFull) return now + 0x100000000ull - old; /* 32-bit wrap */
	return now; /* counter reset by the driver */
}

/* Cycles are >= 28 days apart; a time-zone change shifts a boundary by at most ~26 h. So a computed start within
 * 2 days of the stored one is the SAME cycle (keep the stored start: no spurious roll when travelling), only a
 * start more than 2 days later is a new cycle, and the start never moves backwards (clock set back, travel west). */
static void roll(account *a, int64_t now, int tz)
{
	int64_t start = cycle_start_for(now, tz, a->day);
	if (!a->cycle_start) { a->cycle_start = start; return; }
	if (start > a->cycle_start + 2 * 86400) {
		a->prev = a->used;
		a->used = 0;
		a->warned = a->limited = 0;
		a->cycle_start = start;
	}
}

int du_sample(du *d, const char *sim, const char *iface, int ifindex, const char *boot, uint64_t rx, uint64_t tx,
	      int64_t now, int tz)
{
	if (!d || !sim || !iface || !boot || !*sim || strlen(iface) >= 16 || strlen(boot) >= 40 || strlen(sim) >= 40 ||
	    strchr(sim, ' ') || strchr(iface, ' ') || strchr(boot, ' ')) { errno = EINVAL; return -1; }
	account *a = account_for(d, sim, 1, now);
	a->last_seen = now;
	roll(a, now, tz);
	iface_snap *s = NULL;
	for (int k = 0; k < a->n_if; k++)
		if (!strcmp(a->ifs[k].name, iface)) s = &a->ifs[k];
	uint64_t add;
	if (!s) {
		if (a->n_if >= DU_MAX_IFACES) memmove(&a->ifs[0], &a->ifs[1], (DU_MAX_IFACES - 1) * sizeof a->ifs[0]), a->n_if--;
		s = &a->ifs[a->n_if++];
		snprintf(s->name, sizeof s->name, "%s", iface);
		add = rx + tx; /* first sight of this interface: everything since it came up */
	} else if (strcmp(s->boot, boot) || s->ifindex != ifindex) {
		add = rx + tx; /* new boot or recreated interface: counters started at 0 */
	} else add = delta(rx, s->rx) + delta(tx, s->tx);
	snprintf(s->boot, sizeof s->boot, "%s", boot);
	s->ifindex = ifindex, s->rx = rx, s->tx = tx;
	a->used += add;
	return 0;
}

uint64_t du_used(const du *d, const char *sim)
{
	for (int i = 0; d && i < d->n; i++)
		if (!strcmp(d->a[i].sim, sim)) return d->a[i].used;
	return 0;
}

uint64_t du_previous(const du *d, const char *sim)
{
	for (int i = 0; d && i < d->n; i++)
		if (!strcmp(d->a[i].sim, sim)) return d->a[i].prev;
	return 0;
}

int64_t du_cycle_start(const du *d, const char *sim)
{
	for (int i = 0; d && i < d->n; i++)
		if (!strcmp(d->a[i].sim, sim)) return d->a[i].cycle_start;
	return 0;
}

enum du_event du_check(du *d, const char *sim, uint64_t limit, int warn_pct)
{
	account *a = d && sim ? account_for(d, sim, 0, 0) : NULL;
	if (!a || !limit) return DU_NONE;
	if (a->used >= limit && !a->limited) { a->limited = 1; a->warned = 1; return DU_LIMIT; }
	if (warn_pct > 0 && warn_pct < 100 && a->used >= limit / 100 * (uint64_t)warn_pct && !a->warned) {
		a->warned = 1;
		return DU_WARN;
	}
	return DU_NONE;
}

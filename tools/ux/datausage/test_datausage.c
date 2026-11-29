#define _POSIX_C_SOURCE 200809L
#include "datausage.h"
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%d: CHECK(%s)\n", __LINE__, #c); } } while (0)
#define MB (1024ull * 1024)
/* 2026-11-16 12:00 UTC = 1794873600 ; New York = -300 min */
#define T0 1794830400LL
#define DAY 86400LL
int main(void)
{
	char path[] = "/tmp/duXXXXXX";
	int fd = mkstemp(path);
	close(fd);
	unlink(path);
	du *d = du_open(path);
	const char *S = "sim-a1b2", *B = "boot-1";
	du_set_cycle_day(d, S, 15);
	CHECK(du_sample(d, S, "ccmni0", 7, B, 10 * MB, 2 * MB, T0, -300) == 0);
	CHECK(du_used(d, S) == 12 * MB);
	CHECK(du_cycle_start(d, S) == 1794718800LL); /* 2026-11-15 00:00 EST = 05:00 UTC */
	du_sample(d, S, "ccmni0", 7, B, 15 * MB, 3 * MB, T0 + 60, -300);
	CHECK(du_used(d, S) == 18 * MB);
	du_sample(d, S, "ccmni0", 9, B, 1 * MB, 0, T0 + 120, -300);           /* recreated interface */
	CHECK(du_used(d, S) == 19 * MB);
	du_sample(d, S, "ccmni0", 9, "boot-2", 2 * MB, 0, T0 + 180, -300);    /* reboot */
	CHECK(du_used(d, S) == 21 * MB);
	du_sample(d, S, "ccmni0", 9, "boot-2", 0xFFFFFF00ull, 0, T0 + 200, -300);
	uint64_t before = du_used(d, S);
	du_sample(d, S, "ccmni0", 9, "boot-2", 0x100ull, 0, T0 + 220, -300);   /* 32-bit wrap: +0x200 */
	CHECK(du_used(d, S) == before + 0x200);
	du_sample(d, S, "ccmni0", 9, "boot-2", 50, 0, T0 + 230, -300);         /* small value, old small: reset */
	CHECK(du_used(d, S) == before + 0x200 + 50);
	/* warn/limit once per cycle */
	uint64_t lim = du_used(d, S) + 10 * MB;
	CHECK(du_check(d, S, lim, 80) == DU_WARN && du_check(d, S, lim, 80) == DU_NONE);
	du_sample(d, S, "ccmni0", 9, "boot-2", 50 + 11 * MB, 0, T0 + 240, -300);
	CHECK(du_check(d, S, lim, 80) == DU_LIMIT && du_check(d, S, lim, 80) == DU_NONE);
	/* roll over at 2026-12-15 00:00 local */
	uint64_t used = du_used(d, S);
	du_sample(d, S, "ccmni0", 9, "boot-2", 50 + 11 * MB, 0, 1797310800LL - 1, -300); /* 1 s before */
	CHECK(du_used(d, S) == used);
	du_sample(d, S, "ccmni0", 9, "boot-2", 50 + 12 * MB, 0, 1797310800LL + 5, -300);
	CHECK(du_previous(d, S) == used && du_used(d, S) == 1 * MB && du_cycle_start(d, S) == 1797310800LL);
	CHECK(du_check(d, S, lim, 80) == DU_NONE);                              /* flags reset */
	/* clock set back a month: no roll back */
	du_sample(d, S, "ccmni0", 9, "boot-2", 50 + 13 * MB, 0, T0, -300);
	CHECK(du_cycle_start(d, S) == 1797310800LL && du_used(d, S) == 2 * MB);
	/* travelling west (UTC-8): boundary moves later; no spurious roll */
	du_sample(d, S, "ccmni0", 9, "boot-2", 50 + 14 * MB, 0, 1797310800LL + 3600, -480);
	CHECK(du_used(d, S) == 3 * MB);
	/* travelling east then back: still the same cycle */
	du_sample(d, S, "ccmni0", 9, "boot-2", 50 + 14 * MB, 0, 1797310800LL + 7000, 120);
	CHECK(du_used(d, S) == 3 * MB && du_cycle_start(d, S) == 1797310800LL);
	/* second SIM is separate; save/load round trip */
	du_sample(d, "sim-ff00", "ccmni1", 3, "boot-2", 5 * MB, 0, T0, -300);
	CHECK(du_used(d, "sim-ff00") == 5 * MB && du_used(d, S) == 3 * MB);
	CHECK(du_save(d) == 0);
	du_close(d);
	d = du_open(path);
	CHECK(du_used(d, S) == 3 * MB && du_previous(d, S) == used && du_used(d, "sim-ff00") == 5 * MB);
	du_sample(d, S, "ccmni0", 9, "boot-2", 50 + 15 * MB, 0, 1797310800LL + 7200, -300);
	CHECK(du_used(d, S) == 4 * MB);                                         /* snapshot persisted */
	/* bounded SIM accounts, bad input */
	for (int i = 0; i < 6; i++) { char s[16]; snprintf(s, sizeof s, "sim-%d", i); du_sample(d, s, "x", 1, "b", 1, 1, T0 + 1000 + i, 0); }
	CHECK(du_used(d, "sim-5") == 2);
	CHECK(du_sample(d, "bad sim", "x", 1, "b", 1, 1, T0, 0) == -1 && du_sample(d, "", "x", 1, "b", 1, 1, T0, 0) == -1);
	du_close(d);
	unlink(path);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}

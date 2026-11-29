#define _POSIX_C_SOURCE 200809L
#include "signal_level.h"

#include <limits.h>
#include <stdio.h>
#include <stdlib.h>

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%s:%d: CHECK(%s)\n", __FILE__, __LINE__, #c); } } while (0)

int main(void)
{
	sig_cfg d, vzw;
	sig_defaults(&d);
	/* issue #1 evidence: lte_signal_strength 7, rsrp 108 -> stock level 3 with default thresholds */
	CHECK(sig_lte_level(&d, 7, 108, 9, INT_MAX) == 3);
	/* boundaries (default -128/-118/-108/-98) */
	CHECK(sig_lte_level(&d, 99, 98, 9, INT_MAX) == 4 && sig_lte_level(&d, 99, 99, 9, INT_MAX) == 3);
	CHECK(sig_lte_level(&d, 99, 128, 9, INT_MAX) == 1 && sig_lte_level(&d, 99, 129, 9, INT_MAX) == 0);
	/* Verizon thresholds from a written file: -108 is 1 bar on stock */
	char path[] = "/tmp/sigtestXXXXXX";
	int fd = mkstemp(path);
	FILE *f = fdopen(fd, "w");
	fputs("\n   \nlte_rsrp -115 -105 -95 -85\nlte_params 1\nbogus 1 2\nlte_rsrq 5 1 2 3\n", f);
	fclose(f);
	CHECK(sig_load(&vzw, path) == 0);
	remove(path);
	CHECK(sig_lte_level(&vzw, 7, 108, 9, INT_MAX) == 1 && sig_lte_level(&vzw, 7, 85, 9, INT_MAX) == 4);
	CHECK(vzw.rsrq[0] == -20); /* unsorted line rejected, default kept */
	/* RSRQ/RSSNR combination: the lowest level wins */
	sig_cfg m = d;
	m.params = 1 | 2 | 4;
	CHECK(sig_lte_level(&m, 99, 90, 19, 200) == 1);      /* rsrq -19 -> level 1 */
	CHECK(sig_lte_level(&m, 99, 90, 10, -50) == 0);      /* rssnr -5 dB -> level 0 */
	CHECK(sig_lte_level(&m, 99, INT_MAX, 10, 200) == 4); /* unknown rsrp ignored */
	/* nothing valid -> RSSI fallback; unknown everything -> 0 */
	CHECK(sig_lte_level(&d, 12, INT_MAX, INT_MAX, INT_MAX) == 4); /* -89 dBm */
	CHECK(sig_lte_level(&d, 11, INT_MAX, INT_MAX, INT_MAX) == 3); /* -91 dBm */
	CHECK(sig_lte_level(&d, 99, INT_MAX, INT_MAX, INT_MAX) == 0);
	CHECK(sig_lte_level(&d, 7, 200, 9, INT_MAX) == 2);  /* out-of-range rsrp: rssi -99 */
	CHECK(sig_load(&vzw, "/nonexistent/signal") == -1 && vzw.rsrp[0] == -128);
	m=d;m.rsrp_only=1;m.params=7;
	CHECK(sig_lte_level(&m,99,90,19,200)==4);
	CHECK(sig_lte_level(&d,99,43,INT_MAX,INT_MAX)==0);
	m=d;m.boost=6;m.range_count=1;m.ranges[0][0]=600;m.ranges[0][1]=1199;
	CHECK(sig_lte_level_earfcn(&m,99,102,INT_MAX,INT_MAX,600)==4);
	CHECK(sig_lte_level_earfcn(&m,99,102,INT_MAX,INT_MAX,1199)==4);
	CHECK(sig_lte_level_earfcn(&m,99,102,INT_MAX,INT_MAX,599)==3);
	CHECK(sig_lte_level_earfcn(&m,99,102,INT_MAX,INT_MAX,1200)==3);
	CHECK(sig_lte_level(&m,99,102,INT_MAX,INT_MAX)==3);
	CHECK(sig_lte_level_earfcn(&m,99,44,INT_MAX,INT_MAX,800)==0);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}

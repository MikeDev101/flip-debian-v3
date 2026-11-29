#include "cell_info.h"
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%d: CHECK(%s)\n", __LINE__, #c); } } while (0)
static void put(unsigned char *e, size_t off, int32_t v) { memcpy(e + off, &v, 4); }
/* fixture element laid out exactly as libmtk-ril/librilfusion use it */
static void lte(unsigned char *e, int reg, int earfcn, int rsrp)
{
	memset(e, 0, CI_STRIDE);
	put(e, 0x00, 3); put(e, 0x04, reg); put(e, 0x08, 1);
	put(e, 0x18, 311); put(e, 0x1C, 480); put(e, 0x20, 3);
	put(e, 0x24, 0x1234567); put(e, 0x28, 301); put(e, 0x2C, 0x2A0B); put(e, 0x30, earfcn);
	uintptr_t names = 0xDEADBEEF;   /* operator name pointers: must never be dereferenced */
	memcpy(e + 0x34, &names, sizeof(uint32_t)); memcpy(e + 0x38, &names, sizeof(uint32_t));
	put(e, 0x40, 99); put(e, 0x44, rsrp); put(e, 0x48, 9); put(e, 0x4C, 80); put(e, 0x50, INT_MAX); put(e, 0x54, INT_MAX);
	put(e, 0x60, 1);
}
int main(void)
{
	unsigned char buf[CI_STRIDE * 4];
	ci_lte c;
	int n;
	/* neighbour LTE (not registered), GSM, then serving LTE on 2175 (inside VZW boost range 1950-2399) */
	lte(buf, 0, 5230, 120);
	memset(buf + CI_STRIDE, 0, CI_STRIDE); put(buf + CI_STRIDE, 0, 1); put(buf + CI_STRIDE, 4, 1);
	lte(buf + 2 * CI_STRIDE, 1, 2175, 108);
	CHECK(ci_count(buf, 3 * CI_STRIDE, &n) == 0 && n == 3);
	CHECK(ci_serving_lte(buf, 3 * CI_STRIDE, &c) == 1);
	CHECK(c.earfcn == 2175 && c.rsrp == 108 && c.pci == 301 && c.mcc == 311 && c.mnc == 480 && c.mnc_len == 3);
	CHECK(c.tac == 0x2A0B && c.ci == 0x1234567 && c.rsrq == 9 && c.rssnr == 80 && c.connection_status == 1);
	/* no registered LTE */
	CHECK(ci_serving_lte(buf, 2 * CI_STRIDE, &c) == 0);
	/* invalid payloads: 72-byte AOSP v12 stride, odd length, empty, NULL, too many */
	CHECK(ci_serving_lte(buf, 72, &c) == -1 && ci_serving_lte(buf, 2 * 72, &c) == -1);
	CHECK(ci_serving_lte(buf, CI_STRIDE + 1, &c) == -1 && ci_serving_lte(buf, 0, &c) == -1);
	CHECK(ci_serving_lte(NULL, CI_STRIDE, &c) == -1 && ci_count(buf, (size_t)CI_STRIDE * (CI_MAX_ELEMENTS + 1), &n) == -1);
	/* out-of-range / unknown EARFCN */
	lte(buf, 1, INT_MAX, 100);
	CHECK(ci_serving_lte(buf, CI_STRIDE, &c) == 1 && c.earfcn == INT_MAX);
	lte(buf, 1, -5, 100);
	CHECK(ci_serving_lte(buf, CI_STRIDE, &c) == 1 && c.earfcn == INT_MAX);
	/* unaligned buffer */
	unsigned char raw[CI_STRIDE + 1];
	lte(raw + 1, 1, 66786, 95);
	CHECK(ci_serving_lte(raw + 1, CI_STRIDE, &c) == 1 && c.earfcn == 66786 && c.rsrp == 95);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}

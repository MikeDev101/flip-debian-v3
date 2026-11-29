#include "data_registration.h"
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%d: CHECK(%s)\n", __LINE__, #c); } } while (0)
static void put(unsigned char *p, size_t off, int32_t v) { memcpy(p + off, &v, 4); }
static void fixture(unsigned char *p, int reg, int type, int earfcn)
{
	memset(p, 0, DR_RESPONSE_LEN);
	put(p, 0x00, reg); put(p, 0x04, 14); put(p, 0x08, 0); put(p, 0x0C, 1);
	put(p, 0x10, type);
	put(p, 0x18, 311); put(p, 0x1C, 480); put(p, 0x20, 3);
	put(p, 0x24, 0x0ABCDEF); put(p, 0x28, 301); put(p, 0x2C, 0x2A0B); put(p, 0x30, earfcn);
	uint32_t ptr = 0xDEADBEEF; memcpy(p + 0x34, &ptr, 4); memcpy(p + 0x38, &ptr, 4); /* never dereferenced */
	put(p, 0x3C, 10000);
}
int main(void)
{
	unsigned char b[DR_RESPONSE_LEN + 1];
	dr_info d;
	fixture(b, 1, 3, 2175);
	CHECK(dr_parse(b, DR_RESPONSE_LEN, &d) == 0 && d.reg_state == 1 && d.rat == 14 && d.max_data_calls == 1);
	CHECK(d.cell_type == 3 && d.mcc == 311 && d.mnc == 480 && d.mnc_len == 3 && d.ci == 0x0ABCDEF && d.pci == 301);
	CHECK(d.tac == 0x2A0B && d.earfcn == 2175 && d.bandwidth == 10000);
	CHECK(dr_serving_earfcn(b, DR_RESPONSE_LEN) == 2175);
	fixture(b, 5, 3, 66786);                                   /* roaming counts */
	CHECK(dr_serving_earfcn(b, DR_RESPONSE_LEN) == 66786);
	fixture(b, 2, 3, 2175);                                    /* searching: no boost */
	CHECK(dr_serving_earfcn(b, DR_RESPONSE_LEN) == -1);
	fixture(b, 1, 1, 2175);                                    /* GSM identity: LTE fields unknown */
	CHECK(dr_parse(b, DR_RESPONSE_LEN, &d) == 0 && d.earfcn == INT_MAX && dr_serving_earfcn(b, DR_RESPONSE_LEN) == -1);
	fixture(b, 1, 3, INT_MAX);
	CHECK(dr_serving_earfcn(b, DR_RESPONSE_LEN) == -1);
	fixture(b, 1, 3, 300000);
	CHECK(dr_serving_earfcn(b, DR_RESPONSE_LEN) == -1);
	CHECK(dr_parse(b, DR_RESPONSE_LEN - 4, &d) == -1 && dr_parse(b, DR_RESPONSE_LEN + 1, &d) == -1);
	CHECK(dr_parse(NULL, DR_RESPONSE_LEN, &d) == -1 && dr_serving_earfcn(b, 0) == -1);
	fixture(b + 1, 1, 3, 1000);                                /* unaligned */
	CHECK(dr_serving_earfcn(b + 1, DR_RESPONSE_LEN) == 1000);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}

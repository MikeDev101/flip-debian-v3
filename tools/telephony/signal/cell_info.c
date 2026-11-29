#include "cell_info.h"

#include <limits.h>
#include <stdint.h>
#include <string.h>

static int rd(const unsigned char *e, size_t off)
{
	int32_t v;
	memcpy(&v, e + off, sizeof v); /* unaligned-safe; native endianness = the RIL's (same process) */
	return (int)v;
}

int ci_count(const void *data, size_t len, int *n)
{
	if (!data || len == 0 || len % CI_STRIDE || len / CI_STRIDE > CI_MAX_ELEMENTS) return -1;
	if (n) *n = (int)(len / CI_STRIDE);
	return 0;
}

int ci_serving_lte(const void *data, size_t len, ci_lte *o)
{
	int n;
	if (ci_count(data, len, &n) || !o) return -1;
	for (int i = 0; i < n; i++) {
		const unsigned char *e = (const unsigned char *)data + (size_t)i * CI_STRIDE;
		if (rd(e, 0x00) != CI_TYPE_LTE || !rd(e, 0x04)) continue;
		o->registered = 1;
		o->mcc = rd(e, 0x18), o->mnc = rd(e, 0x1C), o->mnc_len = rd(e, 0x20);
		o->ci = rd(e, 0x24), o->pci = rd(e, 0x28), o->tac = rd(e, 0x2C), o->earfcn = rd(e, 0x30);
		o->signal_strength = rd(e, 0x40), o->rsrp = rd(e, 0x44), o->rsrq = rd(e, 0x48);
		o->rssnr = rd(e, 0x4C), o->cqi = rd(e, 0x50), o->timing_advance = rd(e, 0x54);
		o->connection_status = rd(e, 0x60);
		if (o->earfcn < 0 || o->earfcn > 262143) o->earfcn = INT_MAX;
		return 1;
	}
	return 0;
}

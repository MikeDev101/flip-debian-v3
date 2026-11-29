#include "data_registration.h"

#include <limits.h>
#include <stdint.h>
#include <string.h>

static int rd(const unsigned char *p, size_t off)
{
	int32_t v;
	memcpy(&v, p + off, sizeof v);
	return (int)v;
}

int dr_parse(const void *data, size_t len, dr_info *o)
{
	if (!data || !o || len != DR_RESPONSE_LEN) return -1;
	const unsigned char *p = data;
	memset(o, 0, sizeof *o);
	o->reg_state = rd(p, 0x00), o->rat = rd(p, 0x04), o->reason_denied = rd(p, 0x08), o->max_data_calls = rd(p, 0x0C);
	o->cell_type = rd(p, 0x10);
	o->mcc = o->mnc = o->mnc_len = o->ci = o->pci = o->tac = o->earfcn = o->bandwidth = INT_MAX;
	if (o->cell_type == DR_TYPE_LTE) {
		o->mcc = rd(p, 0x18), o->mnc = rd(p, 0x1C), o->mnc_len = rd(p, 0x20);
		o->ci = rd(p, 0x24), o->pci = rd(p, 0x28), o->tac = rd(p, 0x2C), o->earfcn = rd(p, 0x30);
		o->bandwidth = rd(p, 0x3C);
		if (o->earfcn < 0 || o->earfcn > 262143) o->earfcn = INT_MAX;
	}
	return 0;
}

int dr_serving_earfcn(const void *data, size_t len)
{
	dr_info d;
	if (dr_parse(data, len, &d)) return -1;
	if ((d.reg_state != 1 && d.reg_state != 5) || d.cell_type != DR_TYPE_LTE || d.earfcn == INT_MAX) return -1;
	return d.earfcn;
}

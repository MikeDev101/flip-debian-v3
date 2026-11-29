#include "ecc.h"
#include <string.h>

void ecc_list_init(ecc_list *list) { memset(list, 0, sizeof *list); list->count = -1; }

void ecc_extra_update(ecc_list *list, const char *csv)
{
	list->extra_count = 0;
	for (const char *p = csv; p && *p; ) {
		size_t n = strcspn(p, ",");
		char item[ECC_NUMBER_MAX + 2], number[ECC_NUMBER_MAX + 1];
		if (n && n <= ECC_NUMBER_MAX && list->extra_count < ECC_EXTRA_MAX) {
			memcpy(item, p, n); item[n] = 0;
			if (!ecc_normalize(item, number) && !strchr(number, ';'))
				memcpy(list->extra[list->extra_count++], number, strlen(number) + 1);
		}
		p += n;
		if (*p == ',') p++;
	}
}

static int dial_char(char c) { return (c >= '0' && c <= '9') || c == '*' || c == '#' || c == '+'; }

int ecc_normalize(const char *dialled, char out[ECC_NUMBER_MAX + 1])
{
	size_t n = 0;
	if (!dialled) return -1;
	for (const char *p = dialled; *p; p++) {
		if (*p == ' ' || *p == '-' || *p == '(' || *p == ')' || *p == '.') continue;
		if (*p == ';' && !p[1]) break;
		if (!dial_char(*p) || (*p == '+' && n) || n == ECC_NUMBER_MAX) return -1;
		out[n++] = *p;
	}
	out[n] = 0;
	return n ? 0 : -1;
}

int ecc_list_update(ecc_list *list, const void *data, size_t size)
{
	const struct ecc_ril_entry *in = data;
	size_t count = size / sizeof *in;
	if ((size && !data) || size % sizeof *in || count > ECC_MAX) return -1;
	static ecc_list next;      /* large; callers serialise access */
	next.count = 0;
	for (size_t i = 0; i < count; i++) {
		const char *number = in[i].number;
		if (!number) continue;
		size_t length = strnlen(number, ECC_NUMBER_MAX + 1);
		if (!length || length > ECC_NUMBER_MAX) continue;
		int valid = 1;
		for (size_t j = 0; j < length; j++) if (!dial_char(number[j])) valid = 0;
		if (!valid) continue;
		int k;
		for (k = 0; k < next.count; k++) if (!strcmp(next.entry[k].number, number)) break;
		if (k == next.count) {
			memcpy(next.entry[k].number, number, length + 1);
			next.entry[k].categories = next.entry[k].sources = 0;
			next.count++;
		}
		next.entry[k].categories |= in[i].categories & 0x7F;
		next.entry[k].sources |= in[i].sources;
	}
	list->count = next.count;
	memcpy(list->entry, next.entry, (size_t)next.count * sizeof next.entry[0]);
	return 0;
}

int ecc_match(const ecc_list *list, const char *dialled, int sim_present, uint32_t *category)
{
	static const char *const always[] = {"911", "112"};
	static const char *const no_sim[] = {"000", "08", "110", "118", "119", "999"};
	char number[ECC_NUMBER_MAX + 1];
	if (category) *category = 0;
	if (ecc_normalize(dialled, number)) return 0;
	if (list && list->count > 0) {
		for (int i = 0; i < list->count; i++)
			if (!strcmp(list->entry[i].number, number)) {
				if (category) *category = list->entry[i].categories;
				return 1;
			}
	}
	/* This stock RIL's live1052 list contains carrier additions only. Preserve
	 * categories above, but never let additions remove the3GPP defaults. */
	for (size_t i = 0; i < sizeof always / sizeof *always; i++) if (!strcmp(number, always[i])) return 1;
	if (!sim_present)
		for (size_t i = 0; i < sizeof no_sim / sizeof *no_sim; i++) if (!strcmp(number, no_sim[i])) return 1;
	if (!list || list->count<=0)
		for (int i = 0; list && i < list->extra_count; i++) if (!strcmp(number, list->extra[i])) return 1;
	return 0;
}

void ecc_request(struct ecc_request_data *request, struct ecc_dial *dial, const char *number, uint32_t category)
{
	memset(dial, 0, sizeof *dial);
	memset(request, 0, sizeof *request);
	dial->address = number;
	request->dial = dial;
	request->category = (int)(category & 0x7F);
	request->routing = 0;      /* EmergencyCallRouting::UNKNOWN: the RIL's own table decides */
}

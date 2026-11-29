#include "mmi.h"

#include <string.h>

/* SC_* of GsmMmiCode and MtkGsmMmiCode. A code that is not here is not a service code: stock sends its
 * string to the network (processCode: "else if (mPoundString != null) sendUssd"). */
static const struct { const char *code, *name; } services[] = {
	{"30", "CLIP"}, {"31", "CLIR"}, {"76", "COLP"}, {"77", "COLR"}, {"300", "CNAP"},
	{"21", "CFU"}, {"67", "CFB"}, {"61", "CFNRY"}, {"62", "CFNR"}, {"002", "CF_ALL"}, {"004", "CF_ALL_CONDITIONAL"},
	{"43", "WAIT"},
	{"33", "BAOC"}, {"331", "BAOIC"}, {"332", "BAOICXH"}, {"35", "BAIC"}, {"351", "BAICR"},
	{"330", "BA_ALL"}, {"333", "BA_MO"}, {"353", "BA_MT"},
	{"03", "PWD"}, {"04", "PIN"}, {"042", "PIN2"}, {"05", "PUK"}, {"052", "PUK2"},
};

static int listed(const char *const *list, const char *text)
{
	for (; list && *list; list++) if (!strcmp(*list, text)) return 1;
	return 0;
}

/* sPatternSuppService, matched against the whole string:
 *   ((\*|#|\*#|\*\*|##)(\d{2,3})(\*([^*#]*)(\*([^*#]*)(\*([^*#]*)(\*([^*#]*))?)?)?)?#)(.*)
 * Returns the length of group 1 (through the closing #), 0 when there is no match. */
static size_t service_pattern(const char *s, struct mmi *m)
{
	size_t i = 0, prefix = strspn(s, "*#");
	static const struct { const char *text; enum mmi_action action; } actions[] = {
		{"*", MMI_ACTIVATE}, {"#", MMI_DEACTIVATE}, {"*#", MMI_INTERROGATE}, {"**", MMI_REGISTER}, {"##", MMI_ERASE}};
	m->action = MMI_NO_ACTION;
	for (unsigned k = 0; k < 5; k++)
		if (strlen(actions[k].text) == prefix && !strncmp(s, actions[k].text, prefix)) m->action = actions[k].action;
	if (m->action == MMI_NO_ACTION) return 0;
	i = prefix;
	size_t digits = strspn(s + i, "0123456789");
	if (digits < 2 || digits > 3) return 0;                 /* \d{2,3} must be followed by * or # */
	memcpy(m->code, s + i, digits); m->code[digits] = 0; i += digits;
	char *fields[4] = {m->a, m->b, m->c, m->d};
	for (unsigned k = 0; k < 4; k++) fields[k][0] = 0;
	for (unsigned k = 0; k < 4 && s[i] == '*'; k++) {
		size_t length = strcspn(s + i + 1, "*#");
		if (length > MMI_FIELD_MAX) return (size_t)-1;
		memcpy(fields[k], s + i + 1, length); fields[k][length] = 0; i += 1 + length;
	}
	if (s[i] != '#') return 0;
	return i + 1;
}

int mmi_classify(const char *dial, const struct mmi_context *context, struct mmi *out)
{
	static const struct mmi_context idle;
	if (!context) context = &idle;
	size_t length = dial ? strlen(dial) : 0;
	if (!out) return -1;
	memset(out, 0, sizeof *out);
	if (!length || length > MMI_DIAL_MAX) return -1;
	for (size_t i = 0; i < length; i++) if ((unsigned char)dial[i] < 0x20 || dial[i] == 0x7f) return -1;

	size_t group = service_pattern(dial, out);
	if (group == (size_t)-1) return -1;
	if (group) {
		const char *number = dial + group;                  /* group 12: what follows the closing # */
		if (*number && dial[length - 1] == '#') goto whole_string;        /* "*400#<digits>#": a network string */
		if (listed(context->feature_access_codes, out->code)) goto call;  /* isFacToDial: dialled as it is */
		for (unsigned k = 0; k < sizeof services / sizeof services[0]; k++)
			if (!strcmp(services[k].code, out->code)) out->service = services[k].name;
		if (out->service && !strcmp(out->code, "31") && *number &&
		    (out->action == MMI_ACTIVATE || out->action == MMI_DEACTIVATE)) {
			out->kind = MMI_CALL_CLIR;                      /* isTemporaryModeCLIR: this one call only */
			memcpy(out->text, number, strlen(number) + 1);
			return 0;
		}
		if (out->service) { out->kind = MMI_SERVICE; memcpy(out->text, number, strlen(number) + 1); return 0; }
		/* Not a service code: stock sends group 1 (the part through the #) to the network. */
		out->kind = MMI_USSD; out->action = MMI_NO_ACTION; out->code[0] = out->a[0] = out->b[0] = out->c[0] = out->d[0] = 0;
		memcpy(out->text, dial, group); out->text[group] = 0;
		return 0;
	}
	if (dial[length - 1] == '#') goto whole_string;
	if (length <= 2 && listed(context->two_digit_numbers, dial)) goto call;
	/* isShortCode: one or two characters, not an emergency number; outside a call "1x" is dialled. */
	if (length <= 2 && !(context->emergency && context->emergency(dial, context->user)) &&
	    (context->in_call || !(length == 2 && dial[0] == '1'))) goto whole_string;
call:
	memset(out, 0, sizeof *out); out->kind = MMI_CALL; memcpy(out->text, dial, length + 1);
	return 0;
whole_string:
	memset(out, 0, sizeof *out); out->kind = MMI_USSD; memcpy(out->text, dial, length + 1);
	return 0;
}

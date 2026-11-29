/* cc -std=c11 -Wall -Wextra -fsanitize=address,undefined -o t test_mmi.c mmi.c && ./t     (tools/test-all.sh mmi)
 * With an argument "lines": reads dial strings from stdin and prints one parse per line, for the differential
 * test against the stock regular expression (test_mmi_regex.py). */
#include "mmi.h"

#include <stdio.h>
#include <string.h>

static int checks, fails;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%s:%d: CHECK(%s)\n", __FILE__, __LINE__, #c); } } while (0)

static int emergency(const char *number, void *user) { (void)user; return !strcmp(number, "911") || !strcmp(number, "08"); }
static const char *const two_digit[] = {"13", "17", NULL};
static const char *const feature_codes[] = {"67", NULL};
static struct mmi m;
static int is(const char *dial, const struct mmi_context *context, enum mmi_kind kind, const char *text)
{
	if (mmi_classify(dial, context, &m)) { fprintf(stderr, "  \"%s\": refused\n", dial); return 0; }
	if (m.kind != kind || strcmp(m.text, text)) { fprintf(stderr, "  \"%s\": kind %d text \"%s\"\n", dial, m.kind, m.text); return 0; }
	return 1;
}
static int service(const char *dial, enum mmi_action action, const char *name, const char *a, const char *b, const char *c, const char *d)
{
	if (mmi_classify(dial, NULL, &m) || m.kind != MMI_SERVICE || m.action != action || !m.service || strcmp(m.service, name) ||
	    strcmp(m.a, a) || strcmp(m.b, b) || strcmp(m.c, c) || strcmp(m.d, d)) {
		fprintf(stderr, "  \"%s\": kind %d action %d %s [%s][%s][%s][%s]\n", dial, m.kind, m.action, m.service ? m.service : "-", m.a, m.b, m.c, m.d);
		return 0;
	}
	return 1;
}

int main(int argc, char **argv)
{
	if (argc > 1 && !strcmp(argv[1], "lines")) {
		char line[512];
		while (fgets(line, sizeof line, stdin)) {
			line[strcspn(line, "\n")] = 0;
			if (mmi_classify(line, NULL, &m)) { puts("refused"); continue; }
			printf("%d|%d|%s|%s|%s|%s|%s|%s\n", m.kind, m.action, m.code, m.a, m.b, m.c, m.d, m.text);
		}
		return 0;
	}
	struct mmi_context idle = {0, emergency, NULL, two_digit, feature_codes}, in_call = idle;
	in_call.in_call = 1;

	/* Ordinary numbers are calls, with or without the lists. */
	CHECK(is("5550100", &idle, MMI_CALL, "5550100") && is("+15550100100", NULL, MMI_CALL, "+15550100100"));
	CHECK(is("911", &idle, MMI_CALL, "911") && is("*67", &idle, MMI_CALL, "*67") && is("123", &idle, MMI_CALL, "123"));
	CHECK(is("#", NULL, MMI_USSD, "#"));                              /* ends in #: the network decides */

	/* Network strings: anything ending in # that is not a service code, sent whole or as stock sends it. */
	CHECK(is("*123#", &idle, MMI_USSD, "*123#") && is("*225#", NULL, MMI_USSD, "*225#") && is("#646#", NULL, MMI_USSD, "#646#"));
	CHECK(is("*1234#", NULL, MMI_USSD, "*1234#") && is("*1#", NULL, MMI_USSD, "*1#") && is("*#06#", NULL, MMI_USSD, "*#06#"));
	CHECK(is("*123*1*2*3*4*5#", NULL, MMI_USSD, "*123*1*2*3*4*5#"));    /* five fields: not the service pattern */
	CHECK(is("*400#1234567890123456#", NULL, MMI_USSD, "*400#1234567890123456#"));   /* a tail that ends in # */
	CHECK(is("*123#456", NULL, MMI_USSD, "*123#"));                     /* stock drops the tail of an unknown code */
	CHECK(is("***21#", NULL, MMI_USSD, "***21#") && is("#*21#", NULL, MMI_USSD, "#*21#"));

	/* Supplementary services: action, code and fields as stock reads them. */
	CHECK(service("*#21#", MMI_INTERROGATE, "CFU", "", "", "", ""));
	CHECK(service("**21*+15550100100#", MMI_REGISTER, "CFU", "+15550100100", "", "", ""));
	CHECK(service("*21*5550100*11#", MMI_ACTIVATE, "CFU", "5550100", "11", "", ""));
	CHECK(service("##002#", MMI_ERASE, "CF_ALL", "", "", "", "") && service("#21#", MMI_DEACTIVATE, "CFU", "", "", "", ""));
	CHECK(service("**61*5550100**20#", MMI_REGISTER, "CFNRY", "5550100", "", "20", ""));
	CHECK(service("*43#", MMI_ACTIVATE, "WAIT", "", "", "", "") && service("*#43#", MMI_INTERROGATE, "WAIT", "", "", "", ""));
	CHECK(service("*33*0000#", MMI_ACTIVATE, "BAOC", "0000", "", "", "") && service("#330*0000#", MMI_DEACTIVATE, "BA_ALL", "0000", "", "", ""));
	CHECK(service("**04*1234*5678*5678#", MMI_REGISTER, "PIN", "1234", "5678", "5678", ""));
	CHECK(service("**03*330*0000*1111*1111#", MMI_REGISTER, "PWD", "330", "0000", "1111", "1111"));
	CHECK(service("*#30#", MMI_INTERROGATE, "CLIP", "", "", "", "") && service("*#31#", MMI_INTERROGATE, "CLIR", "", "", "", ""));
	CHECK(service("*#76#", MMI_INTERROGATE, "COLP", "", "", "", "") && service("*#300#", MMI_INTERROGATE, "CNAP", "", "", "", ""));
	CHECK(service("*31#", MMI_ACTIVATE, "CLIR", "", "", "", "") && service("#31#", MMI_DEACTIVATE, "CLIR", "", "", "", ""));
	CHECK(mmi_classify("**21*5550100#99", NULL, &m) == 0 && m.kind == MMI_SERVICE && !strcmp(m.text, "99"));

	/* Caller ID for one call. */
	CHECK(is("#31#5550100", NULL, MMI_CALL_CLIR, "5550100") && m.action == MMI_DEACTIVATE);
	CHECK(is("*31#+15550100100", NULL, MMI_CALL_CLIR, "+15550100100") && m.action == MMI_ACTIVATE);
	CHECK(service("*#31#", MMI_INTERROGATE, "CLIR", "", "", "", ""));
	CHECK(mmi_classify("*#31#5550100", NULL, &m) == 0 && m.kind == MMI_SERVICE);   /* interrogate with a tail: not a call */

	/* A carrier's feature access code is dialled as typed. */
	CHECK(is("*67*5550100#", &idle, MMI_CALL, "*67*5550100#") && service("*67*5550100#", MMI_ACTIVATE, "CFB", "5550100", "", "", ""));

	/* One and two characters. */
	CHECK(is("5", &idle, MMI_USSD, "5") && is("22", &idle, MMI_USSD, "22") && is("0", NULL, MMI_USSD, "0"));
	CHECK(is("12", &idle, MMI_CALL, "12") && is("12", &in_call, MMI_USSD, "12"));    /* "1x" is dialled, except in a call */
	CHECK(is("13", &idle, MMI_CALL, "13") && is("17", &in_call, MMI_CALL, "17"));    /* the carrier's two-digit numbers */
	CHECK(is("08", &idle, MMI_CALL, "08") && is("08", &in_call, MMI_CALL, "08"));    /* an emergency number is never a code */
	CHECK(is("1", &in_call, MMI_USSD, "1") && is("2#", &idle, MMI_USSD, "2#"));

	/* Refused: nothing to send or dial. */
	char huge[MMI_DIAL_MAX + 3]; memset(huge, '1', sizeof huge); huge[0] = '*'; huge[MMI_DIAL_MAX] = '#'; huge[MMI_DIAL_MAX + 1] = 0;
	CHECK(mmi_classify(huge, NULL, &m) == -1);
	huge[MMI_DIAL_MAX - 1] = '#'; huge[MMI_DIAL_MAX] = 0;
	CHECK(mmi_classify(huge, NULL, &m) == 0 && m.kind == MMI_USSD && strlen(m.text) == MMI_DIAL_MAX);
	CHECK(mmi_classify("", NULL, &m) == -1 && mmi_classify(NULL, NULL, &m) == -1 && mmi_classify("*123#", NULL, NULL) == -1);
	CHECK(mmi_classify("*12\n3#", NULL, &m) == -1 && mmi_classify("*123#\r", NULL, &m) == -1 && mmi_classify("\x7f", NULL, &m) == -1);
	char field[80] = "**21*"; memset(field + 5, '7', MMI_FIELD_MAX + 1); strcpy(field + 5 + MMI_FIELD_MAX + 1, "#");
	CHECK(mmi_classify(field, NULL, &m) == -1);
	field[5 + MMI_FIELD_MAX] = '#'; field[6 + MMI_FIELD_MAX] = 0;
	CHECK(mmi_classify(field, NULL, &m) == 0 && m.kind == MMI_SERVICE && strlen(m.a) == MMI_FIELD_MAX);

	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}

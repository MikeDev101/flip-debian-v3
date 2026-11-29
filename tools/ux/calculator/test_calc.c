/* calc.c against the stock calculator: format-vectors.txt holds values and what the stock evaluator writes for them
 * (arity Util.doubleToString + sizeTruncate run on a JVM, 2026-11-20); the states follow docs/ui/calculator.md. */
#include "calc.h"
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int checks, failures;
#define CHECK(cond) do { checks++; if (!(cond)) { failures++; fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #cond); } } while (0)
#define SAME(a, b) do { checks++; if (strcmp((a), (b))) { failures++; fprintf(stderr, "%s:%d: \"%s\" != \"%s\"\n", __FILE__, __LINE__, (a), (b)); } } while (0)

static void vectors(const char *path)
{
	FILE *f = fopen(path, "r");
	CHECK(f != NULL);
	if (!f) return;
	char hex[32], want[64];
	int n = 0;
	while (fscanf(f, "%31s %63s", hex, want) == 2) {
		uint64_t bits = strtoull(hex, NULL, 16); double v; memcpy(&v, &bits, sizeof v);
		char got[64]; calc_format(v, got, sizeof got);
		checks++;
		if (strcmp(got, want)) { failures++; fprintf(stderr, "format %s (%.17g): \"%s\", stock \"%s\"\n", hex, v, got, want); }
		n++;
	}
	fclose(f);
	CHECK(n > 500);
}

static struct calc keys(const char *script)        /* digits . s(ign) + - * / = c(lear) a(ll) */
{
	struct calc c; calc_init(&c);
	for (const char *k = script; *k; k++) {
		enum calc_key key = *k >= '0' && *k <= '9' ? (enum calc_key)(*k - '0') : *k == '.' ? CALC_POINT : *k == 's' ? CALC_SIGN :
			*k == '+' ? CALC_ADD : *k == '-' ? CALC_SUB : *k == '*' ? CALC_MUL : *k == '/' ? CALC_DIV : *k == '=' ? CALC_EQUAL :
			*k == 'c' ? CALC_CLEAR : CALC_CLEAR_ALL;
		calc_key(&c, key);
	}
	return c;
}

static void states(void)
{
	struct calc c = keys("12+30=");
	CHECK(c.state == CALC_RESULT); SAME(c.result, "42"); SAME(c.first, "12"); SAME(c.second, "30"); CHECK(c.op == '+');
	SAME(keys("7/2=").result, "3.5");
	SAME(keys("1/3=").result, "0.333333333");
	SAME(keys("1/0=").result, "Error"); SAME(keys("0/0=").result, "Error");
	c = keys("2*3-4=");                                 /* chaining: 2*3 becomes the first operand */
	SAME(c.first, "6"); SAME(c.result, "2");
	c = keys("2*3=-4=");                                /* an operator after a result carries it on */
	SAME(c.first, "6"); SAME(c.result, "2");
	c = keys("1/0=+");                                  /* an error carried on is NaN ... */
	SAME(c.first, "NaN"); CHECK(c.state == CALC_SECOND);
	c = keys("1/0=+5"); SAME(c.first, "5"); CHECK(c.state == CALC_FIRST);   /* ... a digit starts over with it */
	c = keys("1/0=++"); SAME(c.first, "0"); CHECK(c.state == CALC_FIRST && c.op == 0);   /* an operator starts over */
	SAME(keys("12345678901").first, "1234567890");    /* ten digits */
	SAME(keys("1.234567891").first, "1.234567891");   /* eleven with the point */
	SAME(keys("1.2345678912").first, "1.234567891");
	SAME(keys("5s12345678901").first, "-5123456789"); /* eleven with the minus */
	SAME(keys("1.2.3").first, "1.23");                  /* a second point is ignored */
	SAME(keys("0007").first, "7"); SAME(keys(".5").first, "0.5"); SAME(keys("s.5").first, "-0.5");
	SAME(keys("5s").first, "-5"); SAME(keys("5ss").first, "5");
	c = keys("5+"); calc_key(&c, CALC_SIGN); SAME(c.second, "-"); calc_key(&c, CALC_3); SAME(c.second, "-3");
	calc_key(&c, CALC_EQUAL); SAME(c.result, "2");      /* 5 + (-3) */
	c = keys("5+="); CHECK(c.state == CALC_SECOND); SAME(c.result, "");    /* nothing to evaluate */
	c = keys("5+s="); CHECK(c.state == CALC_SECOND);
	c = keys("5+-"); CHECK(c.op == '-'); SAME(c.second, "");               /* an operator replaces an operator */
	c = keys("123c"); SAME(c.first, "12"); c = keys("1c"); SAME(c.first, "0"); c = keys("0c"); SAME(c.first, "0");
	c = keys("12+3c"); SAME(c.second, ""); CHECK(c.op == '+');
	calc_key(&c, CALC_CLEAR); CHECK(c.op == 0); CHECK(c.state == CALC_FIRST); SAME(c.first, "12");
	c = keys("1+2=c"); CHECK(c.state == CALC_SECOND); SAME(c.result, ""); SAME(c.second, "2");
	c = keys("1+2=a"); SAME(c.first, "0"); CHECK(c.op == 0 && !c.second[0] && !c.result[0] && c.state == CALC_FIRST);
	c = keys("1+2=7"); SAME(c.first, "7"); CHECK(c.state == CALC_FIRST && c.op == 0);
	c = keys("1+2=."); SAME(c.first, "0.");
	c = keys("12+0"); SAME(c.second, "0"); calc_key(&c, CALC_0); SAME(c.second, "0"); calc_key(&c, CALC_4); SAME(c.second, "4");
	SAME(keys("99999*99999=").result, "9999800001");
	SAME(keys("999999*999999=").result, "9.99998E11");
	SAME(keys("1/1024=").result, "0.000976562");
	SAME(keys("5-8=").result, "-3");
}

static void display(void)
{
	char out[64];
	calc_display("1234567", out, sizeof out); SAME(out, "1,234,567");
	calc_display("-1234567.25", out, sizeof out); SAME(out, "\xe2\x88\x92" "1,234,567.25");
	calc_display("123", out, sizeof out); SAME(out, "123");
	calc_display("-123", out, sizeof out); SAME(out, "\xe2\x88\x92" "123");
	calc_display("1E15", out, sizeof out); SAME(out, "1E15");
	calc_display("9.99998E11", out, sizeof out); SAME(out, "9.99998E11");
	calc_display("NaN", out, sizeof out); SAME(out, "NaN");
	calc_display("Error", out, sizeof out); SAME(out, "Error");
	calc_display("-", out, sizeof out); SAME(out, "\xe2\x88\x92");
	SAME(calc_operator('-'), "\xe2\x88\x92"); SAME(calc_operator('*'), "\xc3\x97"); SAME(calc_operator('/'), "\xc3\xb7");
}

int main(int argc, char **argv)
{
	vectors(argc > 1 ? argv[1] : "format-vectors.txt");
	states();
	display();
	printf("%d/%d checks passed\n", checks - failures, checks);
	return failures != 0;
}

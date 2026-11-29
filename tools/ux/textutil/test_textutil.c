#include "textutil.h"
#include <stdio.h>
#include <string.h>
static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%d: CHECK(%s)\n", __LINE__, #c); } } while (0)
static sms_len L(const char *s) { sms_len l; sms_count(s, &l); return l; }
static int otp(const char *s, const char *want)
{
	char c[16] = "";
	size_t n = otp_find(s, c, sizeof c);
	return want ? n && !strcmp(c, want) : n == 0;
}
int main(void)
{
	char b[400];
	memset(b, 'a', 160); b[160] = 0;
	sms_len l = L(b);
	CHECK(l.segments == 1 && l.remaining == 0 && !l.ucs2);
	b[160] = 'a'; b[161] = 0;
	l = L(b);
	CHECK(l.segments == 2 && l.units == 161 && l.remaining == 306 - 161);
	l = L("Price: 5€ [ok]");
	CHECK(!l.ucs2 && l.units == 14 + 3); /* € [ ] are 2 septets each */
	l = L("Shalom \xd7\xa9\xd7\x9c\xd7\x95\xd7\x9d");
	CHECK(l.ucs2 && l.units == 11 && l.remaining == 59);
	l = L("hi \xf0\x9f\x98\x80");          /* emoji = 2 UTF-16 units */
	CHECK(l.ucs2 && l.units == 5);
	memset(b, 'x', 70); strcpy(b + 70, "\xd7\x90"); /* 71 units UCS-2 → 2 parts of 67 */
	l = L(b);
	CHECK(l.ucs2 && l.segments == 2 && l.remaining == 134 - 71);
	l = L("caf\xc3\xa9 \xc3\xa0 \xc3\xb1");   /* é à ñ in GSM basic */
	CHECK(!l.ucs2);
	l = L("");
	CHECK(l.segments == 1 && l.remaining == 160);
	sms_len big = {8, 0, 0, 0};
	CHECK(sms_should_be_mms(&big, 7) && !sms_should_be_mms(&big, -1));

	CHECK(otp("Your verification code is 482915.", "482915"));
	CHECK(otp("G-731542 is your Google verification code.", "731542"));
	CHECK(otp("Use code 123-456 to sign in", "123456"));
	CHECK(otp("Your PIN: 0042", "0042"));
	CHECK(otp("Tu c\xc3\xb3" "digo es 9921", "9921"));
	CHECK(otp("\xd7\xa7\xd7\x95\xd7\x93 \xd7\x90\xd7\x99\xd7\x9e\xd7\x95\xd7\xaa: 55821", "55821"));
	CHECK(otp("Hi, call me at 212-555-0100 tomorrow", NULL));            /* no keyword */
	CHECK(otp("Your code: call 555-0100 for help", NULL));               /* phone fragment */
	CHECK(otp("Payment code reminder: $1234.50 due 11/20", NULL));       /* amount / date */
	CHECK(otp("Order 1234567890 code shipped", NULL));                   /* too long */
	CHECK(otp("Your code expires at 10:30", NULL));                      /* time */
	CHECK(otp("encode 1234", NULL));                                     /* keyword inside a word */
	CHECK(otp("", NULL) && otp(NULL, NULL));
	char tiny[3];
	CHECK(otp_find("code 1234", tiny, sizeof tiny) == 0);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}

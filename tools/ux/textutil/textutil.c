#include "textutil.h"

#include <stdint.h>
#include <string.h>

static uint32_t next_cp(const unsigned char **s)
{
	const unsigned char *u = *s;
	uint32_t c = *u++;
	int extra = c >= 0xF0 ? 3 : c >= 0xE0 ? 2 : c >= 0xC0 ? 1 : 0;
	if (extra) c &= 0x3F >> extra;
	while (extra-- > 0 && (*u & 0xC0) == 0x80) c = c << 6 | (*u++ & 0x3F);
	*s = u;
	return c;
}

/* septets for a code point in the GSM default alphabet: 1, 2 (extension table) or 0 (not representable) */
static int gsm_septets(uint32_t c)
{
	static const uint16_t basic[] = {'@', 0xA3, '$', 0xA5, 0xE8, 0xE9, 0xF9, 0xEC, 0xF2, 0xC7, '\n', 0xD8, 0xF8, '\r',
		0xC5, 0xE5, 0x394, '_', 0x3A6, 0x393, 0x39B, 0x3A9, 0x3A0, 0x3A8, 0x3A3, 0x398, 0x39E, 0xC6, 0xE6, 0xDF, 0xC9,
		0xA4, 0xA1, 0xC4, 0xD6, 0xD1, 0xDC, 0xA7, 0xBF, 0xE4, 0xF6, 0xF1, 0xFC, 0xE0};
	static const char ext[] = "^{}\\[~]|\f";
	if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == ' ') return 1;
	if (c < 0x80 && strchr("!\"#%&'()*+,-./:;<=>?", (int)c) && c) return 1;
	for (size_t i = 0; i < sizeof basic / sizeof *basic; i++)
		if (basic[i] == c) return 1;
	if (c == 0x20AC) return 2;
	if (c < 0x80 && c && strchr(ext, (int)c)) return 2;
	return 0;
}

void sms_count(const char *utf8, sms_len *out)
{
	const unsigned char *s = (const unsigned char *)(utf8 ? utf8 : "");
	int sept = 0, u16 = 0, gsm = 1;
	while (*s) {
		uint32_t c = next_cp(&s);
		int g = gsm_septets(c);
		if (!g) gsm = 0;
		sept += g;
		u16 += c > 0xFFFF ? 2 : 1;
	}
	int units = gsm ? sept : u16, single = gsm ? 160 : 70, part = gsm ? 153 : 67;
	out->ucs2 = !gsm;
	out->units = units;
	if (units <= single) {
		out->segments = 1;
		out->remaining = single - units;
	} else {
		out->segments = (units + part - 1) / part;
		out->remaining = out->segments * part - units;
	}
}

int sms_should_be_mms(const sms_len *l, int threshold)
{
	return threshold > 0 && l->segments > threshold;
}

/* ------------------------------------------------------------------ OTP */
static int lower(int c) { return c >= 'A' && c <= 'Z' ? c + 32 : c; }

static int has_keyword(const char *t)
{
	static const char *kw[] = {"code", "otp", "passcode", "pin", "verification", "verify", "one-time", "one time",
				   "c\xc3\xb3" "digo", "\xd7\xa7\xd7\x95\xd7\x93", "\xd0\xba\xd0\xbe\xd0\xb4", NULL};
	for (int k = 0; kw[k]; k++) {
		size_t n = strlen(kw[k]);
		for (const char *p = t; *p; p++) {
			size_t i = 0;
			while (i < n && p[i] && lower((unsigned char)p[i]) == (unsigned char)kw[k][i]) i++;
			if (i == n) {
				int before = p == t || !((p[-1] | 32) >= 'a' && (p[-1] | 32) <= 'z');
				int after = !((p[n] | 32) >= 'a' && (p[n] | 32) <= 'z');
				if (before && after) return 1;
			}
		}
	}
	return 0;
}

static int isdig(int c) { return c >= '0' && c <= '9'; }

size_t otp_find(const char *t, char *code, size_t cap)
{
	if (!t || !cap || !has_keyword(t)) return 0;
	size_t len = strlen(t);
	for (size_t i = 0; i < len; i++) {
		if (!isdig((unsigned char)t[i]) || (i && (isdig((unsigned char)t[i - 1]) || t[i - 1] == '.' || t[i - 1] == '$' ||
							   t[i - 1] == '/' || t[i - 1] == ':' || t[i - 1] == '+' ||
							   t[i - 1] == '(' || t[i - 1] == ',')))
			continue;
		char d[16];
		size_t n = 0, j = i;
		int splits = 0;
		while (j < len && n < sizeof d - 1) {
			if (isdig((unsigned char)t[j])) d[n++] = t[j++];
			else if ((t[j] == '-' || t[j] == ' ') && !splits && j + 1 < len && isdig((unsigned char)t[j + 1]) &&
				 n >= 3) { splits = 1; j++; }
			else break;
		}
		/* reject: longer number, decimal/amount, date/time, phone number continuation */
		/* a separator only continues a number when a digit follows it (1234.50, 10:30, 11/20, 1,234, 555-0100);
		 * a sentence-final "." or "," after the code is fine */
		int sep_digit = j + 1 < len && strchr(".:/,-", t[j]) && t[j] && isdig((unsigned char)t[j + 1]);
		int bad = n < 4 || n > 8 || (j < len && (isdig((unsigned char)t[j]) || t[j] == '%' || sep_digit));
		if (splits && !bad) { /* "123-456" ok; "555-0100" style with 3+4 is a phone fragment */
			size_t first = 0;
			while (isdig((unsigned char)t[i + first])) first++;
			if (first == 3 && n == 7) bad = 1;
		}
		if (bad) { i = j; continue; }
		if (n + 1 > cap) return 0;
		memcpy(code, d, n);
		code[n] = 0;
		return n;
	}
	return 0;
}

/* The stock calculator ported from its decompiled sources (docs/ui/calculator.md): Calculator.insertOperand,
 * insertOperator, insertRevert, onClear, onClearAll, onEqual; arity Util.doubleToString and sizeTruncate as the
 * stock evaluator calls them; resultFormat for the thousands separators. Operands are plain ASCII ("-" for minus)
 * and lengths count characters as the Java code does; only calc_display writes "−". */
#include "calc.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void set(char *dst, const char *src) { snprintf(dst, CALC_TEXT, "%s", src); }
static void append(char *dst, const char *src) { size_t n = strlen(dst); snprintf(dst + n, CALC_TEXT - n, "%s", src); }
static bool has(const char *s, char c) { return strchr(s, c) != NULL; }

void calc_init(struct calc *c)
{
	memset(c, 0, sizeof *c);
	set(c->first, "0");
	c->state = CALC_FIRST;
}

/* ---------------------------------------------------------------- arity Util (org.javia.arity) */
/* Java's Double.toString of a finite non-negative value: the shortest digits that read back the same; plain between
 * 1e-3 and 1e7, otherwise "d.dddE<n>"; always a digit after the point. */
static void java_double(double v, char *out, size_t size)
{
	if (v == 0) { snprintf(out, size, "0.0"); return; }
	char e[40]; int p;
	for (p = 1; p <= 17; p++) { snprintf(e, sizeof e, "%.*e", p - 1, v); if (strtod(e, NULL) == v) break; }
	char digits[24]; size_t n = 0;
	for (const char *s = e; *s && *s != 'e'; s++) if (*s >= '0' && *s <= '9' && n < sizeof digits - 1) digits[n++] = *s;
	digits[n] = 0;
	int exp = atoi(strchr(e, 'e') + 1);
	if (v >= 1e-3 && v < 1e7) {
		char text[64] = ""; size_t t = 0;
		if (exp >= 0) {
			for (int i = 0; i <= exp; i++) text[t++] = i < (int)n ? digits[i] : '0';
			text[t++] = '.';
			if ((int)n > exp + 1) for (size_t i = (size_t)exp + 1; i < n; i++) text[t++] = digits[i];
			else text[t++] = '0';
		} else {
			text[t++] = '0'; text[t++] = '.';
			for (int i = 0; i < -exp - 1; i++) text[t++] = '0';
			for (size_t i = 0; i < n; i++) text[t++] = digits[i];
		}
		text[t] = 0;
		snprintf(out, size, "%s", text);
	} else snprintf(out, size, "%c.%sE%d", digits[0], n > 1 ? digits + 1 : "0", exp);
}

static void insert_char(char *s, size_t at, char c)
{
	size_t n = strlen(s);
	if (n + 1 >= CALC_TEXT * 2) return;
	memmove(s + at + 1, s + at, n - at + 1); s[at] = c;
}

/* Util.doubleToString(d, 6): ten significant digits, rounded half up on the digits Java wrote */
static void double_to_string(double d, char *out)
{
	char f[64], sb[CALC_TEXT * 2];
	java_double(fabs(d), f, sizeof f);
	snprintf(sb, sizeof sb, "%s", f);
	int i3 = 16 - 6;
	char *e = strrchr(f, 'E');
	int exponent = e ? atoi(e + 1) : 0;
	if (e) sb[e - f] = 0;
	int length = (int)strlen(sb), i4 = 0;
	while (i4 < length && sb[i4] != '.') i4++;
	int i5 = exponent + i4;
	if (i4 < length) { memmove(sb + i4, sb + i4 + 1, (size_t)(length - i4)); length--; }
	for (int i = 0; i < length && sb[i] == '0'; i++) i3++;
	if (i3 < length) {
		if (sb[i3] >= '5') {
			int i7 = i3 - 1;
			while (i7 >= 0 && sb[i7] == '9') sb[i7--] = '0';
			if (i7 >= 0) sb[i7]++;
			else { insert_char(sb, 0, '1'); i3++; i5++; }
		}
		sb[i3] = 0;
	}
	int i2;
	if (i5 < -5 || i5 > 10) { insert_char(sb, 1, '.'); i2 = i5 - 1; }
	else {
		while (length < i5) { size_t n = strlen(sb); sb[n] = '0'; sb[n + 1] = 0; length++; }
		for (int i8 = i5; i8 <= 0; i8++) insert_char(sb, 0, '0');
		if (i5 <= 0) i5 = 1;
		insert_char(sb, (size_t)i5, '.');
		i2 = 0;
	}
	int last = (int)strlen(sb) - 1;
	while (last >= 0 && sb[last] == '0') sb[last--] = 0;
	if (last >= 0 && sb[last] == '.') sb[last] = 0;
	if (i2) { size_t n = strlen(sb); snprintf(sb + n, sizeof sb - n, "E%d", i2); }
	snprintf(out, CALC_TEXT * 2, "%s%s", d < 0 ? "-" : "", sb);
}

/* Util.sizeTruncate(str, i) */
static void size_truncate(const char *str, int i, char *out)
{
	const char *e = strrchr(str, 'E');
	int length = e ? (int)strlen(e) : 0, length2 = (int)strlen(str) - length;
	int min = length2 < i - length ? length2 : i - length;
	if (min < 1 || (min < 2 && str[0] == '-')) { snprintf(out, CALC_TEXT * 2, "%s", str); return; }
	const char *dot = strchr(str, '.');
	int index = dot ? (int)(dot - str) : length2;
	if (index > min) {
		int exponent = e ? atoi(e + 1) : 0, i2 = str[0] == '-' ? 1 : 0, i3 = exponent + ((index - i2) - 1);
		char sb[CALC_TEXT * 2];
		snprintf(sb, sizeof sb, "%.*s.%.*sE%d", i2 + 1, str, length2 - (i2 + 1), str + i2 + 1, i3);
		size_truncate(sb, i, out);
		return;
	}
	snprintf(out, CALC_TEXT * 2, "%.*s%s", min, str, e ? e : "");
}

void calc_format(double value, char *out, size_t size)
{
	if (isnan(value) || isinf(value)) { snprintf(out, size, "Error"); return; }   /* the stock tokenizer: "Infinity" -> "Error" */
	char text[CALC_TEXT * 2], cut[CALC_TEXT * 2];
	double_to_string(value, text);
	size_truncate(text, value >= 0 ? 11 : 12, cut);
	snprintf(out, size, "%s", cut);
}

/* ---------------------------------------------------------------- the states (stock Calculator) */
static bool evaluate(const struct calc *c, char *out)
{
	double a = strtod(c->first, NULL), b = strtod(c->second, NULL), r;
	switch (c->op) {
	case '+': r = a + b; break;
	case '-': r = a - b; break;
	case '*': r = a * b; break;
	case '/': r = a / b; break;
	default: return false;
	}
	calc_format(r, out, CALC_TEXT);
	return true;
}

static void operand(char *r, const char *key, bool second)
{
	bool point = !strcmp(key, ".");
	if (second && !r[0]) set(r, point ? "0." : key);
	else if (second && !strcmp(r, "-")) { if (point) set(r, "-0."); else append(r, key); }
	else if (!second && !strcmp(r, "0")) set(r, point ? "0." : key);
	else if (!strcmp(r, "-0")) { if (point) append(r, key); else { set(r, "-"); append(r, key); } }
	else if (r[0] == '-') {
		size_t n = strlen(r);
		if (has(r, '.')) { if (n != 12 && !point) append(r, key); }
		else if (n != 11) append(r, key);
	} else if (second && !strcmp(r, "0")) { if (strcmp(key, "0")) set(r, point ? "0." : key); }
	else if (has(r, '.')) { if (strlen(r) != 11 && !point) append(r, key); }
	else if (strlen(r) != 10) append(r, key);
}

static void clear_all(struct calc *c) { calc_init(c); }

static void carry(struct calc *c, const char *value)        /* stock isError(): a result as the first operand */
{
	set(c->first, !strcmp(value, "Error") ? "NaN" : value);
}

static void insert_operand(struct calc *c, const char *key)
{
	if (!strcmp(c->first, "NaN")) clear_all(c);
	if (c->state == CALC_FIRST) operand(c->first, key, false);
	else if (c->state == CALC_SECOND) operand(c->second, key, true);
	else if (c->state == CALC_RESULT) {
		set(c->first, !strcmp(key, ".") ? "0." : key);
		c->second[0] = c->result[0] = 0; c->op = 0;
		c->state = CALC_FIRST;
	}
}

static void insert_operator(struct calc *c, char op)
{
	if (!strcmp(c->first, "NaN")) { clear_all(c); return; }
	if (c->state == CALC_FIRST) { c->op = op; c->state = CALC_SECOND; }
	else if (c->state == CALC_SECOND) {
		if (!c->second[0]) { c->op = op; return; }
		char value[CALC_TEXT];
		if (evaluate(c, value)) carry(c, value);
		c->op = op; c->second[0] = 0;
	} else if (c->state == CALC_RESULT) {
		c->op = op; carry(c, c->result);
		c->state = CALC_SECOND; c->second[0] = c->result[0] = 0;
	}
}

static void flip_sign(char *r)
{
	char text[CALC_TEXT];
	if (r[0] == '-') set(text, r + 1); else { set(text, "-"); append(text, r); }
	set(r, text);
}

static void clear(struct calc *c)
{
	if (c->state == CALC_FIRST) {
		size_t n = strlen(c->first);
		if (!strcmp(c->first, "0")) return;
		if (n == 1) set(c->first, "0"); else c->first[n - 1] = 0;
	} else if (c->state == CALC_SECOND) {
		size_t n = strlen(c->second);
		if (!n) { c->op = 0; c->state = CALC_FIRST; } else c->second[n - 1] = 0;
	} else if (c->state == CALC_RESULT) { c->result[0] = 0; c->state = CALC_SECOND; }
}

static void equal(struct calc *c)
{
	if (!c->second[0] || !strcmp(c->second, "-")) return;
	if (evaluate(c, c->result)) c->state = CALC_RESULT;
}

void calc_key(struct calc *c, enum calc_key key)
{
	static const char *const digits[] = {"0", "1", "2", "3", "4", "5", "6", "7", "8", "9"};
	switch (key) {
	case CALC_POINT: insert_operand(c, "."); break;
	case CALC_SIGN: if (c->state == CALC_FIRST) flip_sign(c->first); else if (c->state == CALC_SECOND) flip_sign(c->second); break;
	case CALC_ADD: insert_operator(c, '+'); break;
	case CALC_SUB: insert_operator(c, '-'); break;
	case CALC_MUL: insert_operator(c, '*'); break;
	case CALC_DIV: insert_operator(c, '/'); break;
	case CALC_EQUAL: equal(c); break;
	case CALC_CLEAR: clear(c); break;
	case CALC_CLEAR_ALL: clear_all(c); break;
	default: if (key <= CALC_9) insert_operand(c, digits[key]); break;
	}
}

/* ---------------------------------------------------------------- shown */
const char *calc_operator(char op)
{
	return op == '+' ? "+" : op == '-' ? "\xe2\x88\x92" : op == '*' ? "\xc3\x97" : op == '/' ? "\xc3\xb7" : "";
}

/* stock resultFormat: commas every three digits of the integer part (after a minus); words ("NaN", "Error") as they
 * are; then "−" for the minus */
void calc_display(const char *plain, char *out, size_t size)
{
	char text[CALC_TEXT * 2];
	snprintf(text, sizeof text, "%s", plain);
	bool number = (text[0] >= '0' && text[0] <= '9') || (text[0] == '-' && (!text[1] || (text[1] >= '0' && text[1] <= '9')));
	if (number) {
		/* the integer part ends at the point or the exponent (stock counted an exponent in: "1,E15") */
		int whole = (int)strcspn(text, ".E"), floor = text[0] == '-' ? 1 : 0;
		for (int at = whole - 3; at > floor; at -= 3) insert_char(text, (size_t)at, ',');
	}
	size_t n = 0;
	for (const char *s = text; *s && n + 4 < size; s++) {
		if (*s == '-') { memcpy(out + n, "\xe2\x88\x92", 3); n += 3; }
		else out[n++] = *s;
	}
	out[n] = 0;
}

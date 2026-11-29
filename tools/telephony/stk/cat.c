/* SIM Toolkit proactive commands -> responses. See cat.h. C99, bounded, no allocation. */
#include "cat.h"

#include <stdio.h>
#include <string.h>
#include <time.h>

/* ------------------------------------------------------------------ GSM default alphabet -> UTF-8 */
static const uint16_t gsm7[128] = {
	'@', 0xA3, '$', 0xA5, 0xE8, 0xE9, 0xF9, 0xEC, 0xF2, 0xC7, '\n', 0xD8, 0xF8, '\r', 0xC5, 0xE5,
	0x394, '_', 0x3A6, 0x393, 0x39B, 0x3A9, 0x3A0, 0x3A8, 0x3A3, 0x398, 0x39E, 0x1B, 0xC6, 0xE6, 0xDF, 0xC9,
	' ', '!', '"', '#', 0xA4, '%', '&', '\'', '(', ')', '*', '+', ',', '-', '.', '/',
	'0', '1', '2', '3', '4', '5', '6', '7', '8', '9', ':', ';', '<', '=', '>', '?',
	0xA1, 'A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J', 'K', 'L', 'M', 'N', 'O',
	'P', 'Q', 'R', 'S', 'T', 'U', 'V', 'W', 'X', 'Y', 'Z', 0xC4, 0xD6, 0xD1, 0xDC, 0xA7,
	0xBF, 'a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'i', 'j', 'k', 'l', 'm', 'n', 'o',
	'p', 'q', 'r', 's', 't', 'u', 'v', 'w', 'x', 'y', 'z', 0xE4, 0xF6, 0xF1, 0xFC, 0xE0};

static uint16_t gsm7_ext(uint8_t c)
{
	switch (c) {
	case 0x0A: return '\f'; case 0x14: return '^'; case 0x28: return '{'; case 0x29: return '}';
	case 0x2F: return '\\'; case 0x3C: return '['; case 0x3D: return '~'; case 0x3E: return ']';
	case 0x40: return '|'; case 0x65: return 0x20AC;
	default: return ' ';
	}
}

typedef struct {
	char *p;
	size_t n, cap;
	int trunc;
} sbuf;

static void put_cp(sbuf *s, uint32_t c)
{
	char t[4];
	size_t k;
	if (c < 0x80) { t[0] = (char)c; k = 1; }
	else if (c < 0x800) { t[0] = (char)(0xC0 | c >> 6); t[1] = (char)(0x80 | (c & 0x3F)); k = 2; }
	else if (c < 0x10000) {
		t[0] = (char)(0xE0 | c >> 12); t[1] = (char)(0x80 | ((c >> 6) & 0x3F)); t[2] = (char)(0x80 | (c & 0x3F)); k = 3;
	} else {
		t[0] = (char)(0xF0 | c >> 18); t[1] = (char)(0x80 | ((c >> 12) & 0x3F));
		t[2] = (char)(0x80 | ((c >> 6) & 0x3F)); t[3] = (char)(0x80 | (c & 0x3F)); k = 4;
	}
	if (s->n + k >= s->cap) { s->trunc = 1; return; }
	memcpy(s->p + s->n, t, k);
	s->n += k;
	s->p[s->n] = 0;
}

static void put_gsm(sbuf *s, const uint8_t *v, size_t len)
{
	for (size_t i = 0; i < len; i++) {
		uint8_t c = v[i] & 0x7F;
		if (v[i] == 0xFF) break; /* padding */
		if (c == 0x1B && i + 1 < len) { put_cp(s, gsm7_ext(v[++i] & 0x7F)); continue; }
		put_cp(s, gsm7[c]);
	}
}

static void put_ucs2(sbuf *s, const uint8_t *v, size_t len)
{
	for (size_t i = 0; i + 1 < len; i += 2) {
		uint32_t c = (uint32_t)v[i] << 8 | v[i + 1];
		if (c >= 0xD800 && c <= 0xDBFF && i + 3 < len) { /* surrogate pair */
			uint32_t lo = (uint32_t)v[i + 2] << 8 | v[i + 3];
			if (lo >= 0xDC00 && lo <= 0xDFFF) { c = 0x10000 + ((c - 0xD800) << 10) + (lo - 0xDC00); i += 2; }
		}
		if (c == 0xFFFF) break;
		put_cp(s, c);
	}
}

int cat_decode_text(const uint8_t *v, size_t len, char *out, size_t cap)
{
	sbuf s = {out, 0, cap, 0};
	if (!cap) return -1;
	out[0] = 0;
	if (!len) return 0; /* null text */
	uint8_t dcs = v[0];
	v++, len--;
	int alpha = (dcs & 0xC0) == 0 ? (dcs & 0x0C) : (dcs & 0xF0) == 0xF0 ? (dcs & 0x04) : (dcs & 0x0C);
	if (alpha == 0x08) put_ucs2(&s, v, len);
	else if (alpha == 0x04) put_gsm(&s, v, len);
	else { /* packed 7-bit */
		uint8_t u[CAT_TEXT_MAX];
		size_t n = 0;
		for (size_t bit = 0; bit + 7 <= len * 8 && n < sizeof u; bit += 7) {
			size_t byte = bit / 8, sh = bit % 8;
			unsigned w = v[byte] >> sh;
			if (sh > 1 && byte + 1 < len) w |= (unsigned)v[byte + 1] << (8 - sh);
			u[n++] = (uint8_t)(w & 0x7F);
		}
		if (n && len * 8 % 7 == 0 && u[n - 1] == 0x0D) n--; /* CR fill of 7 spare bits */
		put_gsm(&s, u, n);
	}
	return s.trunc ? 1 : 0;
}

int cat_decode_alpha(const uint8_t *v, size_t len, char *out, size_t cap)
{
	sbuf s = {out, 0, cap, 0};
	if (!cap) return -1;
	out[0] = 0;
	if (!len) return 0;
	if (v[0] == 0x80) put_ucs2(&s, v + 1, len - 1);
	else if ((v[0] == 0x81 && len >= 3) || (v[0] == 0x82 && len >= 4)) {
		size_t n = v[1], o = v[0] == 0x81 ? 3 : 4;
		uint32_t base = v[0] == 0x81 ? (uint32_t)v[2] << 7 : (uint32_t)v[2] << 8 | v[3];
		for (size_t i = 0; i < n && o + i < len; i++) {
			uint8_t b = v[o + i];
			if (b & 0x80) put_cp(&s, base + (b & 0x7F));
			else if (b == 0x1B && i + 1 < n && o + i + 1 < len) { put_cp(&s, gsm7_ext(v[o + ++i] & 0x7F)); }
			else put_cp(&s, gsm7[b]);
		}
	} else put_gsm(&s, v, len);
	return s.trunc ? 1 : 0;
}

/* ------------------------------------------------------------------ parsing */
static int hexval(int c)
{
	return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
}

static int read_len(const uint8_t *b, size_t n, size_t *i, size_t *len)
{
	if (*i >= n) return -1;
	if (b[*i] < 0x80) { *len = b[(*i)++]; return 0; }
	if (b[*i] == 0x81 && *i + 1 < n && b[*i + 1] >= 0x80) { *len = b[*i + 1]; *i += 2; return 0; }
	return -1;
}

int cat_parse(const char *hex, cat_cmd *c)
{
	uint8_t b[1024];
	size_t n = 0;
	memset(c, 0, sizeof *c);
	c->duration_ms = -1;
	if (!hex) return -1;
	for (const char *p = hex; p[0] && p[1]; p += 2) {
		int hi = hexval(p[0]), lo = hexval(p[1]);
		if (hi < 0 || lo < 0 || n >= sizeof b) return -1;
		b[n++] = (uint8_t)(hi << 4 | lo);
	}
	size_t i = 0, total;
	if (n < 2 || b[i++] != 0xD0 || read_len(b, n, &i, &total) || i + total > n) return -1;
	size_t end = i + total;
	int got_details = 0;
	while (i < end) {
		uint8_t tag = b[i++] & 0x7F;
		size_t len;
		if (read_len(b, end, &i, &len) || i + len > end) return -1;
		const uint8_t *v = b + i;
		switch (tag) {
		case 0x01:
			if (len < 3) return -1;
			c->number = v[0], c->type = v[1], c->qualifier = v[2];
			got_details = 1;
			break;
		case 0x02:
			if (len >= 2) c->dest_device = v[1];
			break;
		case 0x04:
			if (len >= 2) c->duration_ms = v[1] * (v[0] == 0 ? 60000 : v[0] == 1 ? 1000 : 100);
			break;
		case 0x05:
			c->has_alpha = 1;
			c->truncated |= cat_decode_alpha(v, len, c->alpha, sizeof c->alpha) > 0;
			break;
		case 0x0D:
			c->truncated |= cat_decode_text(v, len, c->text, sizeof c->text) > 0;
			break;
		case 0x17:
			c->truncated |= cat_decode_text(v, len, c->default_text, sizeof c->default_text) > 0;
			break;
		case 0x0F:
			if (len >= 1 && c->n_items < CAT_ITEMS_MAX) {
				cat_item *it = &c->items[c->n_items++];
				it->id = v[0];
				c->truncated |= cat_decode_alpha(v + 1, len - 1, it->text, sizeof it->text) > 0;
				if (len == 1) c->n_items--; /* "null item" = remove menu marker */
			} else if (len >= 1) c->truncated = 1;
			break;
		case 0x10:
			if (len >= 1) c->default_item = v[0];
			break;
		case 0x11:
			if (len >= 2) c->min_len = v[0], c->max_len = v[1];
			break;
		case 0x19:
			for (size_t k = 0; k < len; k++)
				if (c->n_events < CAT_EVENTS_MAX) c->events[c->n_events++] = v[k];
				else c->truncated = 1;
			break;
		case 0x2D:
			if (len >= 2) { c->language[0] = (char)v[0]; c->language[1] = (char)v[1]; }
			break;
		default:
			break; /* tags we do not need */
		}
		i += len;
	}
	return got_details ? 0 : -1;
}

enum cat_action cat_policy(const cat_cmd *c)
{
	switch (c->type) {
	case CAT_SET_UP_MENU: return c->n_items ? CAT_ACT_STORE_MENU : CAT_ACT_REMOVE_MENU;
	case CAT_DISPLAY_TEXT: return CAT_ACT_UI_DISPLAY;
	case CAT_GET_INKEY: return CAT_ACT_UI_INKEY;
	case CAT_GET_INPUT: return CAT_ACT_UI_INPUT;
	case CAT_SELECT_ITEM: return c->n_items ? CAT_ACT_UI_SELECT : CAT_ACT_REJECT;
	case CAT_SET_UP_EVENT_LIST: case CAT_SET_UP_IDLE_MODE_TEXT: case CAT_LANGUAGE_NOTIFICATION:
	case CAT_PLAY_TONE: case CAT_REFRESH:
		return CAT_ACT_ACK;
	case CAT_PROVIDE_LOCAL_INFO:
		return c->qualifier == 0x03 || c->qualifier == 0x04 ? CAT_ACT_LOCAL_INFO : CAT_ACT_REJECT;
	default:
		return CAT_ACT_REJECT; /* browser, BIP channels, set up call via 1013, ... */
	}
}

int cat_event_requested(const cat_cmd *list, uint8_t ev)
{
	for (int i = 0; list && i < list->n_events; i++)
		if (list->events[i] == ev) return 1;
	return 0;
}

/* ------------------------------------------------------------------ building */
typedef struct {
	uint8_t b[600];
	size_t n;
	int over;
} obuf;

static void ob(obuf *o, uint8_t v)
{
	if (o->n < sizeof o->b) o->b[o->n++] = v;
	else o->over = 1;
}

static void ob_len(obuf *o, size_t len)
{
	if (len > 127) ob(o, 0x81);
	ob(o, (uint8_t)len);
}

static int to_hex(const obuf *o, char *hex, size_t cap)
{
	static const char d[] = "0123456789ABCDEF";
	if (o->over || cap < o->n * 2 + 1) return -1;
	for (size_t i = 0; i < o->n; i++) hex[2 * i] = d[o->b[i] >> 4], hex[2 * i + 1] = d[o->b[i] & 15];
	hex[o->n * 2] = 0;
	return (int)(o->n * 2);
}

static void tr_head(obuf *o, const cat_cmd *c, uint8_t result)
{
	ob(o, 0x81); ob(o, 3); ob(o, c->number); ob(o, c->type); ob(o, c->qualifier);
	ob(o, 0x82); ob(o, 2); ob(o, 0x82); ob(o, 0x81); /* source terminal (ME), destination UICC */
	ob(o, 0x83); ob(o, 1); ob(o, result);
}

int cat_terminal_response(const cat_cmd *c, uint8_t result, char *hex, size_t cap)
{
	obuf o = {{0}, 0, 0};
	tr_head(&o, c, result);
	return to_hex(&o, hex, cap);
}

int cat_terminal_response_unable(const cat_cmd *c, uint8_t cause, char *hex, size_t cap)
{
	obuf o = {{0}, 0, 0};
	ob(&o, 0x81); ob(&o, 3); ob(&o, c->number); ob(&o, c->type); ob(&o, c->qualifier);
	ob(&o, 0x82); ob(&o, 2); ob(&o, 0x82); ob(&o, 0x81);
	ob(&o, 0x83); ob(&o, 2); ob(&o, CAT_TERMINAL_UNABLE); ob(&o, cause);
	return to_hex(&o, hex, cap);
}

/* UTF-8 -> code points */
static size_t utf8_cps(const char *s, uint32_t *cp, size_t max)
{
	size_t n = 0;
	const unsigned char *u = (const unsigned char *)s;
	while (*u && n < max) {
		uint32_t c = *u++;
		int extra = c >= 0xF0 ? 3 : c >= 0xE0 ? 2 : c >= 0xC0 ? 1 : 0;
		if (extra) c &= 0x3F >> extra;
		while (extra-- > 0 && (*u & 0xC0) == 0x80) c = c << 6 | (*u++ & 0x3F);
		cp[n++] = c;
	}
	return n;
}

static int gsm_code(uint32_t c)
{
	for (int i = 0; i < 128; i++)
		if (gsm7[i] == c && i != 0x1B) return i;
	return -1;
}

int cat_terminal_response_text(const cat_cmd *c, const char *utf8, char *hex, size_t cap)
{
	obuf o = {{0}, 0, 0};
	uint32_t cp[256];
	size_t n = utf8_cps(utf8 ? utf8 : "", cp, 256);
	tr_head(&o, c, CAT_OK);
	ob(&o, 0x8D);
	if (c->type == CAT_GET_INKEY && (c->qualifier & 0x04)) { /* yes/no */
		ob_len(&o, 2); ob(&o, 0x04);
		ob(&o, n && (cp[0] == 'y' || cp[0] == 'Y' || cp[0] == '1') ? 0x01 : 0x00);
		return to_hex(&o, hex, cap);
	}
	int gsm_ok = !(c->qualifier & 0x02);
	for (size_t i = 0; i < n && gsm_ok; i++) gsm_ok = gsm_code(cp[i]) >= 0;
	if (gsm_ok) { /* GSM default alphabet, 8-bit unpacked */
		ob_len(&o, n + 1); ob(&o, 0x04);
		for (size_t i = 0; i < n; i++) ob(&o, (uint8_t)gsm_code(cp[i]));
	} else { /* UCS2 */
		ob_len(&o, n * 2 + 1); ob(&o, 0x08);
		for (size_t i = 0; i < n; i++) { uint32_t v = cp[i] > 0xFFFF ? 0xFFFD : cp[i]; ob(&o, (uint8_t)(v >> 8)); ob(&o, (uint8_t)v); }
	}
	return to_hex(&o, hex, cap);
}

int cat_terminal_response_item(const cat_cmd *c, uint8_t item_id, char *hex, size_t cap)
{
	obuf o = {{0}, 0, 0};
	tr_head(&o, c, CAT_OK);
	ob(&o, 0x90); ob(&o, 1); ob(&o, item_id);
	return to_hex(&o, hex, cap);
}

static uint8_t bcd_swapped(int v) { return (uint8_t)((v % 10) << 4 | (v / 10 % 10)); }

int cat_terminal_response_local_info(const cat_cmd *c, int64_t t, int tzq, const char *lang, char *hex, size_t cap)
{
	obuf o = {{0}, 0, 0};
	if (c->qualifier == 0x03) {
		time_t lt = (time_t)(t + (int64_t)tzq * 15 * 60);
		struct tm tm;
		if (!gmtime_r(&lt, &tm)) return -1;
		tr_head(&o, c, CAT_OK);
		ob(&o, 0xA6); ob(&o, 7);
		ob(&o, bcd_swapped(tm.tm_year % 100)); ob(&o, bcd_swapped(tm.tm_mon + 1)); ob(&o, bcd_swapped(tm.tm_mday));
		ob(&o, bcd_swapped(tm.tm_hour)); ob(&o, bcd_swapped(tm.tm_min)); ob(&o, bcd_swapped(tm.tm_sec));
		int q = tzq < 0 ? -tzq : tzq;
		ob(&o, (uint8_t)(bcd_swapped(q) | (tzq < 0 ? 0x08 : 0)));
	} else if (c->qualifier == 0x04 && lang && strlen(lang) >= 2) {
		tr_head(&o, c, CAT_OK);
		ob(&o, 0xAD); ob(&o, 2); ob(&o, (uint8_t)lang[0]); ob(&o, (uint8_t)lang[1]);
	} else tr_head(&o, c, CAT_BEYOND_CAPABILITIES);
	return to_hex(&o, hex, cap);
}

static int envelope(uint8_t tag, const obuf *body, char *hex, size_t cap)
{
	obuf o = {{0}, 0, 0};
	ob(&o, tag);
	ob_len(&o, body->n);
	for (size_t i = 0; i < body->n; i++) ob(&o, body->b[i]);
	return body->over ? -1 : to_hex(&o, hex, cap);
}

int cat_envelope_menu_selection(uint8_t item_id, int help, char *hex, size_t cap)
{
	obuf b = {{0}, 0, 0};
	ob(&b, 0x82); ob(&b, 2); ob(&b, 0x01); ob(&b, 0x81); /* source keypad, destination UICC */
	ob(&b, 0x90); ob(&b, 1); ob(&b, item_id);
	if (help) { ob(&b, 0x95); ob(&b, 0); }
	return envelope(0xD3, &b, hex, cap);
}

int cat_envelope_event(uint8_t ev, const char *lang, char *hex, size_t cap)
{
	obuf b = {{0}, 0, 0};
	ob(&b, 0x99); ob(&b, 1); ob(&b, ev);
	ob(&b, 0x82); ob(&b, 2); ob(&b, ev == CAT_EV_IDLE_SCREEN ? 0x02 : 0x82); ob(&b, 0x81);
	if (ev == CAT_EV_LANGUAGE) {
		if (!lang || strlen(lang) < 2) return -1;
		ob(&b, 0xAD); ob(&b, 2); ob(&b, (uint8_t)lang[0]); ob(&b, (uint8_t)lang[1]);
	}
	return envelope(0xD6, &b, hex, cap);
}

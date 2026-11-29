#include "mwi.h"
#include <string.h>

static int number(const char *s, int *out)
{
	int v = 0, digits = 0;
	if (!s) return -1;
	for (; *s >= '0' && *s <= '9'; s++, digits++) { if (v > 100000) return -1; v = v * 10 + (*s - '0'); }
	if (!digits || *s) return -1;
	*out = v;
	return 0;
}

static void reset(mwi_assembly *a) { a->used = 0; a->next = 1; a->total = 0; }

static void decode_tags(char *s)
{
	static const struct { const char *tag; char c; } map[] = {{"<ascii_13>", '\r'}, {"<ascii_10>", '\n'}, {"<ascii_34>", '"'}};
	char *out = s;
	while (*s) {
		int hit = 0;
		for (size_t i = 0; i < 3 && !hit; i++)
			if (!strncmp(s, map[i].tag, 10)) { *out++ = map[i].c; s += 10; hit = 1; }
		if (!hit) *out++ = *s++;
	}
	*out = 0;
}

int mwi_feed(mwi_assembly *a, const char *const *strings, size_t count)
{
	int v[4];
	if (!strings || count < 5 || !strings[4]) { reset(a); return -1; }
	for (int i = 0; i < 4; i++) if (number(strings[i], &v[i])) { reset(a); return -1; }
	int index = v[2], total = v[3];
	if (index == 1) reset(a);                           /* stock: the first part starts a new body */
	if (total < 1 || total > 64 || index != a->next || (a->total && total != a->total)) { reset(a); return -1; }
	size_t length = strnlen(strings[4], MWI_BODY_MAX);
	if (a->used + length >= MWI_BODY_MAX) { reset(a); return -1; }
	memcpy(a->body + a->used, strings[4], length);
	a->used += length;
	a->total = total;
	a->next = index + 1;
	if (index != total) return 0;
	a->body[a->used] = 0;
	decode_tags(a->body);
	a->next = 1; a->total = 0;                          /* body stays readable until the next feed */
	return 1;
}

static int lower(int c) { return c >= 'A' && c <= 'Z' ? c + 32 : c; }

/* Value of a header line (case-insensitive name at a line start), or NULL. */
static const char *header(const char *body, const char *name)
{
	size_t n = strlen(name);
	for (const char *line = body; line && *line; ) {
		size_t i = 0;
		while (i < n && lower((unsigned char)line[i]) == name[i]) i++;
		if (i == n) {
			const char *p = line + n;
			while (*p == ' ' || *p == '\t') p++;
			if (*p == ':') { p++; while (*p == ' ' || *p == '\t') p++; return p; }
		}
		line = strchr(line, '\n');
		if (line) line++;
	}
	return NULL;
}

int mwi_summary(const char *body)
{
	if (!body) return -2;
	const char *waiting = header(body, "messages-waiting");
	if (!waiting) return -2;
	int yes = lower((unsigned char)waiting[0]) == 'y' && lower((unsigned char)waiting[1]) == 'e' &&
		  lower((unsigned char)waiting[2]) == 's';
	if (!yes) return 0;
	const char *voice = header(body, "voice-message");
	if (!voice || *voice < '0' || *voice > '9') return -1;
	int count = 0;
	for (; *voice >= '0' && *voice <= '9'; voice++) if (count < 1000) count = count * 10 + (*voice - '0');
	if (*voice != '/') return -1;
	return count > 255 ? 255 : count > 0 ? count : -1;
}

/* flip contacts + speed dial. See contacts.h. C99, no dependencies beyond libc. */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE /* syscall() for renameat2 */
#include "contacts.h"
#include "../../platform/atomic-file/flip_sweep.h"

#include <ctype.h>
#include <errno.h>
#include <stddef.h>
#include <fcntl.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <time.h>
#include <sys/syscall.h>
#include <unistd.h>

#define HEADER "FLIPCONTACTS 1"
#define MIN_MATCH 7

struct fc_book {
	char *path;
	fc_contact *v;
	int n, cap;
	uint32_t next_id;
	struct {
		uint32_t id;
		uint8_t idx;
	} speed[FC_SPEED_LAST + 1];
	int skipped;
	int readonly; /* unknown file version: never overwrite it */
	struct {      /* the store as last read/written: detect changes by another writer (CLI import, sync) */
		int have;
		dev_t dev;
		ino_t ino;
		off_t size;
		struct timespec mtim;
	} disk;
};

static void remember_disk(fc_book *b, const struct stat *st)
{
	b->disk.have = 1;
	b->disk.dev = st->st_dev;
	b->disk.ino = st->st_ino;
	b->disk.size = st->st_size;
	b->disk.mtim = st->st_mtim;
}

static int disk_changed(const fc_book *b)
{
	struct stat st;
	if (stat(b->path, &st)) return 0; /* gone: saving recreates it */
	if (!b->disk.have) return 1;       /* created by someone else since we opened an empty book */
	return st.st_dev != b->disk.dev || st.st_ino != b->disk.ino || st.st_size != b->disk.size ||
	       st.st_mtim.tv_sec != b->disk.mtim.tv_sec || st.st_mtim.tv_nsec != b->disk.mtim.tv_nsec;
}

/* ------------------------------------------------------------------ strings */
static void copy_utf8(char *dst, size_t cap, const char *src)
{
	size_t n = 0;
	if (!src) src = "";
	while (src[n] && n < cap - 1) n++;
	if (src[n]) /* truncated: do not split a UTF-8 sequence */
		while (n > 0 && ((unsigned char)src[n] & 0xC0) == 0x80) n--;
	if (n) { /* drop an incomplete trailing sequence (input already cut by someone else) */
		size_t lead = n - 1;
		while (lead > 0 && n - lead < 4 && ((unsigned char)src[lead] & 0xC0) == 0x80) lead--;
		unsigned char c = (unsigned char)src[lead];
		size_t need = c >= 0xF0 ? 4 : c >= 0xE0 ? 3 : c >= 0xC0 ? 2 : 1;
		if (c >= 0x80 && n - lead < need) n = lead;
	}
	memcpy(dst, src, n);
	dst[n] = 0;
	for (size_t i = 0; i < n; i++) /* no control characters in stored fields */
		if ((unsigned char)dst[i] < 0x20) dst[i] = ' ';
}

static int lower(int c) { return c >= 'A' && c <= 'Z' ? c + 32 : c; }

static int name_cmp(const char *a, const char *b)
{
	for (;; a++, b++) {
		int x = lower((unsigned char)*a), y = lower((unsigned char)*b);
		if (x != y || !x) return x - y;
	}
}

static uint32_t utf8_next(const char *s, size_t len, size_t *i)
{
	const unsigned char *u = (const unsigned char *)s;
	uint32_t c = u[*i];
	int extra = c >= 0xF0 ? 3 : c >= 0xE0 ? 2 : c >= 0xC0 ? 1 : 0;
	if (c >= 0x80 && c < 0xC0) { (*i)++; return 0xFFFD; }
	if (extra) c &= 0x3F >> extra;
	(*i)++;
	while (extra-- > 0 && *i < len && (u[*i] & 0xC0) == 0x80) c = (c << 6) | (u[(*i)++] & 0x3F);
	return c;
}

/* ------------------------------------------------------------------ numbers */
char fc_t9(uint32_t cp)
{
	static const char latin1[] = "aaaaaaaceeeeiiiidnooooo-ouuuuyts" "aaaaaaaceeeeiiiidnooooo-ouuuuyty";
	static const char exta[] = "aaaaaaccccccccdd" "ddeeeeeeeeeegggg" "gggghhhhiiiiiiii" "iiiijjkkklllllll"
				   "lllnnnnnnnnnoooo" "oooorrrrrrssssss" "sstttttttuuuuuuu" "uuuuwwyyyzzzzzzs";
	static const char keys[] = "22233344455566677778889999";
	if (cp >= '0' && cp <= '9') return (char)cp;
	if (cp >= 'A' && cp <= 'Z') cp += 32;
	if (cp >= 0xC0 && cp <= 0xFF) cp = (unsigned char)latin1[cp - 0xC0];
	else if (cp >= 0x100 && cp <= 0x17F) cp = (unsigned char)exta[cp - 0x100];
	if (cp >= 'a' && cp <= 'z') return keys[cp - 'a'];
	return 0;
}

/* keep dialable characters (',' pause, ';' wait); keypad letters -> digits (1-800-FLOWERS), as AOSP normalizeNumber */
static int normalize_number(char *dst, size_t cap, const char *src)
{
	size_t n = 0;
	for (const char *s = src ? src : ""; *s && n < cap - 1; s++) {
		char c = *s;
		if (c == '+' && n == 0) dst[n++] = c;
		else if ((c >= '0' && c <= '9') || c == '*' || c == '#' || c == ',' || c == ';') dst[n++] = c;
		else if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')) dst[n++] = fc_t9((unsigned char)c); /* AOSP normalizeNumber */
	}
	dst[n] = 0;
	for (size_t i = 0; i < n; i++)
		if ((dst[i] >= '0' && dst[i] <= '9') || dst[i] == '*' || dst[i] == '#') return 0;
	return -1; /* nothing dialable */
}

int fc_normalize_number(char *dst, size_t cap, const char *src)
{
	if (!dst || cap < 2 || !src) { errno = EINVAL; return -1; }
	size_t n = 0;
	for (const char *s = src; *s; s++) {
		char c = *s, mapped = 0;
		if (c == '+' && n == 0) mapped = c;
		else if ((c >= '0' && c <= '9') || c == '*' || c == '#' || c == ',' || c == ';') mapped = c;
		else if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z')) mapped = fc_t9((unsigned char)c);
		if (!mapped) continue;
		if (n >= cap - 1) { dst[0] = 0; errno = EINVAL; return -1; }
		dst[n++] = mapped;
	}
	dst[n] = 0;
	for (size_t i = 0; i < n; i++)
		if ((dst[i] >= '0' && dst[i] <= '9') || dst[i] == '*' || dst[i] == '#') return 0;
	errno = EINVAL;
	return -1;
}

/* digits used for comparison: up to the first pause/wait; '+' kept as a flag */
static size_t cmp_digits(const char *s, char *out, size_t cap, int *plus)
{
	size_t n = 0;
	*plus = 0;
	for (; s && *s && *s != ',' && *s != ';'; s++) {
		if (*s == '+' && n == 0) *plus = 1;
		else if (((*s >= '0' && *s <= '9') || *s == '*' || *s == '#') && n < cap - 1) out[n++] = *s;
	}
	out[n] = 0;
	return n;
}

/* leftover prefix is (+|00|011) */
static int intl_prefix(const char *d, size_t len, int plus)
{
	if (plus) return len == 0;
	return (len == 2 && !strncmp(d, "00", 2)) || (len == 3 && !strncmp(d, "011", 3));
}

/* leftover prefix is (+|00|011) followed by a 1-3 digit country code */
static int intl_prefix_cc(const char *d, size_t len, int plus)
{
	size_t p = plus ? 0 : (len >= 3 && !strncmp(d, "011", 3)) ? 3 : (len >= 2 && !strncmp(d, "00", 2)) ? 2 : 99;
	if (p == 99) return 0;
	return len - p >= 1 && len - p <= 3;
}

static int trunk_prefix(const char *d, size_t len) { return len == 1 && d[0] == '0'; }

int fc_number_equal(const char *a, const char *b)
{
	char da[FC_NUMBER_MAX + 8], db[FC_NUMBER_MAX + 8];
	int pa, pb;
	size_t la = cmp_digits(a, da, sizeof da, &pa), lb = cmp_digits(b, db, sizeof db, &pb);
	if (!la || !lb) return 0;
	size_t i = la, j = lb, matched = 0;
	while (i > 0 && j > 0 && da[i - 1] == db[j - 1]) i--, j--, matched++;
	if (i == 0 && j == 0) return 1;
	if (matched < MIN_MATCH) return 0;
	if (i == 0 || j == 0) return 1; /* AOSP: one number is a suffix of the other (>= 7 digits) */
	if (intl_prefix(da, i, pa) && intl_prefix(db, j, pb)) return 1;
	if (trunk_prefix(da, i) && intl_prefix_cc(db, j, pb)) return 1;
	if (trunk_prefix(db, j) && intl_prefix_cc(da, i, pa)) return 1;
	/* NANP: "1" trunk vs "+1": 1 555 0100 000 vs +1 555 0100 000 handled by identical digits above */
	return 0;
}

/* ------------------------------------------------------------------ book */
static int by_name(const void *x, const void *y)
{
	const fc_contact *a = x, *b = y;
	int c = name_cmp(a->name, b->name);
	return c ? c : (a->id > b->id) - (a->id < b->id);
}

static void resort(fc_book *b)
{
	if (b->n > 1) qsort(b->v, (size_t)b->n, sizeof *b->v, by_name);
}

static int index_of(const fc_book *b, uint32_t id)
{
	for (int i = 0; i < b->n; i++)
		if (b->v[i].id == id) return i;
	return -1;
}

enum sanitize_kind { IMPORTED_CONTACT, STORED_CONTACT, EDITED_CONTACT };

static int sanitize_map(fc_contact *out, const fc_contact *in, const int *origin, int *moved_old,
                        enum sanitize_kind kind)
{
	int strict = kind == EDITED_CONTACT;
	memset(out, 0, sizeof *out);
	if (moved_old) for (int i = 0; i < FC_NUMBERS; i++) moved_old[i] = -1;
	if (!in || (strict && in->n_numbers > FC_NUMBERS)) { errno = EINVAL; return -1; }
	out->id = in->id;
	out->favorite = in->favorite ? 1 : 0;
	copy_utf8(out->name, sizeof out->name, in->name);
	copy_utf8(out->email, sizeof out->email, in->email);
	copy_utf8(out->note, sizeof out->note, in->note);
	if (strict && !out->name[0]) { errno = EINVAL; return -1; }
	int k = 0;
	for (int i = 0; i < in->n_numbers && i < FC_NUMBERS; i++) {
		char norm[FC_NUMBER_MAX], t = in->numbers[i].type;
		int bad = strict ? fc_normalize_number(norm, FC_NUMBER_MAX, in->numbers[i].number)
				 : normalize_number(norm, FC_NUMBER_MAX, in->numbers[i].number);
		if (bad) {
			if (strict) { errno = EINVAL; return -1; }
			continue;
		}
		/* Imported cards retain their existing loose merge rule. An editor must preserve
		 * numbers with different prefixes, pauses or extensions, including across reload. */
		int pos = 0;
		for (; pos < k; pos++) {
			const char *number = out->numbers[pos].number;
			if (kind == IMPORTED_CONTACT ? fc_number_equal(number, norm) : !strcmp(number, norm)) break;
		}
		if (pos == k) {
			strcpy(out->numbers[k].number, norm);
			out->numbers[k++].type = (t == FC_MOBILE || t == FC_HOME || t == FC_WORK) ? t : FC_OTHER;
		}
		if (moved_old && origin && origin[i] >= 0 && origin[i] < FC_NUMBERS) moved_old[origin[i]] = pos;
	}
	out->n_numbers = (uint8_t)k;
	if (!strict && !out->name[0] && k) copy_utf8(out->name, sizeof out->name, out->numbers[0].number);
	if (!out->name[0]) { errno = EINVAL; return -1; }
	return 0;
}

static int sanitize(fc_contact *out, const fc_contact *in)
{
	return sanitize_map(out, in, NULL, NULL, IMPORTED_CONTACT);
}

static int grow(fc_book *b)
{
	if (b->n < b->cap) return 0;
	if (b->n >= FC_MAX_CONTACTS) { errno = ENOSPC; return -1; }
	int cap = b->cap ? b->cap * 2 : 64;
	if (cap > FC_MAX_CONTACTS) cap = FC_MAX_CONTACTS;
	fc_contact *v = realloc(b->v, (size_t)cap * sizeof *v);
	if (!v) { errno = ENOMEM; return -1; }
	b->v = v;
	b->cap = cap;
	return 0;
}

static void remap_speed_from_prev(fc_book *b, const fc_contact *prev, const fc_contact *s)
{
	for (int k = FC_SPEED_FIRST; k <= FC_SPEED_LAST; k++) {
		if (b->speed[k].id != s->id) continue;
		int old_idx = b->speed[k].idx, next_idx = -1;
		if (old_idx >= 0 && old_idx < prev->n_numbers)
			for (int j = 0; j < s->n_numbers && next_idx < 0; j++)
				if (!strcmp(s->numbers[j].number, prev->numbers[old_idx].number)) next_idx = j;
		if (next_idx >= 0) b->speed[k].idx = (uint8_t)next_idx;
		else { b->speed[k].id = 0; b->speed[k].idx = 0; }
	}
}

/* a contact's ringtone and voicemail routing change only through their setters, never with an update or edit */
static void keep_call_settings(fc_contact *s, const fc_contact *stored)
{
	s->ringtone = stored->ringtone;
	s->voicemail = stored->voicemail;
}

uint32_t fc_add(fc_book *b, const fc_contact *c)
{
	fc_contact s;
	if (!b || !c || sanitize(&s, c) || grow(b) || b->next_id == UINT32_MAX) return 0;
	s.id = b->next_id++;
	s.ringtone = 0; s.voicemail = 0;                /* a new contact rings, with the phone's ringtone */
	b->v[b->n++] = s;
	resort(b);
	return s.id;
}

int fc_update(fc_book *b, const fc_contact *c)
{
	fc_contact s;
	int i = b && c ? index_of(b, c->id) : -1;
	if (i < 0 || sanitize_map(&s, c, NULL, NULL, STORED_CONTACT)) return -1;
	fc_contact prev = b->v[i];
	keep_call_settings(&s, &prev);
	b->v[i] = s;
	remap_speed_from_prev(b, &prev, &s);
	resort(b);
	return 0;
}

static int clone_into(fc_book *c, const fc_book *b);

static int contact_equal(const fc_contact *a, const fc_contact *b)
{
	if (a->id != b->id || a->favorite != b->favorite || a->n_numbers != b->n_numbers) return 0;
	if (strcmp(a->name, b->name) || strcmp(a->email, b->email) || strcmp(a->note, b->note)) return 0;
	for (int i = 0; i < a->n_numbers && i < FC_NUMBERS; i++)
		if (a->numbers[i].type != b->numbers[i].type || strcmp(a->numbers[i].number, b->numbers[i].number)) return 0;
	return 1;
}

uint32_t fc_edit(fc_book *b, const fc_contact *before, const fc_contact *after, const int *origin)
{
	if (!b || !after) { errno = EINVAL; return 0; }
	int idx = -1;
	if (before) {
		if (!before->id || (after->id && after->id != before->id)) { errno = EINVAL; return 0; }
		idx = index_of(b, before->id);
		if (idx < 0 || !contact_equal(&b->v[idx], before)) { errno = ESTALE; return 0; }
	} else if (after->id) {
		errno = EINVAL;
		return 0;
	}
	if (origin && after->n_numbers <= FC_NUMBERS) {
		uint8_t seen[FC_NUMBERS] = {0};
		int limit = before ? before->n_numbers : 0;
		for (int i = 0; i < after->n_numbers; i++) {
			int o = origin[i];
			if (o < -1 || o >= limit || (o >= 0 && seen[o])) { errno = EINVAL; return 0; }
			if (o >= 0) seen[o] = 1;
		}
	}
	fc_contact s;
	int moved_old[FC_NUMBERS];
	if (sanitize_map(&s, after, origin, moved_old, EDITED_CONTACT)) return 0;
	if (!before) {
		if (b->next_id == UINT32_MAX) { errno = ENOSPC; return 0; }
		if (grow(b)) return 0;
		s.id = b->next_id++;
		b->v[b->n++] = s;
		resort(b);
		return s.id;
	}
	s.id = before->id;
	keep_call_settings(&s, &b->v[idx]);
	b->v[idx] = s;
	if (origin) {
		for (int slot = FC_SPEED_FIRST; slot <= FC_SPEED_LAST; slot++) {
			if (b->speed[slot].id != s.id) continue;
			int old_idx = b->speed[slot].idx;
			int next_idx = (old_idx >= 0 && old_idx < before->n_numbers) ? moved_old[old_idx] : -1;
			if (next_idx >= 0 && next_idx < s.n_numbers) b->speed[slot].idx = (uint8_t)next_idx;
			else { b->speed[slot].id = 0; b->speed[slot].idx = 0; }
		}
	} else {
		remap_speed_from_prev(b, before, &s);
	}
	resort(b);
	return s.id;
}

uint32_t fc_save_edit(fc_book *b, const fc_contact *before, const fc_contact *after, const int *origin)
{
	fc_book w;
	if (!b) { errno = EINVAL; return 0; }
	if (clone_into(&w, b)) { errno = ENOMEM; return 0; }
	uint32_t id = fc_edit(&w, before, after, origin);
	if (!id || fc_save(&w)) {
		int e = errno;
		free(w.v);
		errno = e;
		return 0;
	}
	free(b->v);
	b->v = w.v;
	b->n = w.n;
	b->cap = w.cap;
	b->next_id = w.next_id;
	memcpy(b->speed, w.speed, sizeof b->speed);
	b->disk = w.disk;
	return id;
}

int fc_delete(fc_book *b, uint32_t id)
{
	int i = b ? index_of(b, id) : -1;
	if (i < 0) return -1;
	memmove(&b->v[i], &b->v[i + 1], (size_t)(b->n - i - 1) * sizeof *b->v);
	b->n--;
	for (int k = FC_SPEED_FIRST; k <= FC_SPEED_LAST; k++)
		if (b->speed[k].id == id) b->speed[k].id = 0;
	return 0;
}

int fc_count(const fc_book *b) { return b ? b->n : 0; }
int fc_skipped(const fc_book *b) { return b ? b->skipped : 0; }
const fc_contact *fc_at(const fc_book *b, int i) { return b && i >= 0 && i < b->n ? &b->v[i] : NULL; }

const fc_contact *fc_get(const fc_book *b, uint32_t id)
{
	int i = b ? index_of(b, id) : -1;
	return i < 0 ? NULL : &b->v[i];
}

const fc_contact *fc_lookup_number(const fc_book *b, const char *number, int *which)
{
	for (int i = 0; b && i < b->n; i++)
		for (int k = 0; k < b->v[i].n_numbers; k++)
			if (fc_number_equal(b->v[i].numbers[k].number, number)) {
				if (which) *which = k;
				return &b->v[i];
			}
	return NULL;
}

static FILE *setting(const char *folder, const char *name)
{
	char path[512];
	int n = snprintf(path, sizeof path, "%s/%s", folder, name);
	return n > 0 && (size_t)n < sizeof path ? fopen(path, "re") : NULL;
}
static int setting_int(const char *folder, const char *name)
{
	int value = 0;
	FILE *f = setting(folder, name);
	if (f) {
		if (fscanf(f, "%d", &value) != 1) value = 0;
		fclose(f);
	}
	return value;
}

enum fc_screened fc_screen(const fc_book *b, const char *folder, const char *emergency, const char *number)
{
	struct stat st;
	int known = strpbrk(number, "0123456789") != NULL;
	if (!stat(emergency, &st) && llabs((long long)time(NULL) - (long long)st.st_mtime) < 48 * 3600) return FC_RINGS;
	FILE *f = known ? setting(folder, "blocked_numbers") : NULL;
	if (f) {
		char line[64];
		int blocked = 0;
		while (!blocked && fgets(line, sizeof line, f)) {
			line[strcspn(line, "\n")] = 0;
			blocked = line[0] && fc_number_equal(line, number);
		}
		fclose(f);
		if (blocked) return FC_BLOCKED;
	}
	const fc_contact *c = known ? fc_lookup_number(b, number, NULL) : NULL;
	if (c) return c->voicemail ? FC_TO_VOICEMAIL : FC_RINGS;
	int who = b ? setting_int(folder, "call_filter") : 0;
	if (who == 2 || (who == 1 && setting_int(folder, known ? "call_filter_unknown" : "call_filter_restricted"))) return FC_BLOCKED;
	return FC_RINGS;
}

static int call_setting_set(fc_book *b, uint32_t id, int valid, size_t field, int value)
{
	int i = b ? index_of(b, id) : -1;
	if (i < 0 || !valid) { errno = EINVAL; return -1; }
	*((uint8_t *)&b->v[i] + field) = (uint8_t)value;
	return 0;
}
int fc_ringtone_set(fc_book *b, uint32_t id, int tone)
{
	return call_setting_set(b, id, tone == 0 || tone == FC_TONE_SILENT || (tone >= 1 && tone <= FC_TONE_MAX),
				offsetof(fc_contact, ringtone), tone);
}
int fc_voicemail_set(fc_book *b, uint32_t id, int on)
{
	return call_setting_set(b, id, on == 0 || on == 1, offsetof(fc_contact, voicemail), on);
}

/* ------------------------------------------------------------------ speed dial */
int fc_speed_set(fc_book *b, int slot, uint32_t id, int idx)
{
	const fc_contact *c = fc_get(b, id);
	if (slot < FC_SPEED_FIRST || slot > FC_SPEED_LAST || !c || idx < 0 || idx >= c->n_numbers) return -1;
	b->speed[slot].id = id;
	b->speed[slot].idx = (uint8_t)idx;
	return 0;
}

int fc_speed_clear(fc_book *b, int slot)
{
	if (!b || slot < FC_SPEED_FIRST || slot > FC_SPEED_LAST) return -1;
	b->speed[slot].id = 0;
	return 0;
}

uint32_t fc_speed_get(const fc_book *b, int slot, int *idx)
{
	if (!b || slot < FC_SPEED_FIRST || slot > FC_SPEED_LAST || !fc_get(b, b->speed[slot].id)) return 0;
	if (idx) *idx = b->speed[slot].idx;
	return b->speed[slot].id;
}

/* ------------------------------------------------------------------ file format */
static void put_escaped(FILE *f, const char *s)
{
	for (; *s; s++) {
		if (*s == '\\') fputs("\\\\", f);
		else if (*s == '\t') fputs("\\t", f);
		else if (*s == '\n') fputs("\\n", f);
		else fputc(*s, f);
	}
}

/* split one tab-separated field in place, unescaping; returns next or NULL at end */
static char *field(char *s, char **next)
{
	char *w = s, *r = s;
	for (; *r && *r != '\t'; r++) {
		if (*r == '\\' && r[1]) {
			r++;
			*w++ = *r == 't' ? '\t' : *r == 'n' ? '\n' : *r;
		} else *w++ = *r;
	}
	*next = *r ? r + 1 : NULL;
	*w = 0;
	return s;
}

static int parse_contact(fc_book *b, char *line)
{
	fc_contact c;
	char *next, *f[6];
	memset(&c, 0, sizeof c);
	for (int i = 0; i < 6; i++) {
		if (!line) return -1;
		f[i] = field(line, &next);
		line = next;
	}
	char *end;
	unsigned long id = strtoul(f[0], &end, 10);
	if (*end || !id || id >= UINT32_MAX || index_of(b, (uint32_t)id) >= 0) return -1;
	c.id = (uint32_t)id;
	c.favorite = f[1][0] == '1';
	copy_utf8(c.name, sizeof c.name, f[2]);
	copy_utf8(c.email, sizeof c.email, f[3]);
	copy_utf8(c.note, sizeof c.note, f[4]);
	for (char *p = f[5]; p && *p && c.n_numbers < FC_NUMBERS;) {
		char *bar = strchr(p, '|');
		if (bar) *bar = 0;
		if (p[0] && p[1] == ':') {
			c.numbers[c.n_numbers].type = p[0];
			copy_utf8(c.numbers[c.n_numbers].number, FC_NUMBER_MAX, p + 2);
			c.n_numbers++;
		}
		p = bar ? bar + 1 : NULL;
	}
	fc_contact s;
	if (sanitize_map(&s, &c, NULL, NULL, STORED_CONTACT) || grow(b)) return -1;
	b->v[b->n++] = s;
	if (s.id >= b->next_id) b->next_id = s.id + 1;
	return 0;
}

void fc_close(fc_book *b);

fc_book *fc_open(const char *path)
{
	fc_book *b = calloc(1, sizeof *b);
	if (!b) return NULL;
	b->next_id = 1;
	b->path = strdup(path ? path : "/var/lib/flip/contacts");
	if (!b->path) { free(b); return NULL; }
	FILE *f = fopen(b->path, "re");
	if (!f) {
		if (errno == ENOENT) return b; /* missing = empty book */
		int e = errno; /* unreadable: never hand out an empty book that could overwrite it */
		free(b->path);
		free(b);
		errno = e;
		return NULL;
	}
	struct stat st;
	if (!fstat(fileno(f), &st)) remember_disk(b, &st);
	char *line = NULL;
	size_t cap = 0;
	ssize_t len;
	int first = 1;
	while ((len = getline(&line, &cap, f)) >= 0) {
		while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r')) line[--len] = 0;
		if (first) {
			first = 0;
			if (strcmp(line, HEADER)) { b->readonly = 1; b->skipped++; break; }
			continue;
		}
		if (!strncmp(line, "N ", 2)) {
			unsigned long v = strtoul(line + 2, NULL, 10);
			if (v > b->next_id && v < UINT32_MAX) b->next_id = (uint32_t)v;
		} else if (!strncmp(line, "C ", 2)) {
			if (parse_contact(b, line + 2)) b->skipped++;
		} else if (!strncmp(line, "R ", 2)) {     /* a contact's ringtone and voicemail routing, after its C line */
			unsigned long id;
			int tone, voicemail = 0, i, fields = sscanf(line + 2, "%lu\t%d\t%d", &id, &tone, &voicemail);
			if (fields >= 2 && id < UINT32_MAX && (i = index_of(b, (uint32_t)id)) >= 0 && (voicemail == 0 || voicemail == 1) &&
			    ((tone >= 1 && tone <= FC_TONE_MAX) || tone == FC_TONE_SILENT || (tone == 0 && voicemail))) {
				b->v[i].ringtone = (uint8_t)tone;
				b->v[i].voicemail = (uint8_t)voicemail;
			} else b->skipped++;
		} else if (!strncmp(line, "S ", 2)) {
			int slot, idx;
			unsigned long id;
			if (sscanf(line + 2, "%d\t%lu\t%d", &slot, &id, &idx) == 3 && slot >= FC_SPEED_FIRST &&
			    slot <= FC_SPEED_LAST && idx >= 0 && idx < FC_NUMBERS && id < UINT32_MAX) {
				b->speed[slot].id = (uint32_t)id;
				b->speed[slot].idx = (uint8_t)idx;
			} else b->skipped++;
		} else if (line[0]) b->skipped++;
	}
	free(line);
	int rerr = ferror(f);
	fclose(f);
	if (rerr) {
		fc_close(b);
		errno = EIO;
		return NULL;
	}
	for (int k = FC_SPEED_FIRST; k <= FC_SPEED_LAST; k++) { /* drop dangling slots */
		const fc_contact *c = fc_get(b, b->speed[k].id);
		if (!c || b->speed[k].idx >= c->n_numbers) b->speed[k].id = 0;
	}
	resort(b);
	return b;
}

void fc_close(fc_book *b)
{
	if (!b) return;
	free(b->v);
	free(b->path);
	free(b);
}

/* A save cut short (a power cut, a crash) leaves its temporary file: its name is the book's, a dot and
 * mkstemp's six letters or digits; the next save sweeps those over a minute old (flip_sweep.h). */
#define FC_STALE_SECONDS 60
static bool book_leftover(const char *name, void *book)
{
	const char *base = strrchr(book, '/');
	base = base ? base + 1 : book;
	size_t bl = strlen(base);
	if (strncmp(name, base, bl) || name[bl] != '.' || strlen(name + bl + 1) != 6) return false;
	for (int i = 1; i <= 6; i++) if (!isalnum((unsigned char)name[bl + i])) return false;
	return true;
}

int fc_save(fc_book *b)
{
	if (!b) { errno = EINVAL; return -1; }
	if (b->readonly) { errno = EROFS; return -1; }
	if (disk_changed(b)) { errno = ESTALE; return -1; } /* reload (fc_open) and redo the change */
	size_t pl = strlen(b->path);
	char *tmp = malloc(pl + 8), *dir = strdup(b->path);
	if (!tmp || !dir) { free(tmp); free(dir); errno = ENOMEM; return -1; }
	memcpy(tmp, b->path, pl);
	memcpy(tmp + pl, ".XXXXXX", 8);
	char *slash = strrchr(dir, '/');
	if (slash == dir) slash[1] = 0;
	else if (slash) *slash = 0;
	else strcpy(dir, ".");
	mkdir(dir, 0700); /* parent may not exist on first save; EEXIST is fine */
	int rc = -1, fd = mkstemp(tmp); /* O_CREAT|O_EXCL, 0600, unpredictable name: no symlink/race games */
	if (fd >= 0) fcntl(fd, F_SETFD, FD_CLOEXEC);
	FILE *f = fd >= 0 ? fdopen(fd, "w") : NULL;
	if (f) {
		fprintf(f, "%s\nN %lu\n", HEADER, (unsigned long)b->next_id);
		for (int i = 0; i < b->n; i++) {
			const fc_contact *c = &b->v[i];
			fprintf(f, "C %lu\t%d\t", (unsigned long)c->id, c->favorite);
			put_escaped(f, c->name);
			fputc('\t', f);
			put_escaped(f, c->email);
			fputc('\t', f);
			put_escaped(f, c->note);
			fputc('\t', f);
			for (int k = 0; k < c->n_numbers; k++)
				fprintf(f, "%s%c:%s", k ? "|" : "", c->numbers[k].type, c->numbers[k].number);
			fputc('\n', f);
		}
		for (int i = 0; i < b->n; i++)
			if (b->v[i].voicemail) fprintf(f, "R %lu\t%d\t1\n", (unsigned long)b->v[i].id, b->v[i].ringtone);
			else if (b->v[i].ringtone) fprintf(f, "R %lu\t%d\n", (unsigned long)b->v[i].id, b->v[i].ringtone);
		for (int k = FC_SPEED_FIRST; k <= FC_SPEED_LAST; k++)
			if (b->speed[k].id) fprintf(f, "S %d\t%lu\t%d\n", k, (unsigned long)b->speed[k].id, b->speed[k].idx);
		struct stat st;
		int ok = fflush(f) == 0 && !ferror(f) && fsync(fileno(f)) == 0 && fstat(fileno(f), &st) == 0;
		int saved = errno;
		if (fclose(f) != 0) ok = 0;
		else if (!ok) errno = saved;
		if (ok) {
			int dfd = open(dir, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
			if (dfd >= 0) {
				/* Comparison and publication are one step for all contact writers.
				 * Keep the lock out of the file flush and avoid waiting in the UI. */
				if (flock(dfd, LOCK_EX | LOCK_NB) < 0) {
					if (errno == EWOULDBLOCK) errno = EBUSY;
				} else if (disk_changed(b)) {
					errno = ESTALE;
				} else if (rename(tmp, b->path) == 0) {
					remember_disk(b, &st);
					rc = 0;
					flip_sweep_stale(dfd, book_leftover, b->path, FC_STALE_SECONDS);
				}
				saved = errno;
				flock(dfd, LOCK_UN);
				if (!rc) while (fsync(dfd) < 0 && errno == EINTR) {}
				close(dfd);
				errno = saved;
			}
		}
	} else if (fd >= 0) close(fd);
	if (rc && fd >= 0) { int e = errno; unlink(tmp); errno = e; }
	free(tmp);
	free(dir);
	return rc;
}

/* ------------------------------------------------------------------ smart dial */
#define QMAX 32
#define NMAX FC_NAME_MAX

typedef struct {
	char key[NMAX];      /* T9 key at the first byte of each character, 0 = separator or continuation */
	uint8_t start[NMAX]; /* 1 at the first byte of each word */
	size_t len;
	const char *q;
	size_t ql;
	uint8_t failed[QMAX + 1][NMAX + 1];
	size_t first_end; /* end of the first contiguous matched run (for highlighting) */
	int jumped;       /* match needed a jump to a later word (initials-style) */
} matcher;

static size_t next_word(const matcher *m, size_t i)
{
	for (i++; i < m->len; i++)
		if (m->start[i]) return i;
	return m->len;
}

/* AOSP SmartDialNameMatcher: consume query digits along the name; separators are skipped (so a match may
 * run straight into the next word); after matching part of a word, the match may jump to a later word start. */
static int match_from(matcher *m, size_t qi, size_t ni, int inword)
{
	if (qi == m->ql) return 1;
	if (ni >= m->len || m->failed[qi][ni]) return 0;
	if (m->key[ni] == m->q[qi]) {
		size_t nx = ni + 1;
		while (nx < m->len && !m->key[nx]) nx++; /* continuation bytes and separators */
		if (match_from(m, qi + 1, nx, nx < m->len && m->start[nx] ? 0 : inword + 1)) {
			if (!m->first_end) m->first_end = ni + 1;
			return 1;
		}
	}
	if (inword > 0)
		for (size_t w = next_word(m, ni); w < m->len; w = next_word(m, w))
			if (match_from(m, qi, w, 0)) {
				m->jumped = 1;
				m->first_end = ni; /* the first run ended before this word */
				return 1;
			}
	m->failed[qi][ni] = 1;
	return 0;
}

/* returns rank 0 contiguous from the first word, 1 contiguous from a later word, 2 jumped; -1 no match */
static int name_match(const char *name, const char *q, size_t ql, fc_match *out)
{
	static matcher m; /* single-threaded GUI; avoids a 2 KB stack frame per contact */
	size_t len = strlen(name);
	if (len >= NMAX) len = NMAX - 1;
	memset(m.key, 0, sizeof m.key);
	memset(m.start, 0, sizeof m.start);
	m.len = len;
	int sep = 1;
	for (size_t i = 0; i < len;) {
		size_t at = i;
		char k = fc_t9(utf8_next(name, len, &i));
		m.key[at] = k;
		if (k && sep) m.start[at] = 1;
		sep = !k;
	}
	m.q = q;
	m.ql = ql;
	for (size_t a = 0; a <= ql; a++) memset(m.failed[a], 0, len + 1);
	for (size_t s = 0; s < len; s++) {
		if (!m.start[s] || m.key[s] != q[0]) continue;
		m.first_end = 0;
		m.jumped = 0;
		if (!match_from(&m, 0, s, 0)) continue;
		size_t end = m.first_end > s ? m.first_end : s + 1;
		while (end < len && ((unsigned char)name[end] & 0xC0) == 0x80) end++;
		out->kind = m.jumped ? 1 : 0;
		out->start = (uint16_t)s;
		out->len = (uint16_t)(end - s);
		out->number_index = 0;
		return m.jumped ? 2 : s == 0 ? 0 : 1;
	}
	return -1;
}

static int number_match(const fc_contact *c, const char *q, size_t ql, fc_match *out)
{
	for (int k = 0; k < c->n_numbers; k++) {
		const char *num = c->numbers[k].number;
		char d[FC_NUMBER_MAX];
		uint8_t pos[FC_NUMBER_MAX];
		size_t n = 0;
		for (size_t i = 0; num[i] && n < sizeof d; i++)
			if ((num[i] >= '0' && num[i] <= '9') || num[i] == '*' || num[i] == '#') { pos[n] = (uint8_t)i; d[n++] = num[i]; }
		for (size_t s = 0; s + ql <= n; s++)
			if (!memcmp(d + s, q, ql)) {
				out->kind = 2;
				out->number_index = (uint8_t)k;
				out->start = pos[s];
				out->len = (uint16_t)(pos[s + ql - 1] - pos[s] + 1);
				return 1 + (s == 0);
			}
	}
	return 0;
}

typedef struct {
	fc_match m;
	int rank;
	int order;
} ranked;

static int by_rank(const void *x, const void *y)
{
	const ranked *a = x, *b = y;
	return a->rank != b->rank ? a->rank - b->rank : a->order - b->order;
}

int fc_search_digits(const fc_book *b, const char *digits, fc_match *out, int max)
{
	char q[QMAX];
	size_t ql = 0;
	for (const char *p = digits ? digits : ""; *p && ql < QMAX; p++)
		if ((*p >= '0' && *p <= '9') || *p == '*' || *p == '#') q[ql++] = *p;
	if (!b || !ql || max <= 0) return 0;
	ranked *r = malloc((size_t)b->n * sizeof *r);
	if (!r) return 0;
	int n = 0;
	for (int i = 0; i < b->n; i++) {
		const fc_contact *c = &b->v[i];
		fc_match m = {0};
		int rank = -1;
		rank = name_match(c->name, q, ql, &m);
		if (rank < 0) {
			int nm = number_match(c, q, ql, &m);
			if (nm) rank = nm == 2 ? 3 : 4;
		}
		if (rank < 0) continue;
		m.id = c->id;
		r[n].m = m;
		r[n].rank = rank * 2 + !c->favorite;
		r[n].order = i;
		n++;
	}
	if (n > 1) qsort(r, (size_t)n, sizeof *r, by_rank);
	if (n > max) n = max;
	for (int i = 0; i < n; i++) out[i] = r[i].m;
	free(r);
	return n;
}

/* ------------------------------------------------------------------ vCard */
static int hexv(int c)
{
	return c >= '0' && c <= '9' ? c - '0' : c >= 'A' && c <= 'F' ? c - 'A' + 10 : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
}

static int has_param(const char *params, const char *what)
{
	/* params like ";TYPE=CELL,VOICE;ENCODING=QUOTED-PRINTABLE" or 2.1 bare ";CELL" (case-insensitive) */
	size_t wl = strlen(what);
	for (const char *p = params; *p; p++) {
		if (p != params && p[-1] != ';' && p[-1] != ',' && p[-1] != '=' && p[-1] != '"') continue;
		size_t i = 0;
		while (i < wl && p[i] && lower((unsigned char)p[i]) == lower((unsigned char)what[i])) i++;
		if (i == wl && (!p[i] || p[i] == ';' || p[i] == ',' || p[i] == '"')) return 1;
	}
	return 0;
}

/* decode value in place: QP, Latin-1 -> UTF-8 (bounded), vCard 3.0 backslash escapes; component = 0 for whole */
static void decode_value(char *v, size_t cap, int qp, int latin1, int unescape)
{
	char *w = v;
	for (char *r = v; *r; r++) {
		if (qp && *r == '=' && hexv((unsigned char)r[1]) >= 0 && hexv((unsigned char)r[2]) >= 0) {
			*w++ = (char)(hexv((unsigned char)r[1]) * 16 + hexv((unsigned char)r[2]));
			r += 2;
		} else if (unescape && *r == '\\' && r[1]) {
			r++;
			*w++ = (*r == 'n' || *r == 'N') ? ' ' : *r;
		} else *w++ = *r;
	}
	*w = 0;
	if (latin1) {
		char tmp[1024];
		size_t n = 0;
		for (unsigned char *p = (unsigned char *)v; *p && n + 2 < sizeof tmp; p++) {
			if (*p < 0x80) tmp[n++] = (char)*p;
			else { tmp[n++] = (char)(0xC0 | (*p >> 6)); tmp[n++] = (char)(0x80 | (*p & 0x3F)); }
		}
		tmp[n] = 0;
		copy_utf8(v, cap, tmp);
	}
}

/* 1 added, 2 merged into a saved contact, 0 nothing usable */
static int merge_or_add(fc_book *b, fc_contact *c)
{
	fc_contact s;
	if (sanitize(&s, c)) return 0;
	for (int i = 0; i < b->n; i++) {
		fc_contact *e = &b->v[i];
		if (name_cmp(e->name, s.name)) continue;
		int shared = s.n_numbers == 0;
		for (int a = 0; a < s.n_numbers && !shared; a++)
			for (int k = 0; k < e->n_numbers; k++)
				if (fc_number_equal(e->numbers[k].number, s.numbers[a].number)) { shared = 1; break; }
		if (!shared) continue;
		for (int a = 0; a < s.n_numbers; a++) {
			int have = 0;
			for (int k = 0; k < e->n_numbers; k++) have |= fc_number_equal(e->numbers[k].number, s.numbers[a].number);
			if (!have && e->n_numbers < FC_NUMBERS) e->numbers[e->n_numbers++] = s.numbers[a];
		}
		if (!e->email[0]) memcpy(e->email, s.email, sizeof e->email);
		if (!e->note[0]) memcpy(e->note, s.note, sizeof e->note);
		e->favorite |= s.favorite;
		return 2;
	}
	return fc_add(b, &s) ? 1 : 0;
}

/* byte source: memory buffer or FILE (streamed, so RAM stays at one 1 KB line whatever the file size) */
typedef struct {
	const char *buf;
	size_t len, i;
	FILE *f;
} vrd;

static int rd_get(vrd *r)
{
	if (r->f) return getc(r->f);
	return r->i < r->len ? (unsigned char)r->buf[r->i++] : EOF;
}

static int rd_peek(vrd *r)
{
	if (r->f) {
		int c = getc(r->f);
		if (c != EOF) ungetc(c, r->f);
		return c;
	}
	return r->i < r->len ? (unsigned char)r->buf[r->i] : EOF;
}

enum { LINE_CAP = 1024 };

/* one logical line: unfold (CRLF + space/tab) and QP soft breaks ('=' at end of line). 0 at end of input. */
static int read_line(vrd *r, char *line)
{
	size_t n = 0;
	int any = 0;
	line[0] = 0;
	for (;;) {
		int ch = rd_get(r);
		if (ch == EOF) return any;
		any = 1;
		if (ch == '\r' || ch == '\n') {
			if (ch == '\r' && rd_peek(r) == '\n') rd_get(r);
			int nx = rd_peek(r);
			if (nx == ' ' || nx == '\t') { rd_get(r); continue; }
			int soft = n > 0 && line[n - 1] == '=' && memchr(line, ':', n) &&
				   (strstr(line, "QUOTED-PRINTABLE") || strstr(line, "quoted-printable"));
			if (soft) { line[--n] = 0; continue; }
			return 1;
		}
		if (n < LINE_CAP - 1) { line[n++] = (char)ch; line[n] = 0; }
	}
}

static int import_core(fc_book *b, vrd *r, int *cards_out, int *merged_out)
{
	char line[LINE_CAP], name_n[FC_NAME_MAX] = "";
	fc_contact c;
	int in = 0, added = 0, cards = 0, merged = 0, first = 1;
	memset(&c, 0, sizeof c);
	while (read_line(r, line)) {
		char *l = line;
		if (first && !strncmp(l, "\xef\xbb\xbf", 3)) l += 3; /* UTF-8 BOM (Android export) */
		first = 0;
		if (!*l) continue;
		char *colon = strchr(l, ':');
		if (!colon) continue;
		*colon = 0;
		char *prop = l, *value = colon + 1;
		size_t vcap = LINE_CAP - (size_t)(value - line);
		char *dot = strchr(prop, '.');
		char *semi = strchr(prop, ';');
		if (dot && (!semi || dot < semi)) prop = dot + 1; /* item1.TEL */
		char *params = strchr(prop, ';');
		if (params) *params++ = 0;
		else params = (char *)"";
		for (char *p = prop; *p; p++) *p = (char)(*p >= 'a' && *p <= 'z' ? *p - 32 : *p);
		int qp = has_param(params, "QUOTED-PRINTABLE");
		int latin1 = has_param(params, "ISO-8859-1");
		if (!strcmp(prop, "BEGIN") && !name_cmp(value, "VCARD")) {
			memset(&c, 0, sizeof c);
			name_n[0] = 0;
			in = 1;
			cards++;
		} else if (!in) {
			continue;
		} else if (!strcmp(prop, "END")) {
			if (!c.name[0] && name_n[0]) copy_utf8(c.name, sizeof c.name, name_n);
			int m = merge_or_add(b, &c);
			added += m == 1;
			merged += m == 2;
			in = 0;
		} else if (!strcmp(prop, "FN")) {
			decode_value(value, vcap, qp, latin1, 1);
			copy_utf8(c.name, sizeof c.name, value);
		} else if (!strcmp(prop, "N") && !name_n[0]) {
			/* Family;Given;Middle;Prefix;Suffix -> "Prefix Given Middle Family Suffix" */
			char *part[5] = {0};
			int k = 0;
			part[k++] = value;
			for (char *p = value; *p && k < 5; p++)
				if (*p == ';' && (p == value || p[-1] != '\\')) { *p = 0; part[k++] = p + 1; }
			static const int order[5] = {3, 1, 2, 0, 4};
			size_t off = 0;
			for (int o = 0; o < 5; o++) {
				char *s = part[order[o]];
				if (!s) continue;
				decode_value(s, strlen(s) + 1, qp, 0, 1);
				if (!*s) continue;
				int w = snprintf(name_n + off, sizeof name_n - off, "%s%s", off ? " " : "", s);
				if (w < 0 || (size_t)w >= sizeof name_n - off) break;
				off += (size_t)w;
			}
		} else if (!strcmp(prop, "TEL") && c.n_numbers < FC_NUMBERS) {
			decode_value(value, vcap, qp, 0, 1);
			if (!strncmp(value, "tel:", 4)) value += 4;
			fc_number *t = &c.numbers[c.n_numbers];
			t->type = has_param(params, "CELL") || has_param(params, "MOBILE") ? FC_MOBILE
				  : has_param(params, "HOME") ? FC_HOME
				  : has_param(params, "WORK") ? FC_WORK : FC_OTHER;
			copy_utf8(t->number, FC_NUMBER_MAX, value);
			c.n_numbers++;
		} else if (!strcmp(prop, "CATEGORIES") || !strcmp(prop, "X-STARRED")) {
			if (has_param(value, "starred") || !name_cmp(value, "1") || !name_cmp(value, "true")) c.favorite = 1;
		} else if (!strcmp(prop, "EMAIL") && !c.email[0]) {
			decode_value(value, vcap, qp, latin1, 1);
			copy_utf8(c.email, sizeof c.email, value);
		} else if (!strcmp(prop, "NOTE") && !c.note[0]) {
			decode_value(value, vcap, qp, latin1, 1);
			copy_utf8(c.note, sizeof c.note, value);
		}
	}
	if (cards_out) *cards_out = cards;
	if (merged_out) *merged_out = merged;
	return added;
}

int fc_import_vcard(fc_book *b, const char *buf, size_t len)
{
	if (!b || !buf) return 0;
	vrd r = {buf, len, 0, NULL};
	return import_core(b, &r, NULL, NULL);
}

/* private copy of the contacts array (for dry runs and all-or-nothing file imports) */
static int clone_into(fc_book *c, const fc_book *b)
{
	memcpy(c, b, sizeof *c);
	c->v = NULL;
	c->n = c->cap = 0;
	if (!b->n) return 0;
	c->v = malloc((size_t)b->n * sizeof *c->v);
	if (!c->v) return -1;
	memcpy(c->v, b->v, (size_t)b->n * sizeof *c->v);
	c->n = c->cap = b->n;
	return 0;
}

static int import_file(fc_book *work, const char *path, int *cards, int *merged)
{
	FILE *f = fopen(path, "rbe");
	if (!f) return -1;
	vrd r = {NULL, 0, 0, f};
	int added = import_core(work, &r, cards, merged);
	int err = ferror(f);
	fclose(f);
	if (err) { errno = EIO; return -1; }
	return added;
}

static void vc_line(FILE *f, const char *prop, const char *value)
{
	/* escape per vCard 3.0 and fold at 75 octets without splitting UTF-8 sequences */
	char out[512];
	size_t n = 0;
	for (const char *p = prop; *p && n < sizeof out - 1; p++) out[n++] = *p;
	if (n < sizeof out - 1) out[n++] = ':';
	for (const char *p = value; *p && n < sizeof out - 3; p++) {
		if (*p == '\\' || *p == ',' || *p == ';') out[n++] = '\\';
		if (*p == '\n') { out[n++] = '\\'; out[n++] = 'n'; continue; }
		out[n++] = *p;
	}
	size_t col = 0;
	for (size_t i = 0; i < n; i++) {
		if (col >= 74 && ((unsigned char)out[i] & 0xC0) != 0x80) { fputs("\r\n ", f); col = 1; }
		fputc(out[i], f);
		col++;
	}
	fputs("\r\n", f);
}

int fc_export_vcard(const fc_book *b, FILE *f)
{
	if (!b || !f) return -1;
	for (int i = 0; i < b->n; i++) {
		const fc_contact *c = &b->v[i];
		char family[FC_NAME_MAX], given[FC_NAME_MAX];
		const char *sp = strrchr(c->name, ' ');
		copy_utf8(family, sizeof family, sp ? sp + 1 : c->name);
		copy_utf8(given, sizeof given, c->name);
		if (sp) given[sp - c->name] = 0;
		else given[0] = 0;
		fputs("BEGIN:VCARD\r\nVERSION:3.0\r\n", f);
		vc_line(f, "FN", c->name);
		/* N keeps its ';' separators: escape components individually */
		char ef[2 * FC_NAME_MAX], eg[2 * FC_NAME_MAX];
		size_t a = 0, g = 0;
		for (const char *p = family; *p; p++) { if (*p == ';' || *p == ',' || *p == '\\') ef[a++] = '\\'; ef[a++] = *p; }
		for (const char *p = given; *p; p++) { if (*p == ';' || *p == ',' || *p == '\\') eg[g++] = '\\'; eg[g++] = *p; }
		ef[a] = eg[g] = 0;
		fprintf(f, "N:%s;%s;;;\r\n", ef, eg);
		for (int k = 0; k < c->n_numbers; k++) {
			const char *t = c->numbers[k].type == FC_MOBILE ? "TEL;TYPE=CELL" : c->numbers[k].type == FC_HOME ? "TEL;TYPE=HOME"
					: c->numbers[k].type == FC_WORK ? "TEL;TYPE=WORK" : "TEL;TYPE=VOICE";
			fprintf(f, "%s:%s\r\n", t, c->numbers[k].number);
		}
		if (c->email[0]) vc_line(f, "EMAIL", c->email);
		if (c->note[0]) vc_line(f, "NOTE", c->note);
		if (c->favorite) fputs("CATEGORIES:starred\r\n", f); /* Google Contacts' favourite marker */
		fputs("END:VCARD\r\n", f);
	}
	return fflush(f) || ferror(f) ? -1 : b->n;
}

int fc_import_vcard_file(fc_book *b, const char *path)
{
	/* all or nothing: import into a copy, swap in only if the whole file was read */
	fc_book w;
	if (!b || !path) { errno = EINVAL; return -1; }
	if (clone_into(&w, b)) { errno = ENOMEM; return -1; }
	int added = import_file(&w, path, NULL, NULL);
	if (added < 0) { int e = errno; free(w.v); errno = e; return -1; }
	free(b->v);
	b->v = w.v;
	b->n = w.n;
	b->cap = w.cap;
	b->next_id = w.next_id;
	return added;
}

int fc_vcard_preview(const fc_book *b, const char *path, int *new_contacts, int *already)
{
	fc_book w;
	int cards = 0, merged = 0;
	if (!b || !path) { errno = EINVAL; return -1; }
	if (clone_into(&w, b)) { errno = ENOMEM; return -1; }
	int added = import_file(&w, path, &cards, &merged);
	int e = errno;
	free(w.v);
	if (added < 0) { errno = e; return -1; }
	if (new_contacts) *new_contacts = added;
	if (already) *already = merged;
	return cards;
}

/* split "dir/name" -> malloc'd dir ("." if none) */
static char *dir_of(const char *path)
{
	char *dir = strdup(path);
	if (!dir) return NULL;
	char *slash = strrchr(dir, '/');
	if (slash == dir) slash[1] = 0;
	else if (slash) *slash = 0;
	else strcpy(dir, ".");
	return dir;
}

int fc_export_vcard_file(const fc_book *b, const char *path, int replace)
{
	if (!b || !path || !*path) { errno = EINVAL; return -1; }
	size_t pl = strlen(path);
	char *tmp = malloc(pl + 8), *dir = dir_of(path);
	if (!tmp || !dir) { free(tmp); free(dir); errno = ENOMEM; return -1; }
	memcpy(tmp, path, pl);
	memcpy(tmp + pl, ".XXXXXX", 8);
	int rc = -1, n = -1, fd = mkstemp(tmp); /* same directory: O_EXCL, 0600, unpredictable */
	if (fd >= 0) {
		fcntl(fd, F_SETFD, FD_CLOEXEC);
		FILE *f = fdopen(fd, "w");
		if (!f) close(fd);
		else {
			n = fc_export_vcard(b, f);
			int ok = n >= 0 && fsync(fileno(f)) == 0;
			ok = fclose(f) == 0 && ok;
			if (ok) {
				/* publish without following or replacing anything at path (EEXIST for files, symlinks,
				 * directories); rename() (replace=1) swaps the directory entry itself, never a symlink target */
				int pub, linked = 0;
				if (replace) pub = rename(tmp, path);
				else {
#ifdef SYS_renameat2
					/* RENAME_NOREPLACE: atomic, no overwrite, works on vfat microSD (no hard links there) */
					pub = (int)syscall(SYS_renameat2, AT_FDCWD, tmp, AT_FDCWD, path, 1u);
					if (pub && (errno == ENOSYS || errno == EINVAL))
#endif
					{
						pub = link(tmp, path);
						linked = 1;
					}
				}
				if (pub == 0) {
					if (linked) unlink(tmp);
					int dfd = open(dir, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
					if (dfd >= 0) { fsync(dfd); close(dfd); }
					rc = 0;
				}
			} else if (!errno) errno = EIO;
		}
		if (rc) { int e = errno; unlink(tmp); errno = e; }
	}
	free(tmp);
	free(dir);
	return rc ? -1 : n;
}

int fc_export_contact_file(const fc_book *b, uint32_t id, const char *path)
{
	const fc_contact *c = b ? fc_get(b, id) : NULL;
	if (!c) { errno = ENOENT; return -1; }
	fc_book one = {0};                      /* a one-card view of the book: nothing is copied or changed */
	one.v = (fc_contact *)c; one.n = 1;
	return fc_export_vcard_file(&one, path, 1);
}

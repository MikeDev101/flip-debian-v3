#define _POSIX_C_SOURCE 200809L
#include "t9rules.h"

#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/* ------------------------------------------------------------------ rules */
static int is_open_p(char c) { return c == '"' || c == '\'' || c == '(' || c == '[' || c == '{'; }
static int is_close_p(char c) { return c == '"' || c == '\'' || c == ')' || c == ']' || c == '}'; }
static int is_letter(unsigned char c) { return (c | 32) >= 'a' && (c | 32) <= 'z' ? 1 : c >= 0x80; }

int t9r_caps(const char *cs, size_t off)
{
	if (!cs) return 1;
	size_t len = strlen(cs);
	if (off > len) off = len;
	size_t i = off, j;
	while (i > 0 && is_open_p(cs[i - 1])) i--;                       /* back over opening punctuation */
	j = i;
	while (j > 0 && (cs[j - 1] == ' ' || cs[j - 1] == '\t')) j--;    /* optional whitespace */
	if (j == 0 || cs[j - 1] == '\n') return 1;                      /* start of paragraph */
	if (i == j) return 0;                                            /* must be a space otherwise */
	while (j > 0 && is_close_p(cs[j - 1])) j--;                      /* back over closing punctuation */
	if (j == 0) return 0;
	char c = cs[j - 1];
	if (c != '.' && c != '?' && c != '!') return 0;
	if (c == '.')
		for (size_t k = j - 1; k-- > 0;) {                           /* abbreviation: e.g. */
			if (cs[k] == '.') return 0;
			if (!is_letter((unsigned char)cs[k])) break;
		}
	return 1;
}

int t9r_double_space(const char *cs, size_t off, long long now, long long last)
{
	if (!cs || off < 2 || off > strlen(cs) || now - last > T9R_DOUBLE_SPACE_MS || now < last) return 0;
	if (cs[off - 1] != ' ') return 0;
	size_t k = off - 1;
	while (k > 0 && is_close_p(cs[k - 1])) k--;
	if (k == 0) return 0;
	unsigned char p = (unsigned char)cs[k - 1];
	return is_letter(p) || (p >= '0' && p <= '9');
}

static char key_of(uint32_t cp)
{
	static const char keys[] = "22233344455566677778889999";
	static const char latin1[] = "aaaaaaaceeeeiiiidnooooo-ouuuuyts" "aaaaaaaceeeeiiiidnooooo-ouuuuyty";
	if (cp >= 'A' && cp <= 'Z') cp += 32;
	if (cp >= 0xC0 && cp <= 0xFF) cp = (unsigned char)latin1[cp - 0xC0];
	return cp >= 'a' && cp <= 'z' ? keys[cp - 'a'] : 0;
}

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

int t9r_signature(const char *w, char *d, size_t cap)
{
	size_t n = 0;
	const unsigned char *s = (const unsigned char *)(w ? w : "");
	if (!*s) return -1;
	while (*s) {
		char k = key_of(next_cp(&s));
		if (!k || n + 1 >= cap || n >= T9R_WORD_MAX) return -1;
		d[n++] = k;
	}
	d[n] = 0;
	return 0;
}

/* ------------------------------------------------------------------ personal words */
typedef struct {
	char word[T9R_WORD_MAX + 1];
	char sig[T9R_WORD_MAX + 1];
	unsigned count;
	unsigned long long last; /* learn sequence, for eviction */
} entry;

struct t9r_user {
	char *path;
	entry *w;
	int n;
	unsigned long long seq;
	entry *names;
	int nn;
};

static int find(const t9r_user *u, const char *word)
{
	for (int i = 0; i < u->n; i++)
		if (!strcmp(u->w[i].word, word)) return i;
	return -1;
}

static void add_word(t9r_user *u, const char *word, unsigned inc)
{
	char sig[T9R_WORD_MAX + 1];
	if (strlen(word) < 2 || t9r_signature(word, sig, sizeof sig)) return;
	int i = find(u, word);
	if (i < 0) {
		if (u->n >= T9R_MAX_WORDS) { /* evict least used, oldest first */
			int v = 0;
			for (int k = 1; k < u->n; k++)
				if (u->w[k].count < u->w[v].count || (u->w[k].count == u->w[v].count && u->w[k].last < u->w[v].last)) v = k;
			i = v;
		} else i = u->n++;
		memset(&u->w[i], 0, sizeof u->w[i]);
		snprintf(u->w[i].word, sizeof u->w[i].word, "%s", word);
		memcpy(u->w[i].sig, sig, sizeof sig);
	}
	u->w[i].count += inc;
	u->w[i].last = ++u->seq;
}

t9r_user *t9r_open(const char *path)
{
	t9r_user *u = calloc(1, sizeof *u);
	if (!u) return NULL;
	u->w = calloc(T9R_MAX_WORDS, sizeof *u->w);
	u->path = strdup(path ? path : "/var/lib/flip/t9-user.tsv");
	if (!u->w || !u->path) { t9r_close(u); return NULL; }
	FILE *f = fopen(u->path, "re");
	if (f) {
		char line[128], word[64];
		unsigned c;
		while (fgets(line, sizeof line, f))
			if (sscanf(line, "%u\t%63s", &c, word) == 2 && c > 0 && c < 1000000) add_word(u, word, c);
		fclose(f);
	}
	return u;
}

void t9r_close(t9r_user *u)
{
	if (!u) return;
	free(u->w);
	free(u->names);
	free(u->path);
	free(u);
}

int t9r_save(t9r_user *u)
{
	if (!u) { errno = EINVAL; return -1; }
	size_t pl = strlen(u->path);
	char *tmp = malloc(pl + 8);
	if (!tmp) return -1;
	memcpy(tmp, u->path, pl);
	memcpy(tmp + pl, ".XXXXXX", 8);
	int fd = mkstemp(tmp), rc = -1;
	if (fd >= 0) {
		FILE *f = fdopen(fd, "w");
		if (f) {
			fputs("# flip personal T9 words: count<TAB>word (local only)\n", f);
			for (int i = 0; i < u->n; i++) fprintf(f, "%u\t%s\n", u->w[i].count, u->w[i].word);
			int ok = fflush(f) == 0 && fsync(fileno(f)) == 0;
			ok = fclose(f) == 0 && ok;
			if (ok && rename(tmp, u->path) == 0) rc = 0;
		} else close(fd);
		if (rc) unlink(tmp);
	}
	free(tmp);
	return rc;
}

void t9r_learn_text(t9r_user *u, const char *text)
{
	if (!u || !text) return;
	const unsigned char *s = (const unsigned char *)text;
	char word[T9R_WORD_MAX * 4 + 1];
	size_t n = 0;
	int bad = 0;
	for (;;) {
		const unsigned char *at = s;
		uint32_t c = *s ? next_cp(&s) : 0;
		int letter = c && key_of(c);
		int joiner = c == '\'' && n; /* don't, it's */
		if (letter || joiner) {
			size_t k = (size_t)(s - at);
			if (n + k < sizeof word) {
				for (size_t i = 0; i < k; i++) word[n++] = (char)at[i];
				if (c >= 'A' && c <= 'Z') word[n - 1] = (char)(c + 32);
			} else bad = 1;
			continue;
		}
		if (c && ((c >= '0' && c <= '9') || c == '@' || c == '/' || c == '_')) bad = 1; /* codes, emails, URLs */
		if (n) {
			word[n] = 0;
			while (n && word[n - 1] == '\'') word[--n] = 0;
			if (!bad && !strchr(word, '\'')) add_word(u, word, 1);
			n = 0;
		}
		if (!c) break;
		if (c == ' ' || c == '\n' || c == '\t') bad = 0;
	}
}

void t9r_forget(t9r_user *u, const char *word)
{
	int i = u && word ? find(u, word) : -1;
	if (i < 0) return;
	u->w[i] = u->w[--u->n];
}

void t9r_clear(t9r_user *u) { if (u) u->n = 0; }
int t9r_count(const t9r_user *u) { return u ? u->n : 0; }

void t9r_set_names(t9r_user *u, const char *const *names, int n)
{
	if (!u) return;
	free(u->names);
	u->names = calloc((size_t)(n < T9R_MAX_NAMES ? n : T9R_MAX_NAMES) * 4 + 1, sizeof *u->names);
	u->nn = 0;
	for (int i = 0; u->names && i < n; i++) { /* every word of a display name, as written */
		const char *p = names[i];
		while (p && *p && u->nn < T9R_MAX_NAMES * 4) {
			while (*p == ' ') p++;
			const char *e = p;
			while (*e && *e != ' ') e++;
			size_t len = (size_t)(e - p);
			if (len >= 2 && len <= T9R_WORD_MAX) {
				entry *x = &u->names[u->nn];
				memcpy(x->word, p, len);
				x->word[len] = 0;
				if (!t9r_signature(x->word, x->sig, sizeof x->sig)) u->nn++;
			}
			p = e;
		}
	}
}

int t9r_candidates(const t9r_user *u, const char *digits, char out[][T9R_WORD_MAX + 1], int max)
{
	if (!u || !digits || max <= 0) return 0;
	int n = 0;
	/* personal words by count (then recency), then contact names; no duplicates (case-insensitive) */
	int used[T9R_MAX_WORDS];
	int nu = 0;
	for (;;) {
		int best = -1;
		for (int i = 0; i < u->n; i++) {
			if (strcmp(u->w[i].sig, digits)) continue;
			int taken = 0;
			for (int k = 0; k < nu; k++) taken |= used[k] == i;
			if (taken) continue;
			if (best < 0 || u->w[i].count > u->w[best].count ||
			    (u->w[i].count == u->w[best].count && u->w[i].last > u->w[best].last)) best = i;
		}
		if (best < 0 || n >= max) break;
		used[nu++] = best;
		snprintf(out[n++], T9R_WORD_MAX + 1, "%s", u->w[best].word);
	}
	for (int i = 0; i < u->nn && n < max; i++) {
		if (strcmp(u->names[i].sig, digits)) continue;
		int dup = 0;
		for (int k = 0; k < n && !dup; k++) dup = !strcasecmp(out[k], u->names[i].word);
		if (!dup) snprintf(out[n++], T9R_WORD_MAX + 1, "%s", u->names[i].word);
	}
	return n;
}

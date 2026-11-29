/* Numeric-keypad prediction. Dictionaries are sorted by signature then rank;
 * word ranks come from normal English usage, rather than alphabetical order. */
#include "t9.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <limits.h>

typedef struct { char digits[T9_MAX + 1], word[T9_MAX + 1]; unsigned rank; } Entry;
static Entry *entries;
static size_t nentries;

int t9_load(const char *path)
{
    if (entries) return (int)nentries;
    FILE *f = fopen(path, "r");
    if (!f) return -1;
    size_t cap = 0;
    char line[160];
    while (fgets(line, sizeof line, f)) {
        Entry e;
        if (line[0] == '#' || sscanf(line, "%24[2-9]\t%u\t%24[a-z]", e.digits, &e.rank, e.word) != 3)
            continue;
        if (strlen(e.digits) != strlen(e.word)) continue;
        if (nentries && strcmp(entries[nentries - 1].digits, e.digits) > 0) { fclose(f); free(entries); entries = NULL; nentries = 0; return -1; }
        if (nentries == cap) {
            cap = cap ? cap * 2 : 4096;
            Entry *p = realloc(entries, cap * sizeof *p);
            if (!p) { fclose(f); free(entries); entries = NULL; nentries = 0; return -1; }
            entries = p;
        }
        entries[nentries++] = e;
    }
    fclose(f);
    return (int)nentries;
}

void t9_reset(T9 *t) { memset(t, 0, sizeof *t); }

static void predict(T9 *t)
{
    unsigned ranks[T9_CHOICES];
    for (int i = 0; i < T9_CHOICES; i++) ranks[i] = UINT_MAX;
    t->count = t->choice = t->exact = 0;
    memset(t->choices, 0, sizeof t->choices);
    if (!t->length) return;
    size_t lo = 0, hi = nentries;
    while (lo < hi) {
        size_t mid = lo + (hi - lo) / 2;
        if (strcmp(entries[mid].digits, t->digits) < 0) lo = mid + 1;
        else hi = mid;
    }
    t->exact = lo < nentries && !strcmp(entries[lo].digits, t->digits);
    for (size_t i = lo; i < nentries; i++) {
        Entry *e = &entries[i];
        if (strncmp(e->digits, t->digits, t->length)) break;
        if (t->exact && e->digits[t->length]) break;
        char word[T9_MAX + 1];
        memcpy(word, e->word, t->length); word[t->length] = 0;
        int duplicate = 0;
        for (int k = 0; k < t->count; k++) if (!strcmp(t->choices[k], word)) duplicate = 1;
        if (duplicate) continue;
        int pos = 0;
        while (pos < t->count && ranks[pos] <= e->rank) pos++;
        if (pos >= T9_CHOICES) continue;
        int end = t->count < T9_CHOICES ? t->count++ : T9_CHOICES - 1;
        for (int k = end; k > pos; k--) { ranks[k] = ranks[k - 1]; strcpy(t->choices[k], t->choices[k - 1]); }
        ranks[pos] = e->rank; strcpy(t->choices[pos], word);
    }
    if (!t->count) {
        const char letters[] = "adgjmptw";
        for (size_t i = 0; i < t->length; i++) t->choices[0][i] = letters[t->digits[i] - '2'];
        t->choices[0][t->length] = 0;
    }
}

int t9_digit(T9 *t, int digit)
{
    if (digit < 2 || digit > 9 || t->length >= T9_MAX) return 0;
    t->digits[t->length++] = (char)('0' + digit); t->digits[t->length] = 0;
    predict(t); return 1;
}
void t9_backspace(T9 *t) { if (t->length) t->digits[--t->length] = 0; predict(t); }
void t9_next(T9 *t) { if (t->count > 0) t->choice = (t->choice + 1) % t->count; }
const char *t9_word(const T9 *t) { return t->choices[t->choice]; }

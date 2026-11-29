/* T9 editing rules + personal words. C99, bounded, no daemon. Layer over the GUI's t9.c engine.
 *
 * Capitalisation: t9r_caps() = Android TextUtils.getCapsMode(CAP_MODE_SENTENCES): capital at the start of the
 *   text or a paragraph (after '\n'), or after . ? ! + whitespace (closing quotes/brackets allowed between, opening
 *   quotes/brackets allowed after), but not after an abbreviation such as "e.g." (a word that ends with '.' and
 *   contains another '.'). Use it for T9 predictions and to put multi-tap back into "Abc" at sentence starts.
 * Double-space period: t9r_double_space() = LatinIME: a second space within 1100 ms of the first, after a letter
 *   or digit (or closing quote/bracket after one) → replace the previous space with ". " (caller deletes 1 char,
 *   inserts ". "). Never after another space/punctuation, never in numeric/password fields (caller).
 * Personal words: t9r_learn_text() from SENT messages only (never passwords/numbers), lowercase letters a–z with
 *   accents folded to their key; count-ranked, max T9R_MAX_WORDS, least-used evicted; t9r_save() atomic 0600.
 *   Contact names: t9r_set_names() (in memory, rebuilt when contacts change). t9r_candidates() returns personal
 *   and contact words for a digit sequence, best first; the engine shows them before its frequency list.
 */
#ifndef FLIP_T9RULES_H
#define FLIP_T9RULES_H
#include <stddef.h>

#define T9R_WORD_MAX 24
#define T9R_MAX_WORDS 2000
#define T9R_MAX_NAMES 2000
#define T9R_DOUBLE_SPACE_MS 1100

int t9r_caps(const char *text, size_t cursor);                       /* 1 = next letter capital */
int t9r_double_space(const char *text, size_t cursor, long long now_ms, long long last_space_ms);
int t9r_signature(const char *utf8_word, char *digits, size_t cap);   /* 0 ok, -1 not T9-typable */

typedef struct t9r_user t9r_user;
t9r_user *t9r_open(const char *path);          /* missing file = empty; NULL only on OOM */
void t9r_close(t9r_user *u);
int t9r_save(t9r_user *u);                      /* atomic; 0 ok */
void t9r_learn_text(t9r_user *u, const char *sent_message_utf8);
void t9r_forget(t9r_user *u, const char *word);
void t9r_clear(t9r_user *u);
int t9r_count(const t9r_user *u);
void t9r_set_names(t9r_user *u, const char *const *names, int n);   /* contact display names */
/* words (lowercase, or as written for names) matching digits exactly, best first; returns count */
int t9r_candidates(const t9r_user *u, const char *digits, char out[][T9R_WORD_MAX + 1], int max);
#endif

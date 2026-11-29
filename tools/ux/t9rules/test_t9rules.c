#define _POSIX_C_SOURCE 200809L
#include "t9rules.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%d: CHECK(%s)\n", __LINE__, #c); } } while (0)
static int C(const char *s) { return t9r_caps(s, strlen(s)); }
int main(void)
{
	CHECK(C("") && C("Hi.\n") && C("Done. ") && C("Really? ") && C("Wow! ") && C("Done.  ") && C("He said \"stop.\" "));
	CHECK(C("End. (") && C("End. \""));
	CHECK(!C("hello ") && !C("Done.") && !C("e.g. ") && !C("i.e. ") && !C("3.5 ") && !C("Mr ") && !C("word"));
	CHECK(C("Mr. ")); /* Android capitalises after a single-period word */
	CHECK(t9r_caps("Hi. there", 4) && !t9r_caps("Hi. there", 9));
	CHECK(t9r_double_space("Hello ", 6, 1500, 1000) && t9r_double_space("ok) ", 4, 10, 0) && t9r_double_space("at 5 ", 5, 10, 0));
	CHECK(!t9r_double_space("Hello ", 6, 3000, 1000) && !t9r_double_space("Hello. ", 7, 10, 0) && !t9r_double_space("Hello", 5, 10, 0) && !t9r_double_space(" ", 1, 10, 0));
	char sig[32];
	CHECK(!t9r_signature("Hello", sig, sizeof sig) && !strcmp(sig, "43556"));
	CHECK(!t9r_signature("Jos\xc3\xa9", sig, sizeof sig) && !strcmp(sig, "5673"));
	CHECK(t9r_signature("don't", sig, sizeof sig) == -1 && t9r_signature("", sig, sizeof sig) == -1);

	char path[] = "/tmp/t9rXXXXXX";
	int fd = mkstemp(path);
	close(fd);
	unlink(path);
	t9r_user *u = t9r_open(path);
	t9r_learn_text(u, "Shabbat shalom! Shabbat at 7, mincha 1:30 pm. Email me@example.test or go to x/y. A Ok Ok");
	char out[8][T9R_WORD_MAX + 1];
	int n = t9r_candidates(u, "7422228", out, 8);
	CHECK(n == 1 && !strcmp(out[0], "shabbat"));
	CHECK(t9r_candidates(u, "646242", out, 8) == 1);        /* mincha */
	CHECK(t9r_candidates(u, "65", out, 8) == 1 && t9r_candidates(u, "2", out, 8) == 0); /* ok; "a" too short */
	CHECK(t9r_candidates(u, "63", out, 8) == 0); /* "me" from me@example.test not learned */
	CHECK(t9r_candidates(u, "7", out, 8) == 0 && t9r_candidates(u, "76", out, 8) == 1); /* x/y skipped; pm learned */
	t9r_learn_text(u, "mincha mincha");
	t9r_learn_text(u, "nhmcha");                           /* same keys 646242, used once */
	n = t9r_candidates(u, "646242", out, 8);
	CHECK(n == 2 && !strcmp(out[0], "mincha") && !strcmp(out[1], "nhmcha"));
	const char *names[] = {"Moshe Cohen", "Mo", "Avi"};
	t9r_set_names(u, names, 3);
	n = t9r_candidates(u, "26436", out, 8);
	CHECK(n == 1 && !strcmp(out[0], "Cohen"));
	t9r_learn_text(u, "cohen");
	n = t9r_candidates(u, "26436", out, 8);
	CHECK(n == 1 && !strcmp(out[0], "cohen"));              /* no duplicate name entry */
	CHECK(t9r_save(u) == 0);
	int before = t9r_count(u);
	t9r_close(u);
	u = t9r_open(path);
	CHECK(t9r_count(u) == before && t9r_candidates(u, "646242", out, 8) == 2 && !strcmp(out[0], "mincha"));
	t9r_forget(u, "mincha");
	CHECK(t9r_candidates(u, "646242", out, 8) == 1);
	for (int i = 0; i < T9R_MAX_WORDS + 50; i++) { /* bounded */
		char w[16];
		snprintf(w, sizeof w, "w%c%c%c", 'a' + i % 26, 'a' + i / 26 % 26, 'a' + i / 676 % 26);
		t9r_learn_text(u, w);
	}
	CHECK(t9r_count(u) == T9R_MAX_WORDS);
	CHECK(t9r_candidates(u, "7422228", out, 8) == 1);        /* shabbat (count 2) survived eviction */
	t9r_clear(u);
	CHECK(t9r_count(u) == 0);
	t9r_close(u);
	unlink(path);
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}

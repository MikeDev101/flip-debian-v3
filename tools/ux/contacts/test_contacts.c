/* make -C tools/ux/contacts test   (host, ASan+UBSan; synthetic names and numbers only) */
#define _POSIX_C_SOURCE 200809L
#include "contacts.h"
#include <fcntl.h>
#include <time.h>

#include <errno.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <dirent.h>
#include <unistd.h>

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%s:%d: CHECK(%s)\n", __FILE__, __LINE__, #c); } } while (0)

static char dir[64], path[96];

static fc_contact mk(const char *name, const char *n1, const char *n2)
{
	fc_contact c;
	memset(&c, 0, sizeof c);
	snprintf(c.name, sizeof c.name, "%s", name);
	if (n1) { c.numbers[c.n_numbers].type = FC_MOBILE; snprintf(c.numbers[c.n_numbers++].number, FC_NUMBER_MAX, "%s", n1); }
	if (n2) { c.numbers[c.n_numbers].type = FC_HOME; snprintf(c.numbers[c.n_numbers++].number, FC_NUMBER_MAX, "%s", n2); }
	return c;
}

static void test_crud_and_storage(void)
{
	unlink(path);
	fc_book *b = fc_open(path);
	CHECK(b && fc_count(b) == 0);
	fc_contact c = mk("zoe Example", "+1 (555) 010-0001", NULL);
	uint32_t z = fc_add(b, &c);
	c = mk("Adam Example", "555.010.0002", "1-800-FLOWERS");
	uint32_t a = fc_add(b, &c);
	c = mk("", "5550100003", NULL); /* no name -> number as name */
	uint32_t n = fc_add(b, &c);
	c = mk("", NULL, NULL);
	CHECK(fc_add(b, &c) == 0); /* nothing at all */
	CHECK(z == 1 && a == 2 && n == 3);
	CHECK(!strcmp(fc_at(b, 0)->name, "5550100003") && !strcmp(fc_at(b, 1)->name, "Adam Example"));
	CHECK(!strcmp(fc_get(b, z)->numbers[0].number, "+15550100001"));
	CHECK(!strcmp(fc_get(b, a)->numbers[1].number, "18003569377"));
	c = *fc_get(b, a);
	snprintf(c.name, sizeof c.name, "Tab\there\nnewline \\ back");
	snprintf(c.note, sizeof c.note, "x");
	CHECK(fc_update(b, &c) == 0);
	CHECK(!strcmp(fc_get(b, a)->name, "Tab here newline \\ back"));
	/* UTF-8 truncation never splits a character */
	memset(&c, 0, sizeof c);
	for (int i = 0; i < 31; i++) memcpy(c.name + 2 * i, "\xc3\xa9", 2); /* 31 x é, then a cut-off lead byte */
	c.name[62] = (char)0xc3;
	c.name[63] = 0;
	CHECK(fc_add(b, &c));
	CHECK(fc_speed_set(b, 2, z, 0) == 0 && fc_speed_set(b, 9, a, 1) == 0);
	CHECK(fc_speed_set(b, 1, z, 0) == -1 && fc_speed_set(b, 10, z, 0) == -1 && fc_speed_set(b, 3, z, 1) == -1);
	CHECK(fc_delete(b, n) == 0 && fc_delete(b, n) == -1);
	CHECK(fc_save(b) == 0);
	fc_close(b);

	struct stat st;
	CHECK(stat(path, &st) == 0 && (st.st_mode & 0777) == 0600);
	char tmp[128];
	snprintf(tmp, sizeof tmp, "%s.tmp", path);
	CHECK(access(tmp, F_OK) != 0);

	b = fc_open(path);
	CHECK(fc_count(b) == 3 && fc_skipped(b) == 0);
	const fc_contact *e = NULL;
	for (int i = 0; i < fc_count(b); i++)
		if ((unsigned char)fc_at(b, i)->name[0] == 0xc3) e = fc_at(b, i);
	CHECK(e && strlen(e->name) == 62); /* 31 whole characters */
	int idx = -1;
	CHECK(fc_speed_get(b, 2, &idx) == z && idx == 0);
	CHECK(fc_speed_get(b, 9, &idx) == a && idx == 1);
	c = mk("New", "5550100004", NULL);
	CHECK(fc_add(b, &c) == 5); /* ids are never reused (3 was deleted, 4 is the é contact) */
	c = *fc_get(b, a);
	c.n_numbers = 1; /* removing the speed-dial number clears the slot */
	CHECK(fc_update(b, &c) == 0 && fc_speed_get(b, 9, NULL) == 0);
	CHECK(fc_delete(b, z) == 0 && fc_speed_get(b, 2, NULL) == 0);
	fc_close(b);
}

/* stock Contacts "Set ringtone": stored as R lines, kept through edits, dropped with the contact */
static void test_ringtone(void)
{
	unlink(path);
	fc_book *b = fc_open(path);
	fc_contact c = mk("Ada Example", "+15550100001", NULL);
	uint32_t a = fc_add(b, &c);
	c = mk("Bo Example", "+15550100002", NULL);
	c.ringtone = 7;                                         /* add ignores what the struct holds */
	uint32_t o = fc_add(b, &c);
	CHECK(fc_get(b, o)->ringtone == 0);
	CHECK(fc_ringtone_set(b, a, 3) == 0 && fc_get(b, a)->ringtone == 3);
	CHECK(fc_ringtone_set(b, o, FC_TONE_SILENT) == 0);
	errno = 0;
	CHECK(fc_ringtone_set(b, a, FC_TONE_MAX + 1) == -1 && errno == EINVAL && fc_get(b, a)->ringtone == 3);
	CHECK(fc_ringtone_set(b, a, -1) == -1 && fc_ringtone_set(b, 9999, 1) == -1);
	CHECK(fc_save(b) == 0);
	fc_close(b);
	b = fc_open(path);                                      /* survives the store */
	CHECK(b && fc_get(b, a)->ringtone == 3 && fc_get(b, o)->ringtone == FC_TONE_SILENT && fc_skipped(b) == 0);
	c = *fc_get(b, a);
	snprintf(c.name, sizeof c.name, "Ada Renamed");
	c.ringtone = 0;                                         /* an editor's struct never changes the tone */
	CHECK(fc_update(b, &c) == 0 && fc_get(b, a)->ringtone == 3);
	fc_contact before = *fc_get(b, a), after = before;
	snprintf(after.name, sizeof after.name, "Ada Edited");
	after.ringtone = 0;
	CHECK(fc_edit(b, &before, &after, NULL) == a && fc_get(b, a)->ringtone == 3);
	CHECK(fc_ringtone_set(b, a, 0) == 0 && fc_get(b, a)->ringtone == 0);  /* back to the phone's ringtone */
	CHECK(fc_delete(b, o) == 0 && fc_save(b) == 0);
	fc_close(b);
	FILE *f = fopen(path, "r");                             /* no R line for a default or a deleted contact */
	char line[256];
	int r_lines = 0;
	while (f && fgets(line, sizeof line, f)) r_lines += !strncmp(line, "R ", 2);
	if (f) fclose(f);
	CHECK(r_lines == 0);
	f = fopen(path, "a");                                   /* junk and dangling R lines are skipped, not fatal */
	if (f) { fputs("R 9999\t1\nR 1\t999\nR x\n", f); fclose(f); }
	b = fc_open(path);
	CHECK(b && fc_skipped(b) == 3 && fc_count(b) == 1 && fc_get(b, a)->ringtone == 0);
	fc_close(b);
}

/* stock Contacts "Route to voicemail": a third R field, kept through edits apart from the tone, readable by an
 * older reader as the tone alone */
static void test_voicemail(void)
{
	unlink(path);
	fc_book *b = fc_open(path);
	fc_contact c = mk("Ada Example", "+15550100001", NULL);
	c.voicemail = 1;                                        /* add ignores what the struct holds */
	uint32_t a = fc_add(b, &c);
	c = mk("Bo Example", "+15550100002", NULL);
	uint32_t o = fc_add(b, &c);
	CHECK(fc_get(b, a)->voicemail == 0);
	CHECK(fc_voicemail_set(b, a, 1) == 0 && fc_get(b, a)->voicemail == 1 && fc_get(b, a)->ringtone == 0);
	CHECK(fc_ringtone_set(b, o, 3) == 0 && fc_voicemail_set(b, o, 1) == 0);
	errno = 0;
	CHECK(fc_voicemail_set(b, a, 2) == -1 && errno == EINVAL && fc_voicemail_set(b, 9999, 1) == -1);
	CHECK(fc_save(b) == 0);
	fc_close(b);
	b = fc_open(path);                                      /* survives the store, the tone beside it too */
	CHECK(b && fc_get(b, a)->voicemail == 1 && fc_get(b, a)->ringtone == 0 && fc_skipped(b) == 0);
	CHECK(fc_get(b, o)->voicemail == 1 && fc_get(b, o)->ringtone == 3);
	c = *fc_get(b, a);
	snprintf(c.name, sizeof c.name, "Ada Renamed");
	c.voicemail = 0;                                        /* an editor's struct never changes the routing */
	CHECK(fc_update(b, &c) == 0 && fc_get(b, a)->voicemail == 1);
	fc_contact before = *fc_get(b, a), after = before;
	snprintf(after.name, sizeof after.name, "Ada Edited");
	after.voicemail = 0;
	CHECK(fc_edit(b, &before, &after, NULL) == a && fc_get(b, a)->voicemail == 1);
	CHECK(fc_voicemail_set(b, o, 0) == 0 && fc_get(b, o)->ringtone == 3);   /* routing off: the tone stays */
	CHECK(fc_save(b) == 0);
	fc_close(b);
	FILE *f = fopen(path, "r");                             /* "R a 0 1" (routing alone), "R o 3" (the tone alone) */
	char line[256];
	int routed = 0, toned = 0;
	while (f && fgets(line, sizeof line, f)) {
		unsigned long id;
		int tone, vm = 0, n = sscanf(line, "R %lu\t%d\t%d", &id, &tone, &vm);
		routed += n == 3 && id == a && tone == 0 && vm == 1;
		toned += n == 2 && id == o && tone == 3;
	}
	if (f) fclose(f);
	CHECK(routed == 1 && toned == 1);
	f = fopen(path, "a");                                   /* a bad routing value or a bare tone 0: skipped */
	if (f) { fputs("R 1\t0\t2\nR 2\t0\n", f); fclose(f); }
	b = fc_open(path);
	CHECK(b && fc_skipped(b) == 2 && fc_get(b, a)->voicemail == 1 && fc_get(b, o)->voicemail == 0);
	fc_close(b);
}

static void test_corrupt_and_foreign_files(void)
{
	FILE *f = fopen(path, "w");
	fputs("FLIPCONTACTS 1\nN 10\nC 4\t0\tOk Name\t\t\tm:5550100005\ngarbage\nC x\t0\tBad\t\t\tm:1\nC 4\t0\tDuplicate id\t\t\t\n"
	      "S 5\t4\t0\nS 5\t99\t0\nS 77\t4\t0\nC 6\t1\tNo numbers\t\t\t\n", f);
	fclose(f);
	fc_book *b = fc_open(path);
	CHECK(fc_count(b) == 2 && fc_skipped(b) == 4);
	CHECK(fc_speed_get(b, 5, NULL) == 0); /* the later S 5 pointing at a missing id was dropped */
	fc_contact c = mk("Next", "5550100006", NULL);
	CHECK(fc_add(b, &c) == 10);
	fc_close(b);

	f = fopen(path, "w");
	fputs("FLIPCONTACTS 2\nC 1\t0\tFuture\t\t\tm:1\n", f);
	fclose(f);
	b = fc_open(path);
	CHECK(fc_count(b) == 0);
	CHECK(fc_save(b) == -1 && errno == EROFS); /* never overwrite a newer format */
	fc_close(b);
	f = fopen(path, "r");
	char line[64] = "";
	CHECK(f && fgets(line, sizeof line, f) && !strcmp(line, "FLIPCONTACTS 2\n"));
	if (f) fclose(f);
}

static void test_number_equal(void)
{
	CHECK(fc_number_equal("+1 555 010 0000", "5550100000"));
	CHECK(fc_number_equal("+15550100000", "15550100000"));
	CHECK(fc_number_equal("+44 7700 900123", "07700 900123"));
	CHECK(fc_number_equal("0044 7700 900123", "+447700900123"));
	CHECK(fc_number_equal("011 44 7700 900123", "+44 7700 900123"));
	CHECK(fc_number_equal("5550100", "2125550100")); /* AOSP loose: >= 7-digit suffix */
	CHECK(!fc_number_equal("212 555 0100", "718 555 0100"));
	CHECK(!fc_number_equal("+44 7700 900123", "+33 7700 900123"));
	CHECK(fc_number_equal("611", "611") && !fc_number_equal("611", "1611"));
	CHECK(fc_number_equal("5550100000,1234", "5550100000"));
	CHECK(!fc_number_equal("", "") && !fc_number_equal(NULL, "1"));
	CHECK(fc_number_equal("*86", "*86"));
}

static void test_search(void)
{
	unlink(path);
	fc_book *b = fc_open(path);
	fc_contact c = mk("John Smith", "5550100011", NULL);
	uint32_t js = fc_add(b, &c);
	c = mk("Joan Smythe", "5550100012", NULL);
	uint32_t jo = fc_add(b, &c);
	c = mk("José Álvarez-Núñez", "+34 600 000 013", NULL);
	uint32_t jv = fc_add(b, &c);
	c = mk("Ann Johnson", "5550100014", NULL);
	c.favorite = 1;
	uint32_t aj = fc_add(b, &c);
	c = mk("Pizza", "2125550199", NULL);
	uint32_t pz = fc_add(b, &c);
	fc_match m[8];
	int n = fc_search_digits(b, "5646", m, 8); /* john */
	CHECK(n == 2 && m[0].id == js && m[0].kind == 0 && m[0].start == 0 && m[0].len == 4 && m[1].id == aj);
	n = fc_search_digits(b, "76484", m, 8); /* smith */
	CHECK(n >= 1 && m[0].id == js && m[0].start == 5 && m[0].len == 5);
	n = fc_search_digits(b, "57", m, 8); /* initials J S */
	int seen_js = 0, seen_jo = 0;
	for (int i = 0; i < n; i++) { seen_js |= m[i].id == js && m[i].kind == 1; seen_jo |= m[i].id == jo; }
	CHECK(seen_js && seen_jo);
	n = fc_search_digits(b, "564676", m, 8); /* "johnsm" straight across the space; "Johnso" in Ann Johnson ranks after */
	CHECK(n == 2 && m[0].id == js && m[0].kind == 0 && m[1].id == aj);
	n = fc_search_digits(b, "5673", m, 8); /* José */
	CHECK(n == 1 && m[0].id == jv && m[0].len == 5);
	n = fc_search_digits(b, "686", m, 8); /* Núñez after a hyphen */
	CHECK(n == 1 && m[0].id == jv);
	n = fc_search_digits(b, "0199", m, 8); /* number substring */
	CHECK(n == 1 && m[0].id == pz && m[0].kind == 2 && m[0].number_index == 0 && m[0].start == 6 && m[0].len == 4);
	n = fc_search_digits(b, "555", m, 2);
	CHECK(n == 2);
	n = fc_search_digits(b, "-- ", m, 8);
	CHECK(n == 0);
	int which = -1;
	CHECK(fc_lookup_number(b, "+1 555-010-0014", &which) == fc_get(b, aj) && which == 0);
	CHECK(fc_lookup_number(b, "+15550100099", NULL) == NULL);
	CHECK(fc_t9(0x00E9) == '3' && fc_t9(0x0141) == '5' && fc_t9('Z') == '9' && fc_t9(0x05D0) == 0);
	fc_close(b);
}

static void test_vcard(void)
{
	unlink(path);
	fc_book *b = fc_open(path);
	const char *v =
	    "BEGIN:VCARD\r\nVERSION:2.1\r\nN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Exam=C3=A9ple;Ren=\r\n=C3=A9;;;\r\n"
	    "TEL;CELL;PREF:+1 555 010 0021\r\nTEL;HOME:555-010-0022\r\nEND:VCARD\r\n"
	    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Comma\\, Semi\\; Back\\\\slash\r\nitem1.TEL;TYPE=WORK,VOICE:555 010 0023\r\n"
	    "NOTE:line one\\nline two that is folded \r\n across lines\r\nEMAIL;TYPE=INTERNET:a@example.test\r\n"
	    "PHOTO;ENCODING=b;TYPE=JPEG:";
	char *big = malloc(200000);
	size_t vl = strlen(v), off = 0;
	memcpy(big, v, vl);
	off = vl;
	for (int i = 0; i < 1000; i++) { memcpy(big + off, "QUFBQUFBQUFB\r\n ", 15); off += 15; }
	const char *rest = "QQ==\r\nEND:VCARD\r\n"
			   "BEGIN:VCARD\nVERSION:4.0\nFN;CHARSET=ISO-8859-1:Fran\xe7ois\nTEL;VALUE=uri;TYPE=cell:tel:+33-6-00-00-00-24\nEND:VCARD\n"
			   "BEGIN:VCARD\r\nFN:René Examéple\r\nTEL:+15550100021\r\nTEL:5550100025\r\nEND:VCARD\r\n"
			   "junk outside\r\nEND:VCARD\r\n";
	memcpy(big + off, rest, strlen(rest));
	off += strlen(rest);
	int added = fc_import_vcard(b, big, off);
	CHECK(added == 3);
	CHECK(fc_count(b) == 3);
	const fc_contact *r = fc_lookup_number(b, "5550100021", NULL);
	CHECK(r && !strcmp(r->name, "René Examéple") && r->n_numbers == 3 && r->numbers[0].type == FC_MOBILE &&
	      r->numbers[1].type == FC_HOME);
	const fc_contact *s = fc_lookup_number(b, "5550100023", NULL);
	CHECK(s && !strcmp(s->name, "Comma, Semi; Back\\slash") && s->numbers[0].type == FC_WORK &&
	      !strcmp(s->email, "a@example.test") && !strcmp(s->note, "line one line two that is folded across lines"));
	const fc_contact *fr = fc_lookup_number(b, "+33600000024", NULL);
	CHECK(fr && !strcmp(fr->name, "Fran\xc3\xa7ois") && fr->numbers[0].type == FC_MOBILE);
	free(big);

	/* export -> import into an empty book gives the same contacts */
	char *out = NULL;
	size_t outlen = 0;
	FILE *mf = open_memstream(&out, &outlen);
	CHECK(fc_export_vcard(b, mf) == 3);
	fclose(mf);
	fc_book *b2 = fc_open("/nonexistent-dir-for-test/contacts");
	CHECK(fc_import_vcard(b2, out, outlen) == 3);
	for (int i = 0; i < 3; i++) {
		const fc_contact *x = fc_at(b, i), *y = fc_at(b2, i);
		CHECK(!strcmp(x->name, y->name) && x->n_numbers == y->n_numbers && !strcmp(x->note, y->note) &&
		      !strcmp(x->email, y->email));
		for (int k = 0; k < x->n_numbers && k < y->n_numbers; k++)
			CHECK(!strcmp(x->numbers[k].number, y->numbers[k].number) && x->numbers[k].type == y->numbers[k].type);
	}
	CHECK(fc_import_vcard(b2, out, outlen) == 0); /* re-import merges, no duplicates */
	CHECK(fc_count(b2) == 3);
	free(out);
	fc_close(b2);

	/* one contact as a file for Share: exactly that card, private, replaces an older share, unknown id refused */
	char one[] = "/tmp/fc-share-XXXXXX";
	int ofd = mkstemp(one);
	CHECK(ofd >= 0);
	close(ofd);
	const fc_contact *second = fc_at(b, 1);
	CHECK(fc_export_contact_file(b, second->id, one) == 1);
	struct stat shared;
	CHECK(!stat(one, &shared) && (shared.st_mode & 0777) == 0600);
	fc_book *b3 = fc_open("/nonexistent-dir-for-test/contacts");
	CHECK(fc_import_vcard_file(b3, one) == 1 && fc_count(b3) == 1 && !strcmp(fc_at(b3, 0)->name, second->name) &&
	      fc_at(b3, 0)->n_numbers == second->n_numbers);
	fc_close(b3);
	CHECK(fc_export_contact_file(b, fc_at(b, 0)->id, one) == 1); /* replaces the previous share */
	errno = 0;
	CHECK(fc_export_contact_file(b, 0xfffffff0u, one) == -1 && errno == ENOENT);
	CHECK(fc_count(b) == 3); /* the book is untouched */
	unlink(one);
	fc_close(b);
}

static void test_android_exports(void)
{
	/* shapes of real exports: Android Contacts (2.1, BOM, QP Hebrew, photo), Google Contacts (3.0, starred,
	 * duplicate number, labelled item), iPhone (3.0, type=pref, CRLF) -- synthetic names/numbers */
	const char *android =
	    "\xef\xbb\xbf" "BEGIN:VCARD\r\nVERSION:2.1\r\nN:Example;Avi;;;\r\nFN:Avi Example\r\nTEL;CELL:+1 555-010-0031\r\n"
	    "TEL;HOME:(555) 010-0032\r\nTEL;X-Shabbos:555-010-0034\r\nEMAIL;HOME:avi@example.test\r\n"
	    "X-ANDROID-CUSTOM:vnd.android.cursor.item/nickname;Av;1;;;;;;;;;;;;;\r\n"
	    "PHOTO;ENCODING=BASE64;JPEG:/9j/4AAQSkZJRgABAQAAAQABAAD\r\n DAwKCwsLCw==\r\n\r\nEND:VCARD\r\n"
	    "BEGIN:VCARD\r\nVERSION:2.1\r\nN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:=D7=9B=D7=94=D7=9F;=D7=9E=D7=A9=D7=94;;;\r\n"
	    "FN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:=D7=9E=D7=A9=D7=94=20=D7=9B=D7=94=D7=9F\r\nTEL;CELL;PREF:0501234567\r\n"
	    "NOTE;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:=D7=90=0A=\r\n=D7=91\r\nEND:VCARD\r\n";
	const char *google = "BEGIN:VCARD\nVERSION:3.0\nPRODID:-//Google Inc//Google Contacts//EN\nN:Example;Dana;;;\n"
			     "FN:Dana Example\nTEL;TYPE=CELL:+15550100041\nTEL;TYPE=CELL:+1 555-010-0041\nitem1.TEL:+15550100042\n"
			     "item1.X-ABLabel:Shul\nADR;TYPE=HOME:;;1 Example St;City;NY;10000;US\nCATEGORIES:myContacts,starred\nEND:VCARD\n";
	const char *iphone = "BEGIN:VCARD\r\nVERSION:3.0\r\nPRODID:-//Apple Inc.//iPhone OS 17.0//EN\r\nN:Example;Lea;;;\r\n"
			     "FN:Lea Example\r\nitem1.TEL;type=pref:(555) 010-0051\r\nTEL;type=CELL;type=VOICE:555 010 0052\r\nEND:VCARD\r\n";
	unlink(path);
	fc_book *b = fc_open(path);
	CHECK(fc_import_vcard(b, android, strlen(android)) == 2);
	CHECK(fc_import_vcard(b, google, strlen(google)) == 1);
	CHECK(fc_import_vcard(b, iphone, strlen(iphone)) == 1);
	const fc_contact *a = fc_lookup_number(b, "5550100031", NULL);
	CHECK(a && !strcmp(a->name, "Avi Example") && a->n_numbers == 3 && !strcmp(a->email, "avi@example.test"));
	const fc_contact *h = fc_lookup_number(b, "0501234567", NULL);
	CHECK(h && !strcmp(h->name, "\xd7\x9e\xd7\xa9\xd7\x94 \xd7\x9b\xd7\x94\xd7\x9f") && !strcmp(h->note, "\xd7\x90 \xd7\x91"));
	const fc_contact *d = fc_lookup_number(b, "+15550100042", NULL);
	CHECK(d && d->n_numbers == 2 && d->favorite); /* duplicate dropped, starred kept */
	const fc_contact *l = fc_lookup_number(b, "5550100052", NULL);
	CHECK(l && l->n_numbers == 2 && l->numbers[1].type == FC_MOBILE);
	FILE *f = fopen(path, "w"); /* file import path */
	fputs(google, f);
	fclose(f);
	fc_book *b2 = fc_open("/nonexistent-dir-for-test/contacts");
	int nw = -1, al = -1;
	CHECK(fc_vcard_preview(b2, path, &nw, &al) == 1 && nw == 1 && al == 0 && fc_count(b2) == 0);
	CHECK(fc_import_vcard_file(b2, path) == 1 && fc_import_vcard_file(b2, "/nonexistent.vcf") == -1);
	CHECK(fc_vcard_preview(b2, path, &nw, &al) == 1 && nw == 0 && al == 1 && fc_count(b2) == 1);
	CHECK(fc_vcard_preview(b2, "/nonexistent.vcf", &nw, &al) == -1);
	fc_close(b2);
	fc_close(b);
}

static long maxrss_kb(void)
{
	struct rusage u;
	getrusage(RUSAGE_SELF, &u);
	return u.ru_maxrss;
}

static void test_store_failure_cases(void)
{
	/* 1. unreadable store -> NULL, never an empty book that could overwrite it */
	char p2[160];
	snprintf(p2, sizeof p2, "%s/isdir", dir);
	mkdir(p2, 0700);
	errno = 0;
	CHECK(fc_open(p2) == NULL && errno != 0);
	if (geteuid() != 0) {
		snprintf(p2, sizeof p2, "%s/noperm", dir);
		FILE *f = fopen(p2, "w");
		fputs("FLIPCONTACTS 1\n", f);
		fclose(f);
		chmod(p2, 0);
		CHECK(fc_open(p2) == NULL && errno == EACCES);
	}

	/* 2. save: no fixed .tmp (a planted symlink is not followed), no temp files left */
	unlink(path);
	char victim[160], link[200];
	snprintf(victim, sizeof victim, "%s/victim", dir);
	FILE *v = fopen(victim, "w");
	fputs("untouched\n", v);
	fclose(v);
	snprintf(link, sizeof link, "%s.tmp", path);
	unlink(link);
	CHECK(symlink(victim, link) == 0);
	fc_book *b = fc_open(path);
	fc_contact c = mk("Fav Example", "5550100061", NULL);
	c.favorite = 1;
	CHECK(fc_add(b, &c));
	CHECK(fc_save(b) == 0);
	v = fopen(victim, "r");
	char buf[32] = "";
	CHECK(v && fgets(buf, sizeof buf, v) && !strcmp(buf, "untouched\n"));
	if (v) fclose(v);
	unlink(link);
	char sub[160];
	snprintf(sub, sizeof sub, "%s/sub", dir);
	DIR *d = opendir(sub);
	int stray = 0;
	for (struct dirent *e; d && (e = readdir(d));) stray += strstr(e->d_name, "contacts.") != NULL;
	if (d) closedir(d);
	CHECK(stray == 0);

	/* 3. favourites survive export -> import; merge keeps the star; write errors are reported */
	char *out = NULL;
	size_t outlen = 0;
	FILE *mf = open_memstream(&out, &outlen);
	CHECK(fc_export_vcard(b, mf) == 1);
	fclose(mf);
	CHECK(strstr(out, "CATEGORIES:starred") != NULL);
	fc_book *b2 = fc_open("/nonexistent-dir-for-test/contacts");
	CHECK(fc_import_vcard(b2, out, outlen) == 1 && fc_at(b2, 0)->favorite);
	c = *fc_at(b2, 0);
	c.favorite = 0;
	fc_update(b2, &c);
	CHECK(fc_import_vcard(b2, out, outlen) == 0 && fc_at(b2, 0)->favorite); /* merge adds the star */
	free(out);
	FILE *full = fopen("/dev/full", "w");
	if (full) {
		CHECK(fc_export_vcard(b2, full) == -1);
		fclose(full);
	}
	fc_close(b2);

	/* 4. streaming: a photo-heavy 16 MB export does not need file-sized RAM; read errors change nothing */
	char big[160];
	snprintf(big, sizeof big, "%s/big.vcf", dir);
	FILE *f = fopen(big, "w");
	for (int k = 0; k < 40; k++) {
		fprintf(f, "BEGIN:VCARD\r\nVERSION:2.1\r\nFN:Photo Person %d\r\nTEL;CELL:555010%04d\r\n"
			   "PHOTO;ENCODING=BASE64;JPEG:", k, k);
		for (int i = 0; i < 5600; i++) fputs("QUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFBQUFB\r\n ", f);
		fputs("QQ==\r\n\r\nEND:VCARD\r\n", f);
	}
	fclose(f);
	struct stat st;
	stat(big, &st);
	CHECK(st.st_size > 16 * 1000 * 1000);
	long before = maxrss_kb();
	int nw = -1, al = -1;
	CHECK(fc_vcard_preview(b, big, &nw, &al) == 40 && nw == 40 && al == 0 && fc_count(b) == 1);
	CHECK(fc_import_vcard_file(b, big) == 40 && fc_count(b) == 41);
	long grew = maxrss_kb() - before;
	CHECK(grew < 4096); /* KB; ASan inflates RSS, still far below the 16 MB file */
	CHECK(fc_vcard_preview(b, big, &nw, &al) == 40 && nw == 0 && al == 40);
	int n0 = fc_count(b);
	errno = 0;
	CHECK(fc_import_vcard_file(b, sub) == -1 && fc_count(b) == n0); /* directory: read error, book unchanged */
	fc_close(b);
	unlink(big);
}

static int count_prefix(const char *d, const char *prefix)
{
	DIR *dd = opendir(d);
	int n = 0;
	for (struct dirent *e; dd && (e = readdir(dd));) n += !strncmp(e->d_name, prefix, strlen(prefix));
	if (dd) closedir(dd);
	return n;
}

static void test_export_file(void)
{
	char ex[160], victim[160], lnk[160], sub2[160];
	snprintf(ex, sizeof ex, "%s/Contacts-1.vcf", dir);
	snprintf(victim, sizeof victim, "%s/victim2", dir);
	snprintf(lnk, sizeof lnk, "%s/Contacts-link.vcf", dir);
	snprintf(sub2, sizeof sub2, "%s/adir.vcf", dir);
	fc_book *b = fc_open("/nonexistent-dir-for-test/contacts");
	fc_contact c = mk("Export Example", "5550100071", "5550100072");
	c.favorite = 1;
	fc_add(b, &c);
	c = mk("Second Example", "5550100073", NULL);
	fc_add(b, &c);
	unlink(ex);
	CHECK(fc_export_vcard_file(b, ex, 0) == 2);
	struct stat st;
	CHECK(lstat(ex, &st) == 0 && S_ISREG(st.st_mode) && (st.st_mode & 0777) == 0600);
	/* existing target: EEXIST, untouched */
	time_t before = st.st_mtime;
	off_t size = st.st_size;
	errno = 0;
	CHECK(fc_export_vcard_file(b, ex, 0) == -1 && errno == EEXIST);
	CHECK(stat(ex, &st) == 0 && st.st_size == size && st.st_mtime == before);
	/* symlink destination: EEXIST, the target is never written */
	FILE *v = fopen(victim, "w");
	fputs("untouched\n", v);
	fclose(v);
	unlink(lnk);
	CHECK(symlink(victim, lnk) == 0);
	errno = 0;
	CHECK(fc_export_vcard_file(b, lnk, 0) == -1 && errno == EEXIST);
	CHECK(fc_export_vcard_file(b, lnk, 1) == 2); /* replace: the link itself is replaced */
	CHECK(lstat(lnk, &st) == 0 && S_ISREG(st.st_mode));
	char buf[32] = "";
	v = fopen(victim, "r");
	CHECK(v && fgets(buf, sizeof buf, v) && !strcmp(buf, "untouched\n"));
	if (v) fclose(v);
	/* directory destination */
	mkdir(sub2, 0700);
	errno = 0;
	CHECK(fc_export_vcard_file(b, sub2, 0) == -1 && errno == EEXIST);
	/* unwritable location / full device: error, nothing left behind */
	CHECK(fc_export_vcard_file(b, "/nonexistent-dir-for-test/x.vcf", 0) == -1);
	if (geteuid() != 0) CHECK(fc_export_vcard_file(b, "/dev/full", 0) == -1);
	FILE *full = fopen("/dev/full", "w");
	if (full) { CHECK(fc_export_vcard(b, full) == -1); fclose(full); }
	CHECK(count_prefix(dir, "Contacts-1.vcf.") == 0 && count_prefix(dir, "Contacts-link.vcf.") == 0);
	/* round trip: same contacts, favourite kept */
	fc_book *r = fc_open("/nonexistent-dir-for-test/contacts");
	CHECK(fc_import_vcard_file(r, ex) == 2 && fc_count(r) == 2);
	for (int i = 0; i < 2; i++) {
		const fc_contact *x = fc_at(b, i), *y = fc_at(r, i);
		CHECK(!strcmp(x->name, y->name) && x->n_numbers == y->n_numbers && x->favorite == y->favorite);
	}
	fc_close(r);
	fc_close(b);
}

static void test_concurrent_writer(void)
{
	char p3[160];
	snprintf(p3, sizeof p3, "%s/shared", dir);
	unlink(p3);
	fc_book *gui = fc_open(p3), *cli = fc_open(p3);
	fc_contact c = mk("From CLI", "5550100081", NULL);
	fc_add(cli, &c);
	CHECK(fc_save(cli) == 0);
	c = mk("From GUI", "5550100082", NULL);
	fc_add(gui, &c);
	errno = 0;
	CHECK(fc_save(gui) == -1 && errno == ESTALE); /* would have erased "From CLI" */
	fc_close(gui);
	gui = fc_open(p3);
	CHECK(fc_count(gui) == 1);
	fc_add(gui, &c);
	CHECK(fc_save(gui) == 0);
	CHECK(fc_save(gui) == 0); /* own save remembered: no false ESTALE */
	c = mk("CLI again", "5550100083", NULL);
	fc_add(cli, &c);
	CHECK(fc_save(cli) == -1 && errno == ESTALE); /* cli's view is now stale too */
	fc_close(cli);
	fc_close(gui);
	fc_book *r = fc_open(p3);
	CHECK(fc_count(r) == 2);
	fc_close(r);
}

static void test_edit_and_speed_remap(void)
{
	char norm[FC_NUMBER_MAX];
	CHECK(fc_normalize_number(norm, sizeof norm, "+1 (555) 010-0301") == 0 && !strcmp(norm, "+15550100301"));
	CHECK(fc_normalize_number(norm, sizeof norm, "1-800-FLOWERS,9") == 0 && !strcmp(norm, "18003569377,9"));
	errno = 0;
	CHECK(fc_normalize_number(norm, sizeof norm, "+") == -1 && errno == EINVAL);
	CHECK(fc_normalize_number(norm, sizeof norm, "---") == -1 && fc_normalize_number(norm, sizeof norm, ",,;") == -1);
	CHECK(fc_normalize_number(norm, 5, "12345") == -1 && errno == EINVAL);

	char ep[160];
	snprintf(ep, sizeof ep, "%s/edit-store", dir);
	unlink(ep);
	fc_book *b = fc_open(ep);
	fc_contact c = {0};
	snprintf(c.name, sizeof c.name, "Quad Contact");
	const char *quad[4] = {"+15550100301", "+15550100399", "+15550100302", "+15550100303"};
	for (int i = 0; i < 4; i++) {
		c.numbers[i].type = i == 1 ? FC_HOME : i == 2 ? FC_WORK : FC_MOBILE;
		snprintf(c.numbers[i].number, FC_NUMBER_MAX, "%s", quad[i]);
	}
	c.n_numbers = 4;
	uint32_t q = fc_add(b, &c);
	CHECK(q != 0);
	CHECK(fc_speed_set(b, 2, q, 0) == 0 && fc_speed_set(b, 3, q, 1) == 0 &&
	      fc_speed_set(b, 5, q, 2) == 0 && fc_speed_set(b, 6, q, 3) == 0);
	CHECK(fc_save(b) == 0);

	/* Retained positions a, a, b, c: sanitize compacts to [a, b, c]; slot 5 (for b) must move to 1 (b), never 2 (c). */
	fc_contact before = *fc_get(b, q), after = before;
	snprintf(after.numbers[1].number, FC_NUMBER_MAX, "+1 (555) 010-0301");
	int origin4[4] = {0, 1, 2, 3};
	CHECK(fc_save_edit(b, &before, &after, origin4) == q);
	const fc_contact *saved = fc_get(b, q);
	int idx = -1;
	CHECK(saved && saved->n_numbers == 3);
	CHECK(!strcmp(saved->numbers[0].number, "+15550100301"));
	CHECK(!strcmp(saved->numbers[1].number, "+15550100302"));
	CHECK(!strcmp(saved->numbers[2].number, "+15550100303"));
	CHECK(fc_speed_get(b, 2, &idx) == q && idx == 0);
	CHECK(fc_speed_get(b, 3, &idx) == q && idx == 0);
	CHECK(fc_speed_get(b, 5, &idx) == q && idx == 1 && !strcmp(saved->numbers[idx].number, "+15550100302"));
	CHECK(fc_speed_get(b, 6, &idx) == q && idx == 2 && !strcmp(saved->numbers[idx].number, "+15550100303"));

	/* Mixed valid/invalid entries: strictly rejected with EINVAL; book and speed-dial slots untouched. */
	before = *fc_get(b, q);
	after = before;
	snprintf(after.numbers[0].number, FC_NUMBER_MAX, "---");
	int origin3[3] = {0, 1, 2};
	errno = 0;
	CHECK(fc_save_edit(b, &before, &after, origin3) == 0 && errno == EINVAL);
	CHECK(fc_get(b, q)->n_numbers == 3 && !strcmp(fc_get(b, q)->numbers[0].number, "+15550100301"));
	CHECK(fc_speed_get(b, 5, &idx) == q && idx == 1 && fc_speed_get(b, 6, &idx) == q && idx == 2);

	/* A number and its extension survive saving, reloading, and metadata changes separately. */
	fc_contact extc = {0};
	snprintf(extc.name, sizeof extc.name, "Ext Contact");
	extc.n_numbers = 3;
	extc.numbers[0].type = FC_WORK; snprintf(extc.numbers[0].number, FC_NUMBER_MAX, "5550100000");
	extc.numbers[1].type = FC_MOBILE; snprintf(extc.numbers[1].number, FC_NUMBER_MAX, "+15550100488");
	extc.numbers[2].type = FC_HOME; snprintf(extc.numbers[2].number, FC_NUMBER_MAX, "+15550100499");
	uint32_t eid = fc_save_edit(b, NULL, &extc, NULL);
	CHECK(eid != 0);
	CHECK(fc_speed_set(b, 7, eid, 1) == 0 && fc_speed_set(b, 8, eid, 2) == 0 && fc_save(b) == 0);
	before = *fc_get(b, eid);
	after = before;
	snprintf(after.numbers[1].number, FC_NUMBER_MAX, "5550100000,1234");
	CHECK(fc_save_edit(b, &before, &after, origin3) == eid);
	fc_close(b);
	b = fc_open(ep);
	CHECK(fc_get(b, eid)->n_numbers == 3);
	CHECK(fc_speed_get(b, 7, &idx) == eid && idx == 1 &&
	      !strcmp(fc_get(b, eid)->numbers[idx].number, "5550100000,1234"));
	CHECK(fc_speed_get(b, 8, &idx) == eid && idx == 2 && !strcmp(fc_get(b, eid)->numbers[idx].number, "+15550100499"));
	after = *fc_get(b, eid);
	after.favorite = 1;
	CHECK(fc_update(b, &after) == 0 && fc_get(b, eid)->n_numbers == 3);
	CHECK(fc_speed_get(b, 7, &idx) == eid && idx == 1);
	before = *fc_get(b, eid);
	after = before;
	after.n_numbers = 0;
	CHECK(fc_save_edit(b, &before, &after, NULL) == eid);
	CHECK(fc_get(b, eid)->n_numbers == 0 && fc_speed_get(b, 7, NULL) == 0 && fc_speed_get(b, 8, NULL) == 0);

	/* Legacy fc_update also remaps from sanitized result instead of leaving slot 0 pointing at a different number. */
	fc_contact leg = mk("Legacy Update", "+15550100511", "+15550100512");
	uint32_t lid = fc_add(b, &leg);
	CHECK(fc_speed_set(b, 2, lid, 0) == 0 && fc_speed_set(b, 3, lid, 1) == 0);
	leg = *fc_get(b, lid);
	leg.numbers[0] = leg.numbers[1];
	leg.n_numbers = 1;
	CHECK(fc_update(b, &leg) == 0);
	CHECK(fc_speed_get(b, 2, NULL) == 0); /* removed first number's slot cleared, never routed to second number */
	CHECK(fc_speed_get(b, 3, &idx) == lid && idx == 0);
	CHECK(fc_save(b) == 0);

	/* External store change & save failure rollback: neither disk nor in-memory book is corrupted. */
	before = *fc_get(b, lid);
	after = before;
	snprintf(after.name, sizeof after.name, "Stale Edit");
	fc_book *other = fc_open(ep);
	fc_contact add_ext = mk("External Writer", "+15550100599", NULL);
	CHECK(fc_add(other, &add_ext) != 0 && fc_save(other) == 0);
	fc_close(other);
	int origin1[1] = {0};
	errno = 0;
	CHECK(fc_save_edit(b, &before, &after, origin1) == 0 && errno == ESTALE);
	CHECK(!strcmp(fc_get(b, lid)->name, "Legacy Update")); /* in-memory book rolled back on failed save */
	fc_close(b);

	b = fc_open(ep);
	/* Stale `before` snapshot after another edit changed the contact -> ESTALE, untouched. */
	before = *fc_get(b, lid);
	fc_contact mid = before;
	snprintf(mid.email, sizeof mid.email, "new@example.test");
	CHECK(fc_save_edit(b, &before, &mid, origin1) == lid);
	errno = 0;
	CHECK(fc_save_edit(b, &before, &after, origin1) == 0 && errno == ESTALE);
	CHECK(!strcmp(fc_get(b, lid)->email, "new@example.test"));

	/* Older vCard import behavior preserved: 0-number card, unnamed number card, invalid TEL skipped. */
	const char *legacy_vcf =
	    "BEGIN:VCARD\r\nVERSION:2.1\r\nFN:Email Only Org\r\nEMAIL:info@example.test\r\nEND:VCARD\r\n"
	    "BEGIN:VCARD\r\nVERSION:2.1\r\nTEL:555-010-0991\r\nEND:VCARD\r\n"
	    "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Mixed Tel\r\nTEL:---\r\nTEL:+1 (555) 010-0992\r\nTEL:+\r\nEND:VCARD\r\n";
	CHECK(fc_import_vcard(b, legacy_vcf, strlen(legacy_vcf)) == 3);
	const fc_contact *mt = fc_lookup_number(b, "5550100992", NULL);
	CHECK(mt && mt->n_numbers == 1 && !strcmp(mt->name, "Mixed Tel"));
	const fc_contact *un = fc_lookup_number(b, "5550100991", NULL);
	CHECK(un && !strcmp(un->name, "5550100991"));
	fc_close(b);

	/* Book at FC_MAX_CONTACTS: new fc_edit refused with ENOSPC, editing existing contact succeeds. */
	fc_book *full = fc_open("/nonexistent-dir-for-test/full");
	for (int i = 0; i < FC_MAX_CONTACTS; i++) {
		fc_contact fc = {0};
		snprintf(fc.name, sizeof fc.name, "P%04d", i);
		fc.n_numbers = 1;
		fc.numbers[0].type = FC_MOBILE;
		snprintf(fc.numbers[0].number, FC_NUMBER_MAX, "+155502%05d", i);
		CHECK(fc_add(full, &fc) != 0);
	}
	fc_contact extra = mk("Overflow", "+15550999999", NULL);
	errno = 0;
	CHECK(fc_edit(full, NULL, &extra, NULL) == 0 && errno == ENOSPC && fc_count(full) == FC_MAX_CONTACTS);
	before = *fc_at(full, 0);
	after = before;
	snprintf(after.email, sizeof after.email, "ok@example.test");
	CHECK(fc_edit(full, &before, &after, origin1) == before.id && fc_count(full) == FC_MAX_CONTACTS);
	fc_close(full);
}

static void fuzz(void)
{
	unsigned seed = 12345;
	char buf[2048];
	const char *frags[] = {"BEGIN:VCARD\r\n", "END:VCARD\r\n", "FN:", "N:", ";", ":", "=\r\n", "TEL;CELL:", "\\",
			       "QUOTED-PRINTABLE", "=C3", "\r\n ", "item1.", "\xc3", "\xff", "\n", "\t", "C ", "S 2\t", "N 4294967295\n"};
	for (int it = 0; it < 3000; it++) {
		size_t n = 0;
		while (n < sizeof buf - 32) {
			seed = seed * 1103515245u + 12345u;
			if ((seed >> 16) % 3) {
				const char *f = frags[(seed >> 8) % (sizeof frags / sizeof *frags)];
				size_t l = strlen(f);
				memcpy(buf + n, f, l);
				n += l;
			} else buf[n++] = (char)(seed >> 3);
			if ((seed & 0xff) == 7) break;
		}
		fc_book *b = fc_open("/nonexistent-dir-for-test/contacts");
		fc_import_vcard(b, buf, n);
		fc_match m[4];
		fc_search_digits(b, "5", m, 4);
		fc_close(b);
		FILE *f = fopen(path, "w");
		fputs("FLIPCONTACTS 1\n", f);
		fwrite(buf, 1, n, f);
		fclose(f);
		b = fc_open(path);
		fc_search_digits(b, "2", m, 4);
		fc_close(b);
	}
	CHECK(1);
}

/* fc_screen with the settings FILTER ("who unknown restricted") and one blocked number */
static int screened(const char *filter, const char *number)
{
	static const char *const names[] = {"call_filter", "call_filter_unknown", "call_filter_restricted"};
	char file[300], emergency[300];
	for (int i = 0; i < 3; i++) {
		snprintf(file, sizeof file, "%s/%s", dir, names[i]);
		FILE *f = fopen(file, "w");
		fprintf(f, "%c\n", filter[i]);
		fclose(f);
	}
	snprintf(file, sizeof file, "%s/contacts-screen", dir);
	snprintf(emergency, sizeof emergency, "%s/emergency", dir);
	fc_book *b = fc_open(file);
	int result = fc_screen(b, dir, emergency, number);
	fc_close(b);
	return result;
}
static void test_screen(void)
{
	char file[300];
	snprintf(file, sizeof file, "%s/contacts-screen", dir);
	fc_book *b = fc_open(file);
	fc_contact c = {.n_numbers = 1, .name = "Known", .numbers = {{'m', "+15550100001"}}};
	CHECK(fc_add(b, &c));
	snprintf(c.name, sizeof c.name, "Routed"); snprintf(c.numbers[0].number, sizeof c.numbers[0].number, "+15550100002");
	uint32_t routed = fc_add(b, &c);
	CHECK(!fc_voicemail_set(b, routed, 1) && !fc_save(b));
	fc_close(b);
	snprintf(file, sizeof file, "%s/missing", dir);
	CHECK(fc_screen(NULL, file, file, "") == FC_RINGS && fc_screen(NULL, file, file, "5550100003") == FC_RINGS);
	static const char *const who[] = {"000", "100", "110", "101", "111", "200", "x11"};
	static const int unknown[] = {0, 0, 2, 0, 2, 2, 0}, withheld[] = {0, 0, 0, 2, 2, 2, 0};
	for (int i = 0; i < 7; i++) {
		CHECK(screened(who[i], "5550100001") == FC_RINGS && screened(who[i], "+15550100002") == FC_TO_VOICEMAIL);
		CHECK(screened(who[i], "+15550100003") == unknown[i]);
		CHECK(screened(who[i], "") == withheld[i] && screened(who[i], "anonymous") == withheld[i]);
	}
	snprintf(file, sizeof file, "%s/blocked_numbers", dir);
	FILE *f = fopen(file, "w");
	fputs("\n+15550100004\n5550100001", f);
	fclose(f);
	CHECK(screened("000", "5550100004") == FC_BLOCKED && screened("000", "+15550100001") == FC_BLOCKED);   /* a contact too */
	CHECK(screened("000", "+15550100005") == FC_RINGS && screened("000", "") == FC_RINGS);
	snprintf(file, sizeof file, "%s/emergency", dir);
	fclose(fopen(file, "w"));
	CHECK(screened("200", "+15550100004") == FC_RINGS && screened("200", "") == FC_RINGS && screened("200", "+15550100002") == FC_RINGS);
	struct timespec old[2] = {{time(NULL) - 49 * 3600, 0}, {time(NULL) - 49 * 3600, 0}};
	CHECK(!utimensat(AT_FDCWD, file, old, 0) && screened("200", "") == FC_BLOCKED);
}

int main(void)
{
	snprintf(dir, sizeof dir, "/tmp/fc-test-XXXXXX");
	if (!mkdtemp(dir)) return 2;
	snprintf(path, sizeof path, "%s/sub/contacts", dir); /* parent created on first save */
	test_crud_and_storage();
	test_ringtone();
	test_voicemail();
	test_screen();
	test_corrupt_and_foreign_files();
	test_number_equal();
	test_search();
	test_vcard();
	test_android_exports();
	test_store_failure_cases();
	test_export_file();
	test_concurrent_writer();
	test_edit_and_speed_remap();
	fuzz();
	char cmd[160];
	snprintf(cmd, sizeof cmd, "rm -rf '%s'", dir);
	if (system(cmd)) fprintf(stderr, "cleanup failed\n");
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}

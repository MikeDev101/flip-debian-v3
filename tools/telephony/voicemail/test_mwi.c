#include "mwi.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int fails, checks;
#define CHECK(c) do { checks++; if (!(c)) { fails++; fprintf(stderr, "%s:%d: CHECK(%s)\n", __FILE__, __LINE__, #c); } } while (0)

int main(void)
{
	CHECK(mwi_summary("Messages-Waiting: yes\r\nMessage-Account: sip:user@example.invalid\r\nVoice-Message: 2/8 (0/2)\r\n") == 2);
	CHECK(mwi_summary("messages-waiting:YES\nvoice-message:12/0\n") == 12);
	CHECK(mwi_summary("Messages-Waiting: no\r\nVoice-Message: 0/3 (0/0)\r\n") == 0);
	CHECK(mwi_summary("Messages-Waiting: yes\r\n") == -1);
	CHECK(mwi_summary("Messages-Waiting: yes\r\nVoice-Message: 0/4\r\n") == -1);       /* waiting, none new listed */
	CHECK(mwi_summary("Messages-Waiting: yes\r\nVoice-Message: 999999/0\r\n") == 255);
	CHECK(mwi_summary("Messages-Waiting: yes\r\nVoice-Message: x\r\n") == -1);
	CHECK(mwi_summary("X-Messages-Waiting: yes\r\n") == -2 && mwi_summary("") == -2 && mwi_summary(NULL) == -2);
	CHECK(mwi_summary("Fax-Message: 1/0\r\nMessages-Waiting : yes\r\nVoice-Message : 3/1\r\n") == 3);
	CHECK(mwi_summary("Messages-Waiting: yes\r\nXVoice-Message: 9/9\r\n") == -1);       /* name must start the line */

	static mwi_assembly a;
	const char *one[] = {"0", "3", "1", "1", "Messages-Waiting: yes<ascii_13><ascii_10>Voice-Message: 4/1 (0/0)<ascii_13><ascii_10>", "0"};
	CHECK(mwi_feed(&a, one, 6) == 1 && mwi_summary(a.body) == 4 && strstr(a.body, "yes\r\nVoice"));
	const char *p1[] = {"0", "3", "1", "3", "Messages-Waiting: y"}, *p2[] = {"0", "3", "2", "3", "es<ascii_13><asc"},
		   *p3[] = {"0", "3", "3", "3", "ii_10>Voice-Message: 7/0<ascii_34>"};
	CHECK(mwi_feed(&a, p1, 5) == 0 && mwi_feed(&a, p2, 5) == 0 && mwi_feed(&a, p3, 5) == 1);
	CHECK(!strcmp(a.body, "Messages-Waiting: yes\r\nVoice-Message: 7/0\"") && mwi_summary(a.body) == 7);
	/* out of order, wrong totals, malformed */
	CHECK(mwi_feed(&a, p2, 5) == -1);                                   /* part 2 without part 1 */
	CHECK(mwi_feed(&a, p1, 5) == 0 && mwi_feed(&a, p3, 5) == -1);       /* gap */
	CHECK(mwi_feed(&a, p1, 5) == 0 && mwi_feed(&a, p1, 5) == 0 && mwi_feed(&a, p2, 5) == 0); /* restart on part 1 */
	const char *bad_total[] = {"0", "3", "3", "4", "x"};
	CHECK(mwi_feed(&a, bad_total, 5) == -1);
	const char *nan[] = {"0", "3", "one", "1", "x"}, *nul[] = {"0", "3", "1", "1", NULL}, *zero[] = {"0", "3", "0", "0", "x"};
	CHECK(mwi_feed(&a, nan, 5) == -1 && mwi_feed(&a, nul, 5) == -1 && mwi_feed(&a, zero, 5) == -1 &&
	      mwi_feed(&a, one, 4) == -1 && mwi_feed(&a, NULL, 6) == -1);
	/* size bound */
	static char big[MWI_BODY_MAX + 10];
	memset(big, 'a', sizeof big - 1);
	const char *huge[] = {"0", "3", "1", "1", big};
	CHECK(mwi_feed(&a, huge, 5) == -1);
	static char chunk[1500];
	memset(chunk, 'b', sizeof chunk - 1);
	const char *c1[] = {"0", "3", "1", "3", chunk}, *c2[] = {"0", "3", "2", "3", chunk}, *c3[] = {"0", "3", "3", "3", chunk};
	CHECK(mwi_feed(&a, c1, 5) == 0 && mwi_feed(&a, c2, 5) == 0 && mwi_feed(&a, c3, 5) == -1);
	CHECK(mwi_feed(&a, one, 6) == 1 && mwi_summary(a.body) == 4);        /* usable again */
	printf("%d/%d checks passed\n", checks - fails, checks);
	return fails != 0;
}

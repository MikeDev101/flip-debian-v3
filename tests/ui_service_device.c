/* Service page (service.c in this folder) on the real ARM GUI objects under QEMU: real LVGL, shell, pages, text
 * entry and softkeys. Stand-ins inside this file replace only the transport (job_run_argv_input /
 * job_cancel_user), the toast recorder and the adapter's private text file (FLIP_USSD_FILE in a temporary
 * directory). Nothing of the host or of a phone is read or written.
 *   tools/ui-service-test.sh                      builds and runs it;  SERVICE_PREVIEW=<state> renders a capture */
#define _GNU_SOURCE
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#define job_run_argv_input service_test_job
#define job_cancel_user service_test_cancel_user
#define shell_toast service_test_toast
#define shell_toast_outcome service_test_toast
#include "service.c"
#undef shell_toast
#undef shell_toast_outcome
#include "lvgl/src/misc/lv_timer_private.h"
#include <assert.h>

/* ---- stand-in transport ---- */
struct sent { char payload[220]; job_cb cb; void *user; bool home, active; };
static struct sent sent[96]; static unsigned jobs;
static bool hold_prepare;
void service_test_job(const char *const argv[], const void *input, size_t size, job_cb cb, void *user, bool finish_on_home)
{
	assert(argv && argv[0] && !strcmp(argv[0], "flip-modemd") && argv[1] && !strcmp(argv[1], "-c-") && !argv[2]);   /* no shell, nothing in argv */
	if (!hold_prepare && (uintptr_t)user % SERVICE_JOB_KINDS == SERVICE_JOB_PREPARE) {
		assert(size == strlen("AT+FLIPUSSD?\n") && !memcmp(input, "AT+FLIPUSSD?\n", size));
		cb(0, "+FLIPUSSD: 0\nOK\n", user); return;
	}
	assert(jobs < 96 && size && size < sizeof sent[0].payload && ((const char *)input)[size - 1] == '\n' && !memchr(input, 0, size));
	memcpy(sent[jobs].payload, input, size); sent[jobs].payload[size] = 0;
	sent[jobs].cb = cb; sent[jobs].user = user; sent[jobs].home = finish_on_home; sent[jobs].active = true; jobs++;
}
void service_test_cancel_user(void *user)
{
	for (unsigned i = 0; i < jobs; i++) if (sent[i].active && sent[i].user == user) {
		assert(!sent[i].home);                                    /* a cancel job is never cancelled this way */
		sent[i].active = false; sent[i].cb(130, "", user);
	}
}
/* What the real job_cancel_all does on Home: jobs not marked finish_on_home vanish without a callback. */
static void home_drops_jobs(void) { for (unsigned i = 0; i < jobs; i++) if (sent[i].active && !sent[i].home) sent[i].active = false; }
static void complete(unsigned index, int status, const char *output) { assert(index < jobs && sent[index].active); sent[index].active = false; sent[index].cb(status, output, sent[index].user); }
static void settle_cancels(void) { for (unsigned i=0;i<jobs;i++) if (sent[i].active && sent[i].home) complete(i,0,"OK\n"); }
static void late(unsigned index, int status, const char *output) { assert(index < jobs && !sent[index].active); sent[index].cb(status, output, sent[index].user); }   /* a callback that should no longer matter */
static unsigned count(const char *payload) { unsigned n = 0; for (unsigned i = 0; i < jobs; i++) if (!strcmp(sent[i].payload, payload)) n++; return n; }
#define LAST(text, on_home) do { if (!jobs || strcmp(sent[jobs - 1].payload, text) || sent[jobs - 1].home != (on_home)) { fprintf(stderr, "%s:%d: last job \"%s\" home=%d\n", __FILE__, __LINE__, jobs ? sent[jobs - 1].payload : "", jobs ? sent[jobs - 1].home : -1); abort(); } } while (0)

static char toasts[96][32]; static unsigned toast_count; static bool preview;
void shell_toast(const char *text);
void service_test_toast(const char *text) { assert(toast_count < 96); snprintf(toasts[toast_count++], sizeof toasts[0], "%s", text); if (preview) shell_toast(text); }
#define TOAST(text) do { if (!toast_count || strcmp(toasts[toast_count - 1], text)) { fprintf(stderr, "%s:%d: last toast \"%s\", expected \"%s\"\n", __FILE__, __LINE__, toast_count ? toasts[toast_count - 1] : "", text); abort(); } } while (0)

/* ---- stand-in private text file ---- */
static char file_path[256];
static void file_write(const char *content, size_t size) { FILE *f = fopen(file_path, "w"); assert(f && fwrite(content, 1, size, f) == size && !fclose(f)); }
static void network(int type, const char *text)          /* what the adapter does: store, then the event */
{
	char content[800], line[48];
	int n = snprintf(content, sizeof content, "%d\n%s", type, text); assert(n > 0 && n < (int)sizeof content);
	file_write(content, (size_t)n);
	snprintf(line, sizeof line, "+FLIPUSSD: %d,%zu", type, strlen(text)); service_event(line);
}
static void event_only(int type, unsigned bytes) { char line[48]; snprintf(line, sizeof line, "+FLIPUSSD: %d,%u", type, bytes); service_event(line); }

static void run_ui(int ms) { for (long long end = plat_now_ms() + ms; plat_now_ms() < end;) { lv_timer_handler(); plat_poll(5); } }
static void key(int code) { shell_key(code, 1); shell_key(code, 0); run_ui(30); }
static bool hidden(lv_obj_t *o) { return lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN); }
static const char *shown_text(void) { return lv_label_get_text(service.text); }
static void home(void) { home_drops_jobs(); shell_key(K_POWER, 1); shell_key(K_POWER, 0); run_ui(30); }
#define OPEN(code) do { settle_cancels(); unsigned before = jobs; service_open(code); assert(service.page && page_top() == service.page && jobs == before + 1); } while (0)
#define GONE() assert(!service.page && service.state == SERVICE_CLOSED)

static const char long_text[] =
	"Plan: Unlimited Talk and Text\nData used: 1.2 GB of 5 GB\nRenews: 12/01\n\nAdd-ons:\n1 Extra data 1 GB\n2 International calling\n"
	"3 Roaming pass\n4 Voicemail to text\n5 Device protection\n6 Hotspot\n7 Family line\n8 Autopay\n9 More";

int main(void)
{
	assert(getenv("FLIPUI_FAKEFB") || getenv("FLIPUI_MOCK"));
	const char *directory = getenv("SERVICE_TEST_DIR"); assert(directory);
	snprintf(file_path, sizeof file_path, "%s/ussd", directory); setenv("FLIP_USSD_FILE", file_path, 1);
	const char *state = getenv("SERVICE_PREVIEW"); preview = state != NULL;
	plat_init(); shell_init(); apps_start(); shell_key(K_LID, 0);
	run_ui(300);
	if (preview) {
		if (!strncmp(state, "sending", 7)) service_open("*225#");
		else if (!strncmp(state, "answer", 6)) { service_open("*225#"); complete(jobs - 1, 0, "OK\n"); network(0, "Balance: $12.34\nExpires 12/01"); }
		else if (!strncmp(state, "question", 8)) { service_open("*100#"); complete(jobs - 1, 0, "OK\n"); network(1, "1 Balance\n2 Data\n3 Plan"); key(K_1); }
		else if (!strncmp(state, "long", 4)) { service_open("*611#"); complete(jobs - 1, 0, "OK\n"); network(0, long_text); key(K_DOWN); }
		else if (!strncmp(state, "unsupported", 11)) { service_open("*999#"); complete(jobs - 1, 0, "OK\n"); event_only(4, 0); }
		else assert(!"state");
		while (plat_exit_code < 0) { lv_timer_handler(); plat_poll(10); }
		lv_timer_handler(); shell_shutdown(); plat_shutdown(); return 0;
	}
	page_t *below = page_top();

	/* 1. A code that cannot be sent never opens the page. */
	service_open(""); service_open("*1\"#"); { char big[190]; memset(big, '1', 183); big[183] = 0; service_open(big); }
	assert(!service.page && page_top() == below && !jobs && toast_count == 3); TOAST("Could not send");

	/* 2. Sending: loader, no text, Cancel on the right; a left-over file is not shown. */
	file_write("0\nOLD ANSWER", 12);
	OPEN("*225#"); LAST("AT+FLIPUSSD=*225#\n", false);
	assert(service.state == SERVICE_SENDING && !hidden(service.loading) && hidden(service.body) && hidden(service.reply));
	assert(!lv_group_get_focused(service.page->group));                 /* no hidden field holds the keys or the mode badge */
	assert(!strcmp(service.page->title, "Service") && !strcmp(service.page->sk_mid, "") && !strcmp(service.page->sk_right, "Cancel") && !strcmp(service.page->sk_left, ""));
	assert(!*shown_text() && service.timer && service.timer->period == 30000);
	service_open("*100#"); assert(jobs == 1);                         /* one session at a time */
	key(K_OK); key(K_1); assert(page_top() == service.page && jobs == 1);
	complete(0, 0, "OK\n"); assert(service.state == SERVICE_SENDING && !*shown_text());   /* accepted is not an answer */

	/* 3. The final answer: text, OK / Back, no cancel when it is closed. */
	network(0, "Balance: $12.34\nExpires 12/01");
	assert(service.state == SERVICE_ANSWER && !strcmp(shown_text(), "Balance: $12.34\nExpires 12/01") && hidden(service.loading) && !hidden(service.body) && hidden(service.reply));
	assert(!strcmp(service.page->sk_mid, "OK") && !strcmp(service.page->sk_right, "Back") && !service.timer);
	key(K_1); key(K_1 + 4); assert(!*lv_textarea_get_text(service.reply) && !lv_group_get_focused(service.page->group));   /* digits go nowhere */
	key(K_OK); GONE(); assert(page_top() == below && jobs == 1 && !count("AT+FLIPUSSD=\n"));

	/* 4. A question: reply field with digits first, the shared mode switch still there, Send; then the answer. */
	OPEN("*100#"); complete(jobs - 1, 0, "OK\n"); network(1, "1 Balance\n2 Data");
	assert(service.state == SERVICE_QUESTION && !hidden(service.reply) && !strcmp(service.page->sk_mid, "Send") && !strcmp(service.page->sk_right, "Cancel"));
	key(K_1); assert(!strcmp(lv_textarea_get_text(service.reply), "1") && !strcmp(shell_input_mode(), "123"));
	key(K_POUND); assert(strcmp(shell_input_mode(), "123"));                     /* the shared input-mode switch */
	key(K_POUND); key(K_POUND); key(K_POUND); key(K_POUND); assert(!strcmp(shell_input_mode(), "123"));
	key(K_SOFT_RIGHT); assert(!*lv_textarea_get_text(service.reply) && page_top() == service.page);   /* Erase, not leave */
	key(K_OK); assert(service.state == SERVICE_QUESTION && jobs == 2);            /* an empty reply is not sent */
	key(K_1 + 1); key(K_OK); LAST("AT+FLIPUSSD=2\n", false); assert(service.state == SERVICE_SENDING && service.timer);
	complete(jobs - 1, 0, "OK\n"); network(0, "Data: 1.2 GB left");
	assert(service.state == SERVICE_ANSWER && !strcmp(shown_text(), "Data: 1.2 GB left"));
	key(K_BACK); GONE(); assert(!count("AT+FLIPUSSD=\n"));

	/* 5. A refused reply returns to the question with the reply still typed; a refused first send leaves. */
	OPEN("*100#"); complete(jobs - 1, 0, "OK\n"); network(1, "1 Balance\n2 Data"); key(K_1 + 6); key(K_OK);
	complete(jobs - 1, 1, "ERROR service code 2\n");
	assert(service.state == SERVICE_QUESTION && !strcmp(lv_textarea_get_text(service.reply), "7") && !strcmp(shown_text(), "1 Balance\n2 Data")); TOAST("Could not send");
	key(K_BACK); GONE(); LAST("AT+FLIPUSSD=\n", true);                           /* leaving a question cancels the session */
	unsigned cancels = count("AT+FLIPUSSD=\n");
	OPEN("*0#"); complete(jobs - 1, 1, "ERROR service code 2\n"); GONE(); TOAST("Could not send"); assert(count("AT+FLIPUSSD=\n") == cancels);
	OPEN("*0#"); complete(jobs - 1, 1, "ERROR invalid service code\n"); GONE(); TOAST("Could not send");
	OPEN("*0#"); complete(jobs - 1, 1, ""); GONE(); TOAST("Could not send");       /* transport failed, no text */

	/* 6. Busy: said once, nothing is sent again by the page. */
	{ unsigned before = jobs; OPEN("*225#"); complete(jobs - 1, 1, "ERROR service code busy\n"); GONE(); TOAST("Try again"); assert(jobs == before + 1 && count("AT+FLIPUSSD=\n") == cancels); }

	/* 7. Back while the send is pending: the cancel is its own job that may finish on Home; the send job is
	 *    cancelled by its own token; whatever arrives for it afterwards changes nothing. */
	OPEN("*300#"); unsigned pending = jobs - 1;
	key(K_BACK); GONE(); LAST("AT+FLIPUSSD=\n", true); assert(!sent[pending].active && count("AT+FLIPUSSD=\n") == cancels + 1);
	{ unsigned before=jobs; service_open("*100#"); GONE(); TOAST("Try again"); assert(jobs==before);
	  network(1,"LATE QUESTION"); GONE(); assert(jobs==before); }
	late(pending, 0, "OK\n"); late(pending, 1, "ERROR service code cancelled\n"); GONE(); assert(page_top() == below);
	complete(jobs - 1, 0, "OK\n");                                              /* the cancel's own completion: nothing to do */
	cancels++;

	/* 8. A new session after that: the old send's completion and a stale answer event do not touch it. */
	OPEN("*225#"); unsigned fresh = jobs - 1;
	late(pending, 1, "ERROR service code 2\n"); assert(service.page && service.state == SERVICE_SENDING && sent[fresh].active);
	complete(fresh, 0, "OK\n");
	file_write("0\nOLD ANSWER", 12); event_only(0, 29);                          /* an event that does not match the file */
	GONE(); TOAST("No answer"); assert(count("AT+FLIPUSSD=\n") == cancels);      /* type 0: the network already ended it */

	/* 9. Home while pending: the send job is dropped by the platform without a callback, the cancel survives. */
	OPEN("*300#"); pending = jobs - 1;
	home(); GONE(); LAST("AT+FLIPUSSD=\n", true); assert(sent[jobs - 1].active && page_top() == below); cancels++;
	late(pending, 0, "OK\n"); GONE();
	/* ...and Home on a question, and on a finished answer (no cancel). */
	OPEN("*100#"); complete(jobs - 1, 0, "OK\n"); network(1, "1 Balance"); home(); GONE(); assert(count("AT+FLIPUSSD=\n") == ++cancels);
	OPEN("*225#"); complete(jobs - 1, 0, "OK\n"); network(0, "Done"); home(); GONE(); assert(count("AT+FLIPUSSD=\n") == cancels);

	/* 10. No answer within 30 s: said once, the session is cancelled so the adapter is free. */
	OPEN("*300#"); complete(jobs - 1, 0, "OK\n"); assert(service.timer->period == 30000);
	lv_timer_ready(service.timer); run_ui(40); GONE(); TOAST("No answer"); assert(count("AT+FLIPUSSD=\n") == ++cancels);

	/* 11. Not supported / ended without text / other client / network timeout: a toast and the page is gone. */
	static const struct { int type; const char *toast; } ends[] = {{4, "Not supported"}, {2, "No answer"}, {3, "No answer"}, {5, "No answer"}};
	for (unsigned i = 0; i < 4; i++) { OPEN("*999#"); complete(jobs - 1, 0, "OK\n"); event_only(ends[i].type, 0); GONE(); TOAST(ends[i].toast); assert(count("AT+FLIPUSSD=\n") == cancels); }
	OPEN("*999#"); complete(jobs - 1, 0, "OK\n"); network(2, "Session ended by network"); assert(service.state == SERVICE_ANSWER && !strcmp(shown_text(), "Session ended by network")); key(K_OK); GONE();

	/* 12. Private text that cannot be trusted is never shown: wrong type, wrong size, control byte, broken
	 *     UTF-8, a symbolic link, a missing file. For a question the session is cancelled. */
	static const struct { const char *content; unsigned size, bytes; int type; } bad[] = {
		{"1\nHello", 7, 5, 0}, {"0\nHello", 7, 4, 0}, {"0\nHello", 7, 6, 0}, {"0\nHe\x01lo", 7, 5, 0}, {"0\nHe\xc3lo", 7, 5, 0},
		{"0\nHel\xe2\x82", 7, 5, 0}, {"0\nHe\0lo", 7, 5, 0}, {"0Hello\n", 7, 5, 0},
		{"0\n\xc0\x80",4,2,0}, {"0\n\xed\xa0\x80",5,3,0}, {"0\n\xf4\x90\x80\x80",6,4,0}, {"0\n\xe0\x80\x80",5,3,0}};
	for (unsigned i = 0; i < sizeof bad / sizeof bad[0]; i++) {
		OPEN("*225#"); complete(jobs - 1, 0, "OK\n"); file_write(bad[i].content, bad[i].size); event_only(bad[i].type, bad[i].bytes);
		if (service.page) { fprintf(stderr, "bad file %u was shown: \"%s\"\n", i, shown_text()); abort(); }
		TOAST("No answer");
	}
	{ char target[300]; snprintf(target, sizeof target, "%s/elsewhere", directory); FILE *f = fopen(target, "w"); assert(f); fputs("0\nHello", f); fclose(f);
	  unlink(file_path); assert(!symlink(target, file_path));
	  OPEN("*225#"); complete(jobs - 1, 0, "OK\n"); event_only(0, 5); GONE(); TOAST("No answer");
	  unlink(file_path); OPEN("*225#"); complete(jobs - 1, 0, "OK\n"); event_only(0, 5); GONE(); TOAST("No answer"); }
	assert(count("AT+FLIPUSSD=\n") == cancels);
	OPEN("*100#"); complete(jobs - 1, 0, "OK\n"); file_write("1\nA\x02", 4); event_only(1, 2); GONE(); TOAST("No answer"); assert(count("AT+FLIPUSSD=\n") == ++cancels);
	/* UTF-8 that is fine is shown as it is. */
	OPEN("*225#"); complete(jobs - 1, 0, "OK\n"); network(0, "Saldo: 12,34 \xe2\x82\xac \xc2\xa1ok!"); assert(service.state == SERVICE_ANSWER && !strcmp(shown_text(), "Saldo: 12,34 \xe2\x82\xac \xc2\xa1ok!")); key(K_OK); GONE();
	OPEN("*225#"); complete(jobs - 1, 0, "OK\n"); network(0,"A\r\nB\rC\tD");
	assert(!strcmp(shown_text(),"A\nB\nC D")); key(K_OK); GONE();

	/* 13. Lines that are not ours, and events with no page that have nothing to show, do nothing. */
	{ unsigned before = jobs, toasts_before = toast_count;
	  static const char *const ignored[] = {"+FLIPUSSD: discarded", "+FLIPUSSD: 9,1", "+FLIPUSSD: 0,99999", "+FLIPUSSD: 0,5x", "+FLIPUSSD: 0", "+FLIPUSSD:0,5", "+FLIPCALL: idle", "", NULL};
	  file_write("0\nHello", 7);
	  for (unsigned i = 0; ignored[i]; i++) service_event(ignored[i]);
	  service_event(NULL); event_only(4, 0); event_only(2, 0); event_only(3, 0); event_only(5, 0); event_only(0, 0);
	  event_only(0, 6);                                                         /* a push whose file does not match */
	  assert(!service.page && jobs == before && toast_count == toasts_before && page_top() == below); }

	/* 14. A message the network starts by itself: the page opens on the event; a question can be answered or left. */
	network(0, "Your balance is low"); assert(service.page && page_top() == service.page && service.state == SERVICE_ANSWER && !strcmp(shown_text(), "Your balance is low"));
	key(K_OK); GONE(); assert(count("AT+FLIPUSSD=\n") == cancels);
	network(1, "Accept offer?\n1 Yes\n2 No"); assert(service.state == SERVICE_QUESTION);
	key(K_1); key(K_OK); LAST("AT+FLIPUSSD=1\n", false); complete(jobs - 1, 0, "OK\n"); network(0, "Thank you"); key(K_OK); GONE();
	network(1, "Accept offer?"); key(K_BACK); GONE(); assert(count("AT+FLIPUSSD=\n") == ++cancels);
	settle_cancels();
	/* A new answer while an old one is still shown replaces it. */
	network(0, "First"); network(0, "Second"); assert(!strcmp(shown_text(), "Second")); key(K_OK); GONE();

	/* 15. Covered by another page (a call): the loader stops; on return the adapter's state is asked. */
	OPEN("*300#"); complete(jobs - 1, 0, "OK\n");
	page_t *call = page_push("Call"); assert(call && page_top() == call && hidden(service.loading));
	page_pop(); assert(page_top() == service.page && !hidden(service.loading)); LAST("AT+FLIPUSSD?\n", false);
	complete(jobs - 1, 0, "+FLIPUSSD: 1\nOK\n"); assert(service.state == SERVICE_SENDING);     /* still sent: keep waiting */
	call = page_push("Call"); page_pop(); LAST("AT+FLIPUSSD?\n", false);
	complete(jobs - 1, 0, "+FLIPUSSD: 0\nOK\n"); GONE(); TOAST("No answer"); assert(count("AT+FLIPUSSD=\n") == cancels);   /* nothing left to cancel */
	/* The answer arrives while covered: it is shown when the page returns, and nothing pops the call screen. */
	OPEN("*225#"); complete(jobs - 1, 0, "OK\n"); call = page_push("Call");
	network(0, "Balance: $1.00"); assert(page_top() == call && service.state == SERVICE_ANSWER);
	page_pop(); assert(page_top() == service.page && !strcmp(shown_text(), "Balance: $1.00")); key(K_OK); GONE();
	/* "Not supported" while covered: the page waits for its turn, then says it and leaves. */
	OPEN("*999#"); complete(jobs - 1, 0, "OK\n"); call = page_push("Call"); { unsigned before = toast_count;
	event_only(4, 0); assert(page_top() == call && service.page && toast_count == before); }
	page_pop(); run_ui(30); GONE(); TOAST("Not supported"); assert(page_top() == below);
	/* A question whose session the adapter no longer has. */
	OPEN("*100#"); complete(jobs - 1, 0, "OK\n"); network(1, "1 Balance"); call = page_push("Call"); page_pop();
	complete(jobs - 1, 0, "+FLIPUSSD: 0\nOK\n"); GONE(); TOAST("No answer");
	/* A state answer that arrives after the page was left is ignored. */
	OPEN("*300#"); complete(jobs - 1, 0, "OK\n"); call = page_push("Call"); page_pop(); unsigned query = jobs - 1;
	key(K_BACK); GONE(); cancels++; assert(!sent[query].active); late(query, 0, "+FLIPUSSD: 0\nOK\n"); GONE();

	/* 16. A long answer scrolls with the d-pad and stays inside its bounds. */
	OPEN("*611#"); complete(jobs - 1, 0, "OK\n"); network(0, long_text); run_ui(60);
	assert(lv_obj_get_scroll_y(service.body) == 0 && lv_obj_get_scroll_bottom(service.body) > 0);
	key(K_UP); assert(lv_obj_get_scroll_y(service.body) == 0);
	key(K_DOWN); assert(lv_obj_get_scroll_y(service.body) > 0);
	for (int i = 0; i < 20; i++) key(K_DOWN);
	assert(lv_obj_get_scroll_bottom(service.body) == 0);
	for (int i = 0; i < 20; i++) key(K_UP);
	assert(lv_obj_get_scroll_y(service.body) == 0); key(K_OK); GONE();
	/* The same with a reply field: the field stays on screen under the text. */
	OPEN("*611#"); complete(jobs - 1, 0, "OK\n"); network(1, long_text); run_ui(60);
	{ lv_area_t field, page; lv_obj_get_coords(service.reply, &field); lv_obj_get_coords(service.page->root, &page);
	  assert(field.y2 <= page.y2 && field.y1 >= page.y1 && lv_obj_get_scroll_bottom(service.body) > 0); }
	key(K_DOWN); assert(lv_obj_get_scroll_y(service.body) > 0 && lv_group_get_focused(service.page->group) == service.reply);
	key(K_1 + 2); assert(!strcmp(lv_textarea_get_text(service.reply), "3"));
	home(); GONE(); cancels++;
	settle_cancels();

	/* A fresh request must never become an answer to an inherited menu. */
	hold_prepare=true;
	service_open("*100#"); LAST("AT+FLIPUSSD?\n",false);
	assert(service.preparing && !service.session);
	complete(jobs-1,0,"+FLIPUSSD: 2\nOK\n"); GONE(); TOAST("Try again");
	LAST("AT+FLIPUSSD=\n",true); cancels++; settle_cancels();
	service_open("*100#"); unsigned prepare=jobs-1;
	key(K_BACK); GONE(); assert(!sent[prepare].active);
	late(prepare,0,"+FLIPUSSD: 0\nOK\n"); GONE();
	service_open("*100#"); complete(jobs-1,1,""); GONE(); TOAST("Could not send");
	hold_prepare=false;

	/* An answer may precede the send acknowledgement. It remains visible,
	 * and a second send cannot reuse the outstanding callback token. */
	OPEN("*100#"); pending=jobs-1; network(1,"1 Balance"); key(K_1);
	{ unsigned before=jobs; key(K_OK); assert(jobs==before); TOAST("In progress"); }
	complete(pending,1,"ERROR service code 2\n"); assert(service.state==SERVICE_QUESTION);
	key(K_OK); complete(jobs-1,0,"OK\n"); network(0,"Balance: $1"); key(K_OK); GONE();

	/* CALL always reaches Phone, including while a request is pending. */
	OPEN("*300#"); complete(jobs-1,0,"OK\n"); key(K_CALL);
	assert(page_top()!=service.page && hidden(service.loading));
	page_pop(); LAST("AT+FLIPUSSD?\n",false); complete(jobs-1,0,"+FLIPUSSD: 1\nOK\n");
	key(K_BACK); GONE(); cancels++; settle_cancels();
	/* An unreadable resume snapshot cannot leave a stale reply field active. */
	OPEN("*100#"); complete(jobs-1,0,"OK\n"); network(1,"1 Balance");
	call=page_push("Call"); page_pop(); query=jobs-1;
	{ unsigned before=jobs; key(K_1); key(K_OK); assert(jobs==before); TOAST("In progress"); }
	complete(query,1,""); GONE(); TOAST("No answer"); cancels++; settle_cancels();
	/* A fresh answer takes precedence over an earlier pending state query. */
	OPEN("*100#"); complete(jobs-1,0,"OK\n"); network(1,"1 Balance");
	call=page_push("Call"); page_pop(); query=jobs-1;
	network(0,"New answer"); assert(!sent[query].active && service.state==SERVICE_ANSWER);
	late(query,1,""); assert(service.state==SERVICE_ANSWER); key(K_OK); GONE();

	assert(count("AT+FLIPUSSD=\n") == cancels && page_top() == below);
	for (unsigned i = 0; i < jobs; i++) if (sent[i].active) assert(sent[i].home && !strcmp(sent[i].payload, "AT+FLIPUSSD=\n"));   /* only cancels are still out */
	printf("service page: %u jobs, %u toasts, all checks passed\n", jobs, toast_count);
	shell_shutdown(); plat_shutdown();
	return 0;
}

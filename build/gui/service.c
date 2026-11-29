/* Service page: the exchange with the network for a carrier service code (USSD): a balance, a plan, a menu.
 * Design: docs/ui/service-codes.md. Adapter contract: tools/telephony/callcontrol/README.md.
 *
 *   service_open(code)    the dialer decided the text is a service code: send it and show the exchange
 *   service_event(line)   one line of the modem event stream; only "+FLIPUSSD: <type>,<bytes>" is acted on.
 *                         With no page open, a type 0, 1 or 2 with text opens it (a message the network starts)
 *
 * States: sending (shared loader) -> answer (text, OK) | question (text, reply field, Send) | closed with a
 * toast. The network's text is read from the adapter's private file only after an event, and only if the file
 * states the same type and the same number of bytes as the event: a left-over file is never shown.
 *
 * Every submission carries the page generation in its user value, so a completion that arrives after the page
 * was left, or for an earlier session, is ignored. Leaving the page while a session may still be alive (Back,
 * End, Home, the 30 s give-up) submits the cancel as its own job that is allowed to finish on Home; it is
 * never cancelled together with the send.
 *
 * One limit comes from the radio interface and cannot be repaired here: replies carry no session identity, so
 * a reply of a cancelled session that arrives after the next code was sent is shown as that code's answer. */
#include "flipui.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

enum { SERVICE_CLOSED, SERVICE_SENDING, SERVICE_ANSWER, SERVICE_QUESTION };
enum { SERVICE_JOB_SEND, SERVICE_JOB_CANCEL, SERVICE_JOB_QUERY, SERVICE_JOB_PREPARE, SERVICE_JOB_KINDS = 4 };
enum { SERVICE_CODE_MAX = 182, SERVICE_TEXT_MAX = 729, SERVICE_WAIT_MS = 30000, SERVICE_SCROLL_LINES = 3 };

static struct {
	page_t *page;
	lv_obj_t *body, *text, *reply, *loading;
	lv_timer_t *timer;
	int state;
	bool send_pending;          /* our send job has not completed */
	bool preparing;             /* query an inherited session before sending a new code */
	bool query_pending;         /* a covered page must validate its session before another Send */
	char code[SERVICE_CODE_MAX + 1];
	bool session;               /* the adapter may hold a session of ours: leaving must cancel it */
	bool reply_sent;            /* the pending send is a reply: a refusal returns to the question */
	const char *leave;          /* toast for a close that had to wait until the page is on top again */
} service;
static unsigned service_generation;
static unsigned service_cancels_pending;

static void *service_token(int kind) { return (void *)(uintptr_t)(service_generation * SERVICE_JOB_KINDS + kind); }
static bool service_current(void *user, int kind) { return service.page && user == service_token(kind); }

static const char *const service_client[] = {"flip-modemd", "-c-", NULL};

static void service_cancel_done(int status, const char *output, void *user)
{
	(void)status; (void)output; (void)user;
	if (service_cancels_pending) service_cancels_pending--;
	/* A refused cancel may leave a menu alive. Every new page queries the
	 * adapter before sending, rather than submitting a new code as its reply. */
}

static void service_cancel(void)
{
	static const char cancel[] = "AT+FLIPUSSD=\n";
	if (!service.session) return;
	service.session = false;
	service_cancels_pending++;
	job_run_argv_input(service_client, cancel, sizeof cancel - 1, service_cancel_done, service_token(SERVICE_JOB_CANCEL), true);
}

static void service_timer_stop(void) { if (service.timer) { lv_timer_delete(service.timer); service.timer = NULL; } }

static void service_show(int state)
{
	service.state = state;
	bool sending = state == SERVICE_SENDING, question = state == SERVICE_QUESTION;
	page_loading_active(service.loading, sending && page_top() == service.page);
	if (sending) lv_obj_add_flag(service.body, LV_OBJ_FLAG_HIDDEN); else lv_obj_remove_flag(service.body, LV_OBJ_FLAG_HIDDEN);
	/* The reply field takes keys and shows the input mode only while there is a question. */
	if (question) { lv_obj_remove_flag(service.reply, LV_OBJ_FLAG_HIDDEN); lv_group_add_obj(service.page->group, service.reply); lv_group_focus_obj(service.reply); }
	else { lv_obj_add_flag(service.reply, LV_OBJ_FLAG_HIDDEN); lv_group_remove_obj(service.reply); }
	page_set_softkeys(service.page, "", sending ? "" : question ? "Send" : "OK", sending || question ? "Cancel" : "Back");
}

/* The page leaves the stack only when it is on top; under a call screen it waits for its turn. */
static void service_leave(const char *toast)
{
	service_timer_stop();
	service_cancel();
	service.state = SERVICE_CLOSED;
	if (page_top() != service.page) { service.leave = toast ? toast : ""; return; }
	if (toast && *toast) shell_toast_outcome(toast);
	page_pop();
}

static void service_timeout(lv_timer_t *timer) { (void)timer; service.timer = NULL; service_leave("No answer"); }

static void service_wait(void)
{
	timer_once(&service.timer, SERVICE_WAIT_MS, service_timeout, NULL); /* deleted by LVGL after it ran once */
}

static bool service_line(const char *output, const char *line) { return job_output_line(output, line); }

static void service_sent(int status, const char *output, void *user)
{
	if (!service_current(user, SERVICE_JOB_SEND)) return;          /* an earlier page or session */
	service.send_pending = false;
	if (service.state != SERVICE_SENDING) return; /* an event already supplied the answer */
	if (!output) output = "";
	if (!status && service_line(output, "OK")) return;             /* accepted: the answer comes as an event */
	if (service_line(output, "ERROR service code cancelled")) return;
	/* Nothing of ours is held by the adapter after a refusal. "busy": the radio still owes an answer to an
	 * earlier send; the user tries again, nothing is resent from here. */
	bool busy = service_line(output, "ERROR service code busy");
	if (service.reply_sent && !busy) { service.reply_sent = false; service_timer_stop(); shell_toast("Could not send"); service_show(SERVICE_QUESTION); return; }
	if (!service.reply_sent) service.session = false;
	service_leave(busy ? "Try again" : "Could not send");
}

static bool service_valid(const char *code)
{
	size_t length = strlen(code);
	if (!length || length > SERVICE_CODE_MAX) return false;
	for (size_t i = 0; i < length; i++) if ((unsigned char)code[i] < 0x20 || code[i] == '"' || code[i] == 0x7f) return false;
	return true;
}

static void service_send(const char *code, bool reply)
{
	char payload[16 + SERVICE_CODE_MAX];
	int length = snprintf(payload, sizeof payload, "AT+FLIPUSSD=%s\n", code);
	service.preparing = false;
	service.send_pending = true; service.session = true; service.reply_sent = reply;
	service_show(SERVICE_SENDING);
	service_wait();
	job_run_argv_input(service_client, payload, (size_t)length, service_sent, service_token(SERVICE_JOB_SEND), false);
}

static bool service_key(page_t *page, int code)
{
	(void)page;
	if (code == K_UP || code == K_DOWN) {
		if (service.state == SERVICE_ANSWER || service.state == SERVICE_QUESTION)
		{
			/* Three lines per press, bounded by the final line. */
			int step = SERVICE_SCROLL_LINES * (lv_font_get_line_height(lv_obj_get_style_text_font(service.text, 0)) + lv_obj_get_style_text_line_space(service.text, 0));
			lv_obj_scroll_by_bounded(service.body, 0, code == K_UP ? step : -step, LV_ANIM_OFF);
		}
		return true;
	}
	if (code != K_OK) return service.state == SERVICE_SENDING && code != K_BACK && code != K_SOFT_RIGHT && code != K_CALL;
	if (service.state == SERVICE_ANSWER) page_pop();
	else if (service.state == SERVICE_QUESTION) {
		if (service.send_pending || service.query_pending) { shell_toast("In progress"); return true; }
		const char *reply = lv_textarea_get_text(service.reply);
		if (!service_valid(reply)) { if (*reply) shell_toast("Could not send"); return true; }
		service_send(reply, true);                  /* the field keeps the reply until the network answers */
	}
	return true;
}

static void service_queried(int status, const char *output, void *user)
{
	if (!service_current(user, SERVICE_JOB_QUERY) || !service.query_pending) return;
	service.query_pending = false;
	/* What the adapter holds must agree with what is shown; an answer that was missed is not guessed from a file. */
	bool idle = service_line(output, "+FLIPUSSD: 0"), sent = service_line(output, "+FLIPUSSD: 1"), asked = service_line(output, "+FLIPUSSD: 2");
	if (status || !service_line(output, "OK") || !(idle || sent || asked)) { service_leave("No answer"); return; }
	if (service.state == SERVICE_SENDING && !service.send_pending && idle) { service.session = false; service_leave("No answer"); }
	else if (service.state == SERVICE_SENDING && asked) service_leave("No answer");
	else if (service.state == SERVICE_QUESTION && (idle || sent)) { service.session = !idle; service_leave("No answer"); }
}

static void service_shown(page_t *page)
{
	(void)page;
	if (service.state == SERVICE_CLOSED) { const char *toast = service.leave; service.leave = NULL; if (toast && *toast) shell_toast_outcome(toast); page_pop(); return; }
	page_loading_active(service.loading, service.state == SERVICE_SENDING);
	if (!service.preparing && !service.query_pending && (service.state == SERVICE_SENDING || service.state == SERVICE_QUESTION)) {
		static const char query[] = "AT+FLIPUSSD?\n";
		service.query_pending = true;
		job_run_argv_input(service_client, query, sizeof query - 1, service_queried, service_token(SERVICE_JOB_QUERY), false);
	}
}

static void service_hidden(page_t *page) { (void)page; page_loading_active(service.loading, false); }

static void service_destroyed(page_t *page)
{
	(void)page;
	void *send = service_token(SERVICE_JOB_SEND), *query = service_token(SERVICE_JOB_QUERY);
	void *prepare = service_token(SERVICE_JOB_PREPARE);
	bool pending = service.send_pending;
	service_timer_stop();
	service_cancel();                                   /* its own job, with this generation's cancel token */
	memset(&service, 0, sizeof service);
	service_generation++;                               /* everything still on its way belongs to nobody */
	if (pending) job_cancel_user(send);
	job_cancel_user(query);
	job_cancel_user(prepare);
}

static bool service_page(void)
{
	page_t *page = page_push("Service");
	if (!page) return false;
	service_generation++;
	memset(&service, 0, sizeof service);
	service.page = page;
	page->on_key = service_key; page->on_destroy = service_destroyed; page->on_show = service_shown; page->on_hide = service_hidden;
	lv_obj_remove_flag(page->root, LV_OBJ_FLAG_SCROLLABLE);
	service.body = page_list(page);
	lv_obj_add_flag(service.body, LV_OBJ_FLAG_USER_1);                      /* fills the page above the reply field */
	service.text = page_label(service.body, "", NULL);
	service.reply = page_textarea(page, page->root, "", false, false, true);
	lv_textarea_set_max_length(service.reply, SERVICE_CODE_MAX);
	lv_obj_add_flag(service.reply, LV_OBJ_FLAG_USER_1);                     /* digits first (shell glue) */
	service.loading = page_loading(page->root);
	lv_obj_add_flag(service.loading, LV_OBJ_FLAG_IGNORE_LAYOUT);
	lv_obj_center(service.loading);
	return true;
}

static void service_prepared(int status, const char *output, void *user)
{
	if (!service_current(user, SERVICE_JOB_PREPARE) || !service.preparing) return;
	service.preparing = false;
	if (!status && service_line(output, "OK") && service_line(output, "+FLIPUSSD: 0")) {
		service_send(service.code, false);
		return;
	}
	service.session = !status && (service_line(output, "+FLIPUSSD: 1") || service_line(output, "+FLIPUSSD: 2"));
	service_leave(service.session ? "Try again" : "Could not send");
}

void service_open(const char *code)
{
	if (!code || !service_valid(code)) { shell_toast("Could not send"); return; }
	if (service.page) { page_reveal(service.page); return; }           /* one session at a time */
	if (service_cancels_pending) { shell_toast("Try again"); return; }
	if (!service_page()) return;
	snprintf(service.code, sizeof service.code, "%s", code);
	service.preparing = true;
	service_show(SERVICE_SENDING);
	service_wait();
	static const char query[] = "AT+FLIPUSSD?\n";
	job_run_argv_input(service_client, query, sizeof query - 1, service_prepared, service_token(SERVICE_JOB_PREPARE), false);
}

/* The adapter's file: "<type>\n<text>". True only for a regular file that states this event's type and holds
 * exactly this event's number of text bytes, valid UTF-8 without control characters other than line breaks. */
static bool service_read(int type, unsigned bytes, char *text, size_t capacity)
{
	const char *path = getenv("FLIP_USSD_FILE");
	char content[SERVICE_TEXT_MAX + 4];
	if (bytes > SERVICE_TEXT_MAX || bytes >= capacity) return false;
	int fd = open(path ? path : "/run/flip/ussd", O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
	if (fd < 0) return false;
	struct stat st;
	size_t used = 0;
	bool valid = !fstat(fd, &st) && S_ISREG(st.st_mode);
	while (valid && used < sizeof content) {
		ssize_t n = read(fd, content + used, sizeof content - used);
		if (n < 0 && errno == EINTR) continue;
		if (n < 0) valid = false;
		if (n <= 0) break;
		used += (size_t)n;
	}
	close(fd);
	if (!valid || used != (size_t)bytes + 2 || content[0] != '0' + type || content[1] != '\n') return false;
	const unsigned char *s = (const unsigned char *)content + 2;
	for (size_t i = 0; i < bytes;) {
		unsigned char c = s[i];
		size_t more = c < 0x80 ? 0 : (c & 0xe0) == 0xc0 ? 1 : (c & 0xf0) == 0xe0 ? 2 : (c & 0xf8) == 0xf0 ? 3 : 4;
		if (more == 4 || i + more >= bytes || (c < 0x20 && c != '\n' && c != '\r' && c != '\t') || c == 0x7f) return false;
		for (size_t k = 1; k <= more; k++) if ((s[i + k] & 0xc0) != 0x80) return false;
		if ((more == 1 && c < 0xc2) || (more == 2 && ((c == 0xe0 && s[i+1] < 0xa0) || (c == 0xed && s[i+1] >= 0xa0))) ||
		    (more == 3 && (c > 0xf4 || (c == 0xf0 && s[i+1] < 0x90) || (c == 0xf4 && s[i+1] >= 0x90)))) return false;
		i += more + 1;
	}
	/* Networks use LF, CRLF or CR. Keep byte-count validation on the raw
	 * reply, then normalise its display text instead of rejecting a real menu. */
	size_t written=0;
	for (size_t i=0;i<bytes;i++) {
		if (s[i]=='\r') { text[written++]='\n'; if (i+1<bytes && s[i+1]=='\n') i++; }
		else text[written++]=s[i]=='\t' ? ' ':(char)s[i];
	}
	text[written] = 0;
	return true;
}

void service_event(const char *event)
{
	static const char prefix[] = "+FLIPUSSD: ";
	if (!event || strncmp(event, prefix, sizeof prefix - 1)) return;
	const char *at = event + sizeof prefix - 1;
	if (at[0] < '0' || at[0] > '5' || at[1] != ',' || at[2] < '0' || at[2] > '9') return;   /* also "discarded" */
	int type = at[0] - '0';
	unsigned bytes = 0, digits = 0;
	for (at += 2; *at >= '0' && *at <= '9'; at++) { if (++digits > 4) return; bytes = bytes * 10 + (unsigned)(*at - '0'); }
	if (*at && *at != '\n' && *at != '\r') return;
	if (service_cancels_pending) return; /* a late reply cannot reopen a page being cancelled */
	char text[SERVICE_TEXT_MAX + 1] = "";
	bool readable = (type <= 2 && bytes) ? service_read(type, bytes, text, sizeof text) : false;
	bool shows = (type == 0 || type == 1 || type == 2) && bytes;
	if (!service.page) {
		/* A message the network starts by itself: only something that can be shown opens the page. */
		if (!shows || !readable || !service_page()) return;
		service.session = type == 1;
	} else if (service.state == SERVICE_CLOSED) return;                 /* already leaving */
	service.preparing = false;
	/* A new network indication supersedes a state snapshot requested earlier. */
	if (service.query_pending) {
		service.query_pending = false;
		job_cancel_user(service_token(SERVICE_JOB_QUERY));
	}
	service_timer_stop();
	if (type == 1) service.session = true; else service.session = false;   /* 0, 2..5: the network ended it */
	if (shows && readable) {
		lv_label_set_text(service.text, text);
		lv_obj_scroll_to_y(service.body, 0, LV_ANIM_OFF);
		lv_textarea_set_text(service.reply, "");
		service_show(type == 1 ? SERVICE_QUESTION : SERVICE_ANSWER);
		return;
	}
	service_leave(type == 4 ? "Not supported" : "No answer");
}

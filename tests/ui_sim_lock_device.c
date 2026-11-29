/* SIM PIN / PUK (sim_lock.c) on the real ARM GUI objects under QEMU: real LVGL, shell, pages, the shared code field,
 * confirmation, Settings rows, Dialer. Stand-ins inside this file replace only the transport (job_run_argv_input /
 * job_cancel_user, at the AT+FLIP level of build/tools/rild-simpin.h), the toast recorder and the radio backend's
 * status file (written here with the PID of a process named flip-rild that tools/ui-sim-lock-test.sh starts).
 * The SIM is simulated in this file; nothing reaches a modem, a SIM or a network, and no code is printed.
 *   tools/ui-sim-lock-test.sh        builds and runs it;   SIM_LOCK_PREVIEW=<state> renders a capture */
#define _GNU_SOURCE
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#define job_run_argv_input sim_test_job
#define job_cancel_user sim_test_cancel
#define shell_toast sim_test_toast
#define shell_toast_outcome sim_test_toast
#include "../build/gui/apps.c"
#include "../build/gui/service.c"
#include "../build/gui/sim_lock.c"
#undef shell_toast
#undef shell_toast_outcome
#include <assert.h>
void shell_toast(const char *text);

/* ---- the simulated SIM, answering as the adapter does ---- */
static struct { int state; char pin[9], puk[9]; int pin_left, puk_left, locked; } card;
static long rild_pid;
static const char *status_path;
static void publish(int state)                  /* what flip-rild writes after the SIM state changed */
{
	char temporary[300]; snprintf(temporary, sizeof temporary, "%s.tmp", status_path);
	FILE *f = fopen(temporary, "w"); assert(f);
	fprintf(f, "%ld %d -1 -1 99 0\n", rild_pid, state); assert(!fclose(f)); assert(!rename(temporary, status_path));
}
static void card_status(void) { publish(card.state == 1 ? 1 : 2); }
static long rild_pids[2];                       /* two live stand-ins: an adapter restart is a new backend PID */
static void backend_restart(void) { rild_pid = rild_pid == rild_pids[0] ? rild_pids[1] : rild_pids[0]; }

struct sent { char payload[96]; job_cb cb; void *user; bool home, active; };
static struct sent sent[400]; static unsigned jobs;
static bool automatic = true;                    /* answer every SIM request on the next pass of the loop */
static const char *forced;                       /* the next submission's answer, whatever the SIM would say */
static int forced_status;
void sim_test_job(const char *const argv[], const void *input, size_t size, job_cb cb, void *user, bool home)
{
	assert(argv && argv[0] && !strcmp(argv[0], "flip-modemd") && argv[1] && !strcmp(argv[1], "-c-") && !argv[2]);   /* nothing in argv */
	assert(jobs < 400 && size && size < sizeof sent[0].payload && ((const char *)input)[size - 1] == '\n' && !memchr(input, 0, size));
	memcpy(sent[jobs].payload, input, size); sent[jobs].payload[size] = 0;
	bool sim = strncmp(sent[jobs].payload, "AT+FLIPECC=", 11) != 0;
	assert(!sim || home);                         /* every SIM request outlives Home: its answer still counts */
	sent[jobs].cb = cb; sent[jobs].user = user; sent[jobs].home = home; sent[jobs].active = true; jobs++;
}
void sim_test_cancel(void *user)
{
	for (unsigned i = 0; i < jobs; i++) if (sent[i].active && sent[i].user == user) { sent[i].active = false; sent[i].cb(130, "", user); }
}
static bool digits(const char *s, size_t least, size_t most)
{
	size_t n = strspn(s, "0123456789"); return n == strlen(s) && n >= least && n <= most;
}
/* The adapter's reply to one request, from the simulated SIM. */
static void reply_for(const char *request, char *out, size_t size, int *status)
{
	char a[16] = "", b[16] = ""; int mode = -1; *status = 0;
	if (!strcmp(request, "AT+CPIN?\n")) snprintf(out, size, "+CPIN: %s\nOK\n", card.state == 1 ? "READY" : card.state == 2 ? "SIM PIN" : "SIM PUK");
	else if (!strcmp(request, "AT+EPINC\n")) snprintf(out, size, "+EPINC: %d, 3, %d, 10\nOK\n", card.pin_left, card.puk_left);
	else if (!strcmp(request, "AT+FLIPPINLOCK?\n")) snprintf(out, size, "+FLIPPINLOCK: %d\nOK\n", card.locked);
	else if (sscanf(request, "AT+FLIPPIN=%15[0-9]\n", a) == 1) {
		assert(digits(a, 4, 8) && card.state == 2);
		if (!strcmp(a, card.pin)) { card.state = 1; card.pin_left = 3; snprintf(out, size, "OK\n"); }
		else { if (!--card.pin_left) card.state = 3; snprintf(out, size, "+FLIPPIN: %d\nERROR sim code 3\n", card.pin_left); *status = 1; }
	} else if (sscanf(request, "AT+FLIPPUK=%15[0-9],%15[0-9]\n", a, b) == 2) {
		assert(digits(a, 8, 8) && digits(b, 4, 8) && card.state == 3 && card.puk_left > 0);
		if (!strcmp(a, card.puk)) { card.state = 1; card.pin_left = 3; card.puk_left = 10; snprintf(card.pin, sizeof card.pin, "%.8s", b); snprintf(out, size, "OK\n"); }
		else { --card.puk_left; snprintf(out, size, "+FLIPPIN: %d\nERROR sim code 3\n", card.puk_left); *status = 1; }
	} else if (sscanf(request, "AT+FLIPPINLOCK=%d,%15[0-9]\n", &mode, a) == 2 || sscanf(request, "AT+FLIPPINCHANGE=%15[0-9],%15[0-9]\n", a, b) == 2) {
		assert(digits(a, 4, 8) && card.state == 1);
		if (!strcmp(a, card.pin)) {
			card.pin_left = 3;
			if (mode >= 0) card.locked = mode; else snprintf(card.pin, sizeof card.pin, "%.8s", b);
			snprintf(out, size, "OK\n");
		} else { if (!--card.pin_left) card.state = 3; snprintf(out, size, "+FLIPPIN: %d\nERROR sim code 3\n", card.pin_left); *status = 1; }
	} else { fprintf(stderr, "unexpected request\n"); abort(); }
}
static bool submission(const char *payload) { return !strncmp(payload, "AT+FLIPP", 8) && strcmp(payload, "AT+FLIPPINLOCK?\n"); }
static void answer(unsigned i)
{
	assert(i < jobs && sent[i].active); sent[i].active = false;
	char out[96]; int status;
	if (forced && submission(sent[i].payload)) { snprintf(out, sizeof out, "%s", forced); status = forced_status; forced = NULL; }
	else reply_for(sent[i].payload, out, sizeof out, &status);
	sent[i].cb(status, out, sent[i].user);
}
static void reply_at(int line, unsigned i, int status, const char *out)
{
	if (i >= jobs || !sent[i].active) { fprintf(stderr, "%s:%d: request %u is not pending (%u sent)\n", __FILE__, line, i, jobs); abort(); }
	sent[i].active = false; sent[i].cb(status, out, sent[i].user);
}
#define reply(i, status, out) reply_at(__LINE__, (unsigned)(i), status, out)
static void pump(void)
{
	if (!automatic) return;
	for (unsigned i = 0; i < jobs; i++) if (sent[i].active && strncmp(sent[i].payload, "AT+FLIPECC=", 11)) answer(i);
}
static int last(const char *prefix) { for (int i = (int)jobs - 1; i >= 0; i--) if (!strncmp(sent[i].payload, prefix, strlen(prefix))) return i; return -1; }
static unsigned count(const char *prefix) { unsigned n = 0; for (unsigned i = 0; i < jobs; i++) if (!strncmp(sent[i].payload, prefix, strlen(prefix))) n++; return n; }

static char toasts[200][64]; static unsigned toast_count; static bool preview;
void sim_test_toast(const char *text) { assert(toast_count < 200); snprintf(toasts[toast_count++], sizeof toasts[0], "%s", text); if (preview) shell_toast(text); }
#define TOAST(text) do { if (!toast_count || strcmp(toasts[toast_count - 1], text)) { fprintf(stderr, "%s:%d: last toast \"%s\", expected \"%s\"\n", __FILE__, __LINE__, toast_count ? toasts[toast_count - 1] : "", text); abort(); } } while (0)

static void run_ui(int ms) { for (long long end = plat_now_ms() + ms; plat_now_ms() < end;) { pump(); lv_timer_handler(); plat_poll(5); } pump(); lv_timer_handler(); }
static void tick(void) { apps_tick(); shell_tick(); run_ui(20); apps_tick(); shell_tick(); run_ui(20); }
static void key(int code) { shell_key(code, 1); shell_key(code, 0); run_ui(30); }
static void type(const char *text) { for (; *text; text++) key(*text == '0' ? K_0 : K_1 + (*text - '1')); }
static const char *title(void) { return page_top()->title; }
static const char *field(void) { return sim.guard.field && page_top() == sim.guard.page ? lv_textarea_get_text(sim.guard.field) :
                                        sim.settings.field ? lv_textarea_get_text(sim.settings.field) : ""; }
static const char *note(struct flow *f) { return lv_label_get_text(f->note); }
int shell_state_roles(const lv_obj_t *objects[7]);
static const char *shown_key(unsigned which) { const lv_obj_t *o[7]; shell_state_roles(o); return lv_label_get_text(o[1 + which]); }
#define KEYS(l, m, r) do { page_refresh_softkeys(); if (strcmp(shown_key(0), l) || strcmp(shown_key(1), m) || strcmp(shown_key(2), r)) { \
	fprintf(stderr, "%s:%d: softkeys \"%s\" \"%s\" \"%s\"\n", __FILE__, __LINE__, shown_key(0), shown_key(1), shown_key(2)); abort(); } } while (0)
#define TITLE(t) do { if (strcmp(title(), t)) { fprintf(stderr, "%s:%d: title \"%s\", expected \"%s\"\n", __FILE__, __LINE__, title(), t); abort(); } } while (0)
static bool wiped(const struct flow *f) { for (unsigned i = 0; i < sizeof f->code; i++) if (f->code[i] || f->fresh[i]) return false; return true; }
static lv_obj_t *find_switch(lv_obj_t *o)
{
	if (lv_obj_check_type(o, &lv_switch_class)) return o;
	for (uint32_t i = 0; i < lv_obj_get_child_count(o); i++) { lv_obj_t *s = find_switch(lv_obj_get_child(o, i)); if (s) return s; }
	return NULL;
}
static bool focused_disabled(void) { lv_obj_t *f = lv_group_get_focused(page_top()->group); return f && lv_obj_has_state(f, LV_STATE_DISABLED); }
static void sim_new(int state, int locked)
{
	card.state = state; card.locked = locked; card.pin_left = 3; card.puk_left = 10;
	snprintf(card.pin, sizeof card.pin, "1234"); snprintf(card.puk, sizeof card.puk, "12345678");
	card_status(); tick();
}
/* The title of the focused setting row (page_setting_row: icon, then a column of title and summary). */
static const char *row_title(void)
{
	lv_obj_t *row = lv_group_get_focused(page_top()->group), *text = row ? lv_obj_get_child(row, 1) : NULL;
	return text && lv_obj_get_child_count(text) ? lv_label_get_text(lv_obj_get_child(text, 0)) : "";
}
/* Settings > Security > SIM card lock through the real Settings rows. */
static void open_lock_settings(void)
{
	settings_open(); run_ui(50); TITLE("Settings");
	for (int i = 0; i < 20 && strcmp(row_title(), "Security"); i++) key(K_DOWN);
	key(K_OK); TITLE("Security");
	for (int i = 0; i < 5 && strcmp(row_title(), "SIM card lock"); i++) key(K_DOWN);   /* after Screen lock */
	key(K_OK); TITLE("SIM card lock"); run_ui(50);
}
static bool lock_switch_on(void) { lv_obj_t *s = find_switch(page_top()->root); assert(s); return lv_obj_has_state(s, LV_STATE_CHECKED); }
/* No code ever reaches a toast. */
static void toasts_clean(void)
{
	static const char *const codes[] = {"1234", "1111", "2222", "3333", "5678", "4321", "12345678", "87654321", "9999"};
	for (unsigned i = 0; i < toast_count; i++) for (unsigned c = 0; c < sizeof codes / sizeof *codes; c++) assert(!strstr(toasts[i], codes[c]));
}
static void events_clean(void)
{
	const char *path = getenv("FLIPUI_EVENTS"); FILE *f = path ? fopen(path, "r") : NULL;
	if (!f) return;
	char line[512]; while (fgets(line, sizeof line, f)) assert(!strstr(line, "1234") && !strstr(line, "12345678"));
	fclose(f);
}

static void preview_state(const char *state)
{
	bool settings_page = !strncmp(state, "settings", 8);
	if (!strncmp(state, "unusable", 8)) { card.state = 3; card.locked = 1; card.pin_left = card.puk_left = 0; card_status(); tick(); return; }
	if (settings_page) {
		if (strstr(state, "nosim")) { publish(0); tick(); open_lock_settings(); return; }
		if (strstr(state, "unavailable")) { sim_new(1, 0); automatic = false; open_lock_settings(); reply(last("AT+FLIPPINLOCK?"), 1, ""); run_ui(30); automatic = true; return; }
		sim_new(1, strstr(state, "-on") || strstr(state, "change") ? 1 : 0); open_lock_settings();
		if (strstr(state, "pin")) { key(K_OK); type("12"); }
		if (strstr(state, "wrong")) { key(K_OK); type("1111"); key(K_OK); type("12"); }
		if (strstr(state, "change")) { key(K_DOWN); key(K_OK); type("1234"); key(K_OK); type("56"); }
		return;
	}
	if (!strncmp(state, "puk", 3)) { sim_new(3, 1); }
	else sim_new(2, 1);
	if (!strncmp(state, "pin-wrong", 9)) { type("1111"); key(K_OK); type("12"); }
	else if (!strncmp(state, "pin-last", 8)) { type("1111"); key(K_OK); type("2222"); key(K_OK); }
	else if (!strncmp(state, "pin-typed", 9)) type("1234");
	else if (!strncmp(state, "sending", 7)) { automatic = false; type("1234"); key(K_OK); }
	else if (!strncmp(state, "puk-new", 7)) { type("12345678"); key(K_OK); type("56"); }
	else if (!strncmp(state, "puk-mismatch", 12)) { type("12345678"); key(K_OK); type("5678"); key(K_OK); type("5679"); key(K_OK); }
	else if (!strncmp(state, "puk-confirm", 11)) { type("12345678"); key(K_OK); type("5678"); key(K_OK); type("5678"); key(K_OK); }
	else if (!strncmp(state, "puk-wrong", 9)) { type("87654321"); key(K_OK); type("5678"); key(K_OK); type("5678"); key(K_OK); key(K_SOFT_LEFT); }
	else if (!strncmp(state, "emergency", 9)) { key(K_SOFT_LEFT); type("5550100"); key(K_CALL); assert(sent[jobs - 1].active); reply(jobs - 1, 0, "{\"candidate\":false,\"category\":0}\nOK\n"); }
	else if (strncmp(state, "pin", 3) && strncmp(state, "puk", 3)) assert(!"state");
}

int main(void)
{
	assert(getenv("FLIPUI_FAKEFB") || getenv("FLIPUI_MOCK"));
	status_path = getenv("FLIPUI_MODEM_STATUS"); assert(status_path);
	const char *pid = getenv("SIM_LOCK_RILD_PID"); assert(pid); rild_pid = atol(pid); assert(rild_pid > 1);
	const char *state = getenv("SIM_LOCK_PREVIEW"); preview = state != NULL;
	publish(1); card.state = 1;
	plat_init(); shell_init(); apps_start(); shell_key(K_LID, 0);
	run_ui(300);
	if (preview) {
		preview_state(state);
		run_ui(1800);                                    /* every digit masked again (1.5 s), a toast still up (2.5 s) */
		shell_tick();
		plat_exit_code = 0;
		lv_timer_handler(); shell_shutdown(); plat_shutdown(); return 0;
	}
	page_t *home_page = page_top();
	{ const char *other = getenv("SIM_LOCK_RILD_PID2"); assert(other); rild_pids[0] = rild_pid; rild_pids[1] = atol(other);
	  assert(rild_pids[1] > 1 && rild_pids[1] != rild_pid); }

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 1\n");
	/* 1. A ready SIM: no unlock screen, nothing restricted, nothing asked of the SIM but the lock state. */
	sim_new(1, 0);
	assert(!sim.guard.page && !sim_lock_restricted() && page_top() == home_page && !count("AT+CPIN?") && !count("AT+FLIPPIN="));

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 2\n");
	/* 2. The SIM asks for its PIN: asked which code and how many tries, then the screen; no count at 3 / 3. */
	unsigned before = jobs;
	card.state = 2; card.locked = 1; card_status(); tick();
	assert(count("AT+CPIN?") == 1 && count("AT+EPINC") >= 1 && jobs > before);
	assert(sim.guard.page && page_top() == sim.guard.page && sim_lock_restricted()); TITLE("SIM PIN");
	assert(!*note(&sim.guard)); KEYS("Emergency", "", "");
	assert(lv_textarea_get_password_mode(sim.guard.field));                   /* the digits are masked */
	type("123"); KEYS("Emergency", "", "Erase"); type("4"); KEYS("Emergency", "OK", "Erase");
	key(K_SOFT_RIGHT); assert(!strcmp(field(), "123")); type("4");
	type("56789"); assert(!strcmp(field(), "12345678"));                    /* eight at most */
	key(K_SOFT_RIGHT); key(K_SOFT_RIGHT); key(K_SOFT_RIGHT); key(K_SOFT_RIGHT); key(K_SOFT_RIGHT); key(K_SOFT_RIGHT); key(K_SOFT_RIGHT); key(K_SOFT_RIGHT);
	assert(!*field()); KEYS("Emergency", "", "");
	key(K_SOFT_RIGHT); key(K_BACK); key(K_OK); assert(page_top() == sim.guard.page);      /* cannot be left */
	key(K_STAR); key(K_POUND); assert(!*field());

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 3\n");
	/* 3. No other app: Messages, Contacts, Camera keys do nothing; End comes back to the unlock screen. */
	key(K_MESSAGES); key(K_CONTACTS); key(K_CAMERA); assert(page_top() == sim.guard.page);
	type("12"); key(K_POWER); run_ui(30); assert(page_top() == sim.guard.page && !*field() && sim.guard.page);
	assert(page_top() != home_page);

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 4\n");
	/* 4. Emergency: the left softkey and the Call key open the emergency-only dialer; others refused. */
	key(K_SOFT_LEFT); TITLE("Emergency call"); KEYS("", "Call", "Back");
	key(K_MESSAGES); key(K_CONTACTS); key(K_CAMERA); TITLE("Emergency call");
	type("5550100"); key(K_CALL); { int e = last("AT+FLIPECC=5550100"); assert(e >= 0); reply((unsigned)e, 0, "{\"candidate\":false,\"category\":0}\nOK\n"); }
	run_ui(30); TOAST("Emergency call is not available on this number"); assert(!call_active); TITLE("Emergency call");
	{ struct dial_context *c = page_top()->ctx; lv_textarea_set_text(c->input, ""); }
	shell_key(K_1, 1); run_ui(DIAL_HOLD_MS + 40); shell_key(K_1, 0); run_ui(30);     /* no voicemail, no speed dial */
	assert(!count("AT+FLIPECC=1\n") && !call_active);                         /* nothing was dialled */
	key(K_BACK); key(K_BACK); assert(page_top() == sim.guard.page);
	key(K_CALL); TITLE("Emergency call"); key(K_BACK); assert(page_top() == sim.guard.page);

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 5\n");
	/* 5. Wrong PIN: cleared, said, counted as stock ("2 / 3 tries left"); the last one in the alert colour. */
	type("1111"); key(K_OK); assert(!strcmp(sent[last("AT+FLIPPIN=")].payload, "AT+FLIPPIN=1111\n"));
	TOAST("Incorrect PIN"); assert(!*field() && !strcmp(note(&sim.guard), "2 / 3 tries left") && wiped(&sim.guard)); TITLE("SIM PIN");
	type("2222"); key(K_OK); TOAST("Incorrect PIN"); assert(!strcmp(note(&sim.guard), "1 / 3 tries left"));
	assert(lv_color_eq(lv_obj_get_style_text_color(sim.guard.note, 0), lv_color_hex(0xb42318)));
	/* the screen going dark forgets what was typed (stock keyguard reset) */
	type("12"); shell_key(K_LID, 1); tick(); assert(!*field()); shell_key(K_LID, 0); run_ui(30);

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 6\n");
	/* 6. Third wrong PIN: the SIM now asks for its PUK; the screen follows what the SIM says. */
	type("3333"); key(K_OK); run_ui(50); TOAST("Incorrect PIN"); TITLE("PUK code"); assert(!*note(&sim.guard) && sim_lock_restricted());
	type("1234567"); KEYS("Emergency", "", "Erase"); type("8"); KEYS("Emergency", "OK", "Erase");
	key(K_OK); TITLE("New PIN"); KEYS("Emergency", "", "Back"); assert(!*field());
	key(K_SOFT_RIGHT); TITLE("PUK code"); assert(wiped(&sim.guard));        /* Back to the PUK, which is typed again */
	type("12345678"); key(K_OK); type("5678"); key(K_OK); TITLE("Confirm PIN");
	type("5679"); key(K_OK); TOAST("PINs don't match"); TITLE("New PIN");
	type("5678"); key(K_OK); type("5678"); key(K_OK);
	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 7\n");
	/* 7. Never one key press away: the shared confirmation, Unlock on the left, OK does nothing, Cancel restarts. */
	TITLE("Unlock SIM?"); KEYS("Unlock", "", "Cancel"); unsigned sends = count("AT+FLIPPUK=");
	key(K_OK); TITLE("Unlock SIM?"); key(K_SOFT_RIGHT); assert(page_top() == sim.guard.page); TITLE("PUK code"); assert(wiped(&sim.guard));
	assert(count("AT+FLIPPUK=") == sends && count("AT+FLIPPUK=") == 0);
	/* a wrong PUK: counted out of ten */
	type("87654321"); key(K_OK); type("5678"); key(K_OK); type("5678"); key(K_OK); key(K_SOFT_LEFT); run_ui(30);
	assert(!strcmp(sent[last("AT+FLIPPUK=")].payload, "AT+FLIPPUK=87654321,5678\n"));
	TOAST("Incorrect PUK"); TITLE("PUK code"); assert(!strcmp(note(&sim.guard), "9 / 10 tries left") && wiped(&sim.guard));
	/* Home with the confirmation open: both go, the unlock screen comes back empty */
	type("12345678"); key(K_OK); type("5678"); key(K_OK); type("5678"); key(K_OK); TITLE("Unlock SIM?");
	key(K_POWER); run_ui(30); assert(page_top() == sim.guard.page && wiped(&sim.guard)); TITLE("PUK code");
	/* the right PUK: the screen closes at once, the SIM gets its new PIN, nothing is shown again while it starts */
	type("12345678"); key(K_OK); type("5678"); key(K_OK); type("5678"); key(K_OK); key(K_SOFT_LEFT); run_ui(30);
	TOAST("PIN unblocked"); assert(!sim.guard.page && page_top() == home_page && !sim_lock_restricted() && wiped(&sim.guard));
	tick(); assert(!sim.guard.page);                                      /* the status file still says 2 */
	card_status(); tick(); assert(!sim.guard.page && sim.state == 1 && !strcmp(card.pin, "5678"));
	toasts_clean();

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 8\n");
	/* 8. Submission pending: loader, no keys but Emergency; End keeps the answer, which still lands. */
	sim_new(2, 1); assert(sim.guard.page); automatic = false;
	type("1234"); key(K_OK); unsigned pending = (unsigned)last("AT+FLIPPIN="); assert(sim.guard.sending && wiped(&sim.guard) && !*field());
	assert(lv_obj_has_flag(sim.guard.field, LV_OBJ_FLAG_HIDDEN) && !lv_obj_has_flag(sim.guard.loading, LV_OBJ_FLAG_HIDDEN)); KEYS("Emergency", "", "");
	type("99"); key(K_OK); key(K_BACK); assert(jobs == pending + 1 && !*field());
	key(K_POWER); run_ui(30); assert(page_top() == sim.guard.page && sim.guard.sending && sent[pending].active);
	kind_query(); unsigned asked_before = (unsigned)last("AT+CPIN?");                /* a state read still on its way */
	answer(pending); run_ui(30); TOAST("Code accepted"); assert(!sim.guard.page);
	reply(asked_before, 0, "+CPIN: SIM PIN\nOK\n"); run_ui(30); tick(); assert(!sim.guard.page && !sim_lock_restricted());
	automatic = true; card_status(); tick();

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 9\n");
	/* 9. Failures: adapter refusal, malformed-code refusal, transport failure (also what a timed-out job ends as):
	 *    said, the field cleared, the SIM asked again for its state and tries; nothing retried by itself. */
	static const struct { int status; const char *out; } failures[] = {
		{1, "+FLIPPIN: -1\nERROR sim code 43\n"}, {1, "ERROR invalid sim code\n"}, {1, ""}, {124, "TIMEOUT\n"}, {1, "ERROR radio is shutting down\n"}};
	sim_new(2, 1);
	for (unsigned i = 0; i < sizeof failures / sizeof *failures; i++) {
		unsigned kinds = count("AT+CPIN?"), tries = count("AT+EPINC"), sent_pins = count("AT+FLIPPIN=");
		forced = failures[i].out; forced_status = failures[i].status;
		type("1234"); key(K_OK); run_ui(30);
		TOAST("SIM PIN operation failed"); assert(sim.guard.page && page_top() == sim.guard.page && !*field() && !sim.guard.sending);
		assert(count("AT+CPIN?") == kinds + 1 && count("AT+EPINC") > tries && count("AT+FLIPPIN=") == sent_pins + 1);
	}
	/* a wrong code whose count the adapter did not know: no number guessed, the SIM is asked */
	forced = "+FLIPPIN: -1\nERROR sim code 3\n"; forced_status = 1; type("1111"); key(K_OK); run_ui(30); TOAST("Incorrect PIN");
	assert(!*note(&sim.guard));                                               /* the SIM said 3: no count at 3 / 3 */

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 10\n");
	/* 10. Radio unavailable: the SIM state cannot be read; no guess, asked again after a while. */
	publish(0); tick(); assert(!sim.guard.page);
	automatic = false; card.state = 2; card_status(); tick();
	{ int k = last("AT+CPIN?"); reply((unsigned)k, 1, "ERROR RIL 2\n"); } run_ui(30);
	assert(!sim.guard.page && sim.kind == KIND_UNKNOWN && sim.retry_at);
	unsigned asked = count("AT+CPIN?"); tick(); assert(count("AT+CPIN?") == asked);       /* not hammered */
	sim.retry_at = plat_now_ms(); tick(); assert(count("AT+CPIN?") == asked + 1);
	automatic = true; run_ui(30); tick(); assert(sim.guard.page && page_top() == sim.guard.page);
	/* the backend restarting (no live process) changes nothing: the screen stays */
	{ long real = rild_pid; rild_pid = 1; publish(2); tick(); assert(sim.guard.page && sim_lock_restricted()); rild_pid = real; card_status(); tick(); assert(sim.guard.page); }

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 11\n");
	/* 11. SIM removed mid-entry: the screen goes and forgets; with the dialer above, it goes when uncovered. */
	type("12"); publish(0); tick(); assert(!sim.guard.page && !sim_lock_restricted() && wiped(&sim.guard)); TOAST("Incorrect PIN");
	card.state = 2; card_status(); tick(); assert(sim.guard.page);
	key(K_SOFT_LEFT); TITLE("Emergency call"); publish(0); tick(); TITLE("Emergency call"); key(K_BACK); key(K_BACK); assert(page_top() == home_page && !sim.guard.page);
	/* an answer for an earlier SIM state changes nothing */
	card.state = 2; card_status(); tick(); automatic = false; type("1234"); key(K_OK); pending = (unsigned)last("AT+FLIPPIN=");
	publish(0); tick(); assert(!sim.guard.page); card.state = 2; card_status(); tick();
	{ unsigned toasts_before = toast_count; reply(pending, 0, "OK\n"); run_ui(30); assert(toast_count == toasts_before && !sim.ready_until);
	  automatic = true; run_ui(30); tick(); assert(sim.guard.page && sim_lock_restricted()); }

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 12\n");
	/* 12. Airplane mode on: stock dismisses the SIM screen; it returns when airplane mode goes off. */
	{ char path[300]; assert(settings_path("flight_mode", path, sizeof path));
	  assert(settings_write_int("flight_mode", 1)); tick(); assert(!sim.guard.page && !sim_lock_restricted());
	  assert(settings_write_int("flight_mode", 0)); tick(); assert(sim.guard.page && page_top() == sim.guard.page); }
	/* a network lock is not a SIM PIN: no screen */
	publish(0); tick(); card.state = 2; automatic = false; card_status(); tick();
	reply((unsigned)last("AT+CPIN?"), 0, "+CPIN: PH-NET PIN\nOK\n"); run_ui(30); assert(!sim.guard.page && !sim_lock_restricted()); automatic = true;

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 13\n");
	/* 13. No PUK attempts left: stock removes the SIM screen; the status bar says why. */
	publish(0); tick(); card.puk_left = 1; card.state = 3; card_status(); tick(); TITLE("PUK code");
	type("87654321"); key(K_OK); type("5678"); key(K_OK); type("5678"); key(K_OK); key(K_SOFT_LEFT); run_ui(50); tick();
	TOAST("SIM is unusable"); assert(!sim.guard.page && !sim_lock_restricted() && sim_lock_unusable() && page_top() == home_page);
	key(K_MESSAGES); assert(page_top() != home_page); key(K_POWER); run_ui(30); assert(page_top() == home_page);

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 14\n");
	/* 14. Settings > Security > SIM card lock: the switch is what the SIM says; turning it asks the PIN. */
	publish(0); tick(); sim_new(1, 0); open_lock_settings(); tick();
	assert(sim_lock_settings_state() == 0 && !lock_switch_on() && !focused_disabled());
	key(K_DOWN); assert(!strcmp(row_title(), "Lock SIM card"));          /* Change SIM PIN only while locked: not focusable */
	key(K_OK); TITLE("SIM PIN"); KEYS("", "", "Back"); assert(sim.settings.page && !sim.guard.page);
	key(K_MESSAGES); TITLE("Messages"); key(K_BACK); TITLE("SIM PIN");      /* nothing restricted in Settings */
	key(K_BACK); TITLE("SIM card lock"); assert(!sim.settings.page);
	key(K_OK); type("1111"); key(K_OK); TOAST("Incorrect PIN"); TITLE("SIM PIN"); assert(!strcmp(note(&sim.settings), "2 / 3 tries left"));
	type("1234"); key(K_OK); assert(!strcmp(sent[last("AT+FLIPPINLOCK=")].payload, "AT+FLIPPINLOCK=1,1234\n"));
	TOAST("SIM card locked"); run_ui(50); TITLE("SIM card lock"); assert(sim_lock_settings_state() == 1 && lock_switch_on());
	assert(!strcmp(sent[last("AT+FLIPPINLOCK")].payload, "AT+FLIPPINLOCK?\n"));          /* read back after the change */
	/* Change PIN: current, new, confirm; a mismatch goes back to the new PIN */
	key(K_DOWN); assert(!focused_disabled()); key(K_OK); TITLE("Current PIN"); type("1234"); key(K_OK); TITLE("New PIN");
	type("4321"); key(K_OK); TITLE("Confirm PIN"); type("4320"); key(K_OK); TOAST("PINs don't match"); TITLE("New PIN");
	type("4321"); key(K_OK); type("4321"); key(K_OK); run_ui(30);
	assert(!strcmp(sent[last("AT+FLIPPINCHANGE=")].payload, "AT+FLIPPINCHANGE=1234,4321\n")); TOAST("SIM PIN changed");
	TITLE("SIM card lock"); assert(!strcmp(card.pin, "4321") && wiped(&sim.settings));
	/* an old PIN that is wrong: back to it, counted */
	key(K_OK); type("9999"); key(K_OK); type("1111"); key(K_OK); type("1111"); key(K_OK); run_ui(30);
	TOAST("Incorrect PIN"); TITLE("Current PIN"); assert(!strcmp(note(&sim.settings), "2 / 3 tries left") && wiped(&sim.settings)); key(K_BACK);
	/* refusals close the page with stock's words; the switch is read back */
	forced = "+FLIPPIN: -1\nERROR sim code 43\n"; forced_status = 1; key(K_UP); key(K_OK); type("4321"); key(K_OK); run_ui(30);
	TOAST("Can't disable PIN"); TITLE("SIM card lock"); assert(lock_switch_on());
	/* the lock state cannot be read: the switch cannot be used and says so */
	automatic = false; sim_lock_settings_query(); { int q = last("AT+FLIPPINLOCK?"); reply((unsigned)q, 1, "ERROR RIL 43\n"); } run_ui(30); automatic = true;
	assert(sim_lock_settings_state() < 0 && focused_disabled()); key(K_OK); TITLE("SIM card lock");
	sim_lock_settings_query(); run_ui(30); assert(sim_lock_settings_state() == 1);
	/* SIM removed with the PIN page open */
	key(K_OK); type("43"); publish(0); tick(); TOAST("No SIM"); TITLE("SIM card lock"); assert(!sim.settings.page && wiped(&sim.settings) && focused_disabled());
	/* the third wrong PIN in Settings: the page closes, the unlock screen for the PUK comes on top */
	sim_new(1, 1); key(K_UP); key(K_UP); assert(!strcmp(row_title(), "Lock SIM card")); key(K_OK); TITLE("SIM PIN"); card.pin_left = 1;
	type("1111"); key(K_OK); run_ui(30); TOAST("Incorrect PIN"); assert(!sim.settings.page);
	card_status(); tick(); TITLE("PUK code"); assert(sim_lock_restricted());
	key(K_POWER); run_ui(30); TITLE("PUK code");

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 15\n");
	/* 15. The radio backend restarts (a new adapter PID) with a code on its way: the old backend's answer belongs to
	 *     nothing. The request ends as a lost transport (stock's "SIM PIN operation failed" when the phone process
	 *     dies), the new backend is asked what the SIM wants and how many tries are left, and that is what shows. */
	publish(0); tick(); sim_new(2, 1); assert(sim.guard.page && page_top() == sim.guard.page); automatic = false;
	/* a correct PIN: its late OK neither dismisses the unlock screen nor starts the wait for a ready SIM */
	type("1234"); key(K_OK); pending = (unsigned)last("AT+FLIPPIN="); assert(sim.guard.sending);
	backend_restart(); card_status(); tick();
	TOAST("SIM PIN operation failed"); assert(!sim.guard.sending && !*field() && wiped(&sim.guard) && page_top() == sim.guard.page);
	assert((unsigned)last("AT+CPIN?") > pending && (unsigned)last("AT+EPINC") > pending);
	reply(last("AT+CPIN?"), 0, "+CPIN: SIM PIN\nOK\n"); reply(last("AT+EPINC"), 0, "+EPINC: 3, 3, 10, 10\nOK\n"); run_ui(30);
	{ unsigned toasts_before = toast_count; reply(pending, 0, "OK\n"); run_ui(30); tick();
	  assert(toast_count == toasts_before && sim.guard.page && sim_lock_restricted() && !sim.ready_until && sim.pin_left == 3); }
	/* a wrong PIN: the tries are the new backend's, the old count and toast change nothing */
	type("1111"); key(K_OK); pending = (unsigned)last("AT+FLIPPIN=");
	backend_restart(); card_status(); tick(); TOAST("SIM PIN operation failed");
	reply(last("AT+CPIN?"), 0, "+CPIN: SIM PIN\nOK\n"); reply(last("AT+EPINC"), 0, "+EPINC: 2, 3, 10, 10\nOK\n"); run_ui(30);
	assert(!strcmp(note(&sim.guard), "2 / 3 tries left"));
	{ unsigned toasts_before = toast_count; reply(pending, 1, "+FLIPPIN: 0\nERROR sim code 3\n"); run_ui(30); tick();
	  assert(toast_count == toasts_before && sim.pin_left == 2 && !strcmp(note(&sim.guard), "2 / 3 tries left")); TITLE("SIM PIN"); }
	/* nothing on its way: the unlock screen and what is typed stay (fail closed) while the new backend is asked */
	type("12"); backend_restart(); card_status(); tick();
	assert(page_top() == sim.guard.page && !strcmp(field(), "12") && sim_lock_restricted() && sim.pin_left < 0 && !*note(&sim.guard));
	reply(last("AT+CPIN?"), 0, "+CPIN: SIM PIN\nOK\n"); reply(last("AT+EPINC"), 0, "+EPINC: 2, 3, 10, 10\nOK\n"); run_ui(30);
	assert(!strcmp(field(), "12") && !strcmp(note(&sim.guard), "2 / 3 tries left"));
	/* a PUK on its way: said with the PUK's words, the PUK screen stays */
	automatic = true; publish(0); tick(); sim_new(3, 1); TITLE("PUK code"); automatic = false;
	type("12345678"); key(K_OK); type("5678"); key(K_OK); type("5678"); key(K_OK); key(K_SOFT_LEFT); run_ui(30);
	pending = (unsigned)last("AT+FLIPPUK="); assert(sim.guard.sending);
	backend_restart(); card_status(); tick(); TOAST("SIM PUK operation failed"); TITLE("PUK code"); assert(wiped(&sim.guard));
	reply(last("AT+CPIN?"), 0, "+CPIN: SIM PUK\nOK\n"); reply(last("AT+EPINC"), 0, "+EPINC: 0, 3, 10, 10\nOK\n"); run_ui(30);
	{ unsigned toasts_before = toast_count; reply(pending, 0, "OK\n"); run_ui(30); tick();
	  assert(toast_count == toasts_before && sim.guard.page && sim_lock_restricted() && !sim.ready_until); TITLE("PUK code"); }
	/* the wait after a correct code trusted the old backend: a new one is asked at once, and what it says stands */
	automatic = true; publish(0); tick(); sim_new(2, 1);
	type("1234"); key(K_OK); TOAST("Code accepted"); assert(!sim.guard.page && sim.ready_until);
	automatic = false; pending = jobs; backend_restart(); publish(2); tick(); assert(!sim.ready_until && (unsigned)last("AT+CPIN?") >= pending);
	reply(last("AT+CPIN?"), 0, "+CPIN: READY\nOK\n"); run_ui(30); tick(); assert(!sim.guard.page && !sim_lock_restricted());
	automatic = true; card_status(); tick(); assert(sim.state == 1);
	sim_new(2, 1); type("1234"); key(K_OK); TOAST("Code accepted"); assert(!sim.guard.page && sim.ready_until);
	automatic = false; pending = jobs; backend_restart(); publish(2); tick();     /* the modem reset locked the SIM again */
	reply(last("AT+CPIN?"), 0, "+CPIN: SIM PIN\nOK\n"); reply(last("AT+EPINC"), 0, "+EPINC: 3, 3, 10, 10\nOK\n"); run_ui(30); tick();
	assert(sim.guard.page && page_top() == sim.guard.page && sim_lock_restricted()); TITLE("SIM PIN");
	/* Settings: the lock change is said to have failed, the page closes, the switch is the new backend's reading */
	automatic = true; publish(0); tick(); sim_new(1, 0); open_lock_settings(); tick(); assert(!lock_switch_on());
	key(K_DOWN); key(K_UP); assert(!strcmp(row_title(), "Lock SIM card")); key(K_OK); TITLE("SIM PIN"); automatic = false;
	type("1234"); key(K_OK); pending = (unsigned)last("AT+FLIPPINLOCK="); assert(sim.settings.sending);
	backend_restart(); card_status(); tick(); TOAST("Can't enable PIN"); TITLE("SIM card lock"); assert(!sim.settings.page);
	assert((unsigned)last("AT+FLIPPINLOCK?") > pending); reply(last("AT+FLIPPINLOCK?"), 0, "+FLIPPINLOCK: 1\nOK\n"); run_ui(30);
	assert(sim_lock_settings_state() == 1 && lock_switch_on());
	{ unsigned toasts_before = toast_count; reply(pending, 0, "OK\n"); run_ui(30); tick();
	  assert(toast_count == toasts_before && !sim.settings.page && sim_lock_settings_state() == 1); TITLE("SIM card lock"); }
	/* a ready SIM: the old backend's tries and lock state are unknown at once and read again from the new one */
	key(K_OK); TITLE("SIM PIN"); type("1111"); key(K_OK); reply(last("AT+FLIPPINLOCK="), 1, "+FLIPPIN: 2\nERROR sim code 3\n");
	run_ui(30); TOAST("Incorrect PIN"); assert(!strcmp(note(&sim.settings), "2 / 3 tries left") && sim_lock_settings_state() == 1);
	{ unsigned tries = count("AT+EPINC"), locks = count("AT+FLIPPINLOCK?");
	  backend_restart(); card_status(); tick();
	  assert(sim.pin_left < 0 && sim_lock_settings_state() < 0 && count("AT+EPINC") == tries + 1 && count("AT+FLIPPINLOCK?") == locks + 1); }
	reply(last("AT+FLIPPINLOCK?"), 0, "+FLIPPINLOCK: 1\nOK\n"); reply(last("AT+EPINC"), 0, "+EPINC: 1, 3, 10, 10\nOK\n"); run_ui(30);
	assert(sim_lock_settings_state() == 1 && !strcmp(note(&sim.settings), "1 / 3 tries left")); TITLE("SIM PIN");
	key(K_BACK); TITLE("SIM card lock"); assert(lock_switch_on());
	key(K_POWER); run_ui(30); automatic = true;

	if (getenv("SIM_LOCK_TRACE")) fprintf(stderr, "step 16\n");
	/* 16. A failed state read is asked again whatever the SIM asked for before: the last wrong PIN moves the SIM to
	 *     its PUK, and a reread lost then still brings the PUK screen. A retry owed from before a correct code waits
	 *     with everything else for the ready SIM. */
	publish(0); tick(); sim_new(2, 1); assert(sim.kind == KIND_PIN); automatic = false;
	type("1111"); key(K_OK); reply(last("AT+FLIPPIN="), 1, "+FLIPPIN: 0\nERROR sim code 3\n"); run_ui(30); TOAST("Incorrect PIN");
	reply(last("AT+CPIN?"), 1, "ERROR RIL 2\n"); run_ui(30); assert(sim.kind == KIND_PIN && sim.retry_at);
	{ unsigned asked = count("AT+CPIN?"); tick(); assert(count("AT+CPIN?") == asked);           /* not hammered */
	  sim.retry_at = plat_now_ms(); tick(); assert(count("AT+CPIN?") == asked + 1); }
	reply(last("AT+CPIN?"), 0, "+CPIN: SIM PUK\nOK\n"); reply(last("AT+EPINC"), 0, "+EPINC: 0, 3, 10, 10\nOK\n"); run_ui(30); tick();
	TITLE("PUK code"); assert(sim_lock_restricted());
	automatic = true; publish(0); tick(); sim_new(2, 1); automatic = false;
	type("1111"); key(K_OK); reply(last("AT+FLIPPIN="), 1, "ERROR radio is shutting down\n"); run_ui(30); TOAST("SIM PIN operation failed");
	reply(last("AT+CPIN?"), 1, "ERROR RIL 2\n"); run_ui(30); assert(sim.retry_at);
	type("1234"); key(K_OK); reply(last("AT+FLIPPIN="), 0, "OK\n"); run_ui(30); TOAST("Code accepted");
	{ unsigned asked = count("AT+CPIN?"); if (sim.retry_at) sim.retry_at = plat_now_ms(); tick();
	  assert(!sim.retry_at && count("AT+CPIN?") == asked && !sim.guard.page && sim.ready_until); }
	automatic = true; card.state = 1; card_status(); tick(); assert(sim.state == 1 && !sim.guard.page);

	toasts_clean(); events_clean();
	for (unsigned i = 0; i < jobs; i++) assert(strlen(sent[i].payload) < 40);
	printf("sim lock device fixture: ok (%u requests, %u toasts)\n", jobs, toast_count);
	shell_shutdown(); plat_shutdown();
	return 0;
}

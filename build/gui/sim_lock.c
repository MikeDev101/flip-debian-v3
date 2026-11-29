/* SIM PIN and PUK: the unlock screen shown while the SIM asks for a code (stock keyguard: KeyguardSimPinView,
 * KeyguardSimPukView) and the code pages of Settings > Security > SIM card lock (stock IccLockSettings).
 * Design: docs/ui/sim-pin.md. Adapter: build/tools/rild-simpin.h, docs/telephony/R-sim-pin-abi.md.
 *
 *   sim_lock_tick()         follows the SIM state the radio backend publishes; shows and removes the unlock screen
 *   sim_lock_home()         End took the stack home: the unlock screen comes straight back while the SIM is locked
 *   sim_lock_restricted()   the SIM asks for its PIN or PUK: emergency calls only, no other app (shell, dialer)
 *   sim_lock_settings_*()   the lock switch (read back from the SIM) and Change PIN, for settings.c
 *
 * A code is typed, sent once and forgotten: it goes to the adapter on standard input (job_run_argv_input), is
 * never in a command line, an event, a log, a toast or a setting, and every buffer that held it is wiped as soon
 * as the request is submitted, when a page closes, on Home, and when the screen goes dark on the unlock screen
 * (stock resets the keyguard's entry on screen off).
 *
 * What the SIM says is shown, nothing is guessed: which code it asks for comes from AT+CPIN?, the attempts left
 * from AT+EPINC (read-only, through the ordinary passthrough) and from the adapter's answer to each try; no
 * number is shown when the SIM does not say it. Every request carries a serial: an answer for an earlier SIM
 * state, an earlier SIM or an earlier page changes nothing but the attempts it reports, and an answer from an
 * earlier radio backend (the adapter restarted, a new PID) changes nothing at all. */
#include "flipui.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum { KIND_UNKNOWN, KIND_NONE, KIND_PIN, KIND_PUK, KIND_OTHER };
enum { UNLOCK_PIN, UNLOCK_PUK, LOCK_ON, LOCK_OFF, CHANGE, SCREEN_UNLOCK, SCREEN_SET_PIN, SCREEN_SET_PASSWORD, SCREEN_CLEAR };
enum { STAGE_CODE, STAGE_NEW, STAGE_REPEAT };
enum { JOB_KIND, JOB_COUNT, JOB_SUBMIT, JOB_LOCK, JOB_SCREEN, JOB_KINDS = 5 };
enum { PIN_MIN = 4, PIN_MAX = 8, PUK_LENGTH = 8, RETRY_MS = 5000, READY_WAIT_MS = 15000 };
enum { CODE_MAX = 16 };                     /* the phone lock's secret (flip-lock: 4 to 16); the SIM's PIN stays 4-8 */

/* The words on these screens: stock JoySystemUI (TclKeyguardSimPinPukMeView) and TctSettings strings, shortened
 * where the stock text instructs (docs/ui/sim-pin.md). */
#define T_PIN        "SIM PIN"
#define T_PUK        "PUK code"
#define T_NEW        "New PIN"
#define T_REPEAT     "Confirm PIN"
#define T_OLD        "Current PIN"
#define S_EMERGENCY  "Emergency"
#define S_TRIES      "%d / %d tries left"
#define S_WRONG_PIN  "Incorrect PIN"
#define S_WRONG_PUK  "Incorrect PUK"
#define S_MISMATCH   "PINs don't match"
#define S_ACCEPTED   "Code accepted"
#define S_UNBLOCKED  "PIN unblocked"
#define S_FAILED     "SIM PIN operation failed"
#define S_PUK_FAILED "SIM PUK operation failed"
#define S_LOCKED     "SIM card locked"
#define S_UNLOCKED   "SIM card unlocked"
#define S_LOCK_FAIL  "Can't enable PIN"
#define S_UNLOCK_FAIL "Can't disable PIN"
#define S_CHANGED    "SIM PIN changed"
#define S_NO_SIM     "No SIM"
#define S_DEAD       "SIM is unusable"
enum { PIN_TRIES = 3, PUK_TRIES = 10 };      /* stock MAX_SIM_PIN_ATTEMPTS, MAX_SIM_PUK_ATTEMPTS */
/* The phone lock (docs/ui/screen-lock.md): stock JoySystemUI keyguard strings */
#define T_LOCK       "Lock code"          /* stock kg_pin_enter "Enter your Lock Code", shortened as "SIM PIN" is */
#define S_WRONG_LOCK_PIN "Wrong PIN"
#define S_WRONG_LOCK_PW  "Wrong password"
#define S_LOCK_WAIT  "Try again in %d seconds."
#define S_LOCK_WAIT1 "Try again in 1 second"
#define S_LOCK_FAILED "Screen lock unavailable"
/* Settings > Security > Screen lock (TctSettings ChooseLockPassword: "Confirm your PIN", "PINs don't match"),
 * shortened to the title bar as the SIM's pages are */
#define T_LOCK_OLD_PIN "Current PIN"
#define T_LOCK_OLD_PW  "Current password"
#define T_LOCK_NEW_PW  "New password"
#define T_LOCK_REPEAT_PW "Confirm password"
#define S_MISMATCH_PW  "Passwords don't match"
#define S_LOCK_SHORT_PW "Must contain a letter"
static const char *const lock_check[] = {"flip-lock", "check", NULL};
static const char *const lock_status[] = {"flip-lock", "status", NULL};

static const char *const modem_client[] = {"flip-modemd", "-c-", NULL};

struct flow {
	page_t *page, *confirm;
	lv_obj_t *field, *note, *loading;
	int purpose, stage, mode;      /* mode: the field's entry, set when it changes (SIM PIN, lock PIN, password) */
	bool sending;                  /* a code is with the adapter; the answer is still owed */
	bool closing;                  /* close as soon as the page is on top again */
	unsigned request;              /* serial of the submission in flight */
	char code[CODE_MAX + 1];       /* PIN, PUK, old PIN or the phone lock's secret, held between stages only */
	char fresh[CODE_MAX + 1];      /* the new PIN, until it is confirmed and sent */
};

static struct {
	int state;                     /* last SIM state a live backend published (plat_modem): -1 none yet */
	long pid;                      /* that backend */
	int kind;                      /* what the SIM asks for, from AT+CPIN? */
	int pin_left, puk_left;        /* -1: the SIM did not say */
	unsigned kind_request, count_request;
	long long retry_at, ready_until;
	int lock_state;                /* Settings: 1 on, 0 off, -1 not known */
	unsigned lock_request;
	struct flow guard, settings;
} sim = {.state = -1, .pin_left = -1, .puk_left = -1, .lock_state = -1};

/* The phone lock: the keyguard's second reason, after the SIM (stock shows the SIM's view first). Fail closed: a
 * credential on disk locks the phone at start before anything is asked; flip-lock status then says which kind. */
static struct {
	int kind;                      /* -1 not known yet, 0 none, 1 PIN, 2 password */
	bool locked, started;
	unsigned offs;                 /* plat_screen_offs() when last looked at */
	long long ask_at;              /* the kind not known (flip-lock failed): asked again from then, every 5 s */
	void (*after)(bool);           /* a notice chosen while locked: opened once unlocked, forgotten when it goes dark */
	unsigned request;              /* the status question in flight */
	long long wait_until;          /* wrong tries: no entry before this (flip-lock "wait N") */
	int shown_wait;                /* seconds the countdown last said */
	struct flow settings;          /* Settings > Security > Screen lock: set, change or remove */
} screen = {.kind = -1};
static bool screen_purpose(int purpose) { return purpose >= SCREEN_UNLOCK; }
static bool screen_setting(int purpose) { return purpose > SCREEN_UNLOCK; }
/* locked, or about to be: a dark spell the tick has not seen yet counts already (the outer display draws at the lid
 * close, before the next tick) */
static bool phone_locked(void)
{
	return screen.kind != 0 && (screen.locked || (plat_screen_offs() != screen.offs && !apps_call_in_progress()));
}

static unsigned serial_next = 1;
static void *token(unsigned serial, int job) { return (void *)(uintptr_t)(serial * JOB_KINDS + (unsigned)job); }
static unsigned token_serial(void *user, int job)
{
	uintptr_t value = (uintptr_t)user;
	return value % JOB_KINDS == (uintptr_t)job ? (unsigned)(value / JOB_KINDS) : 0;
}

static const char *line_with(const char *output, const char *prefix)
{
	size_t length = strlen(prefix);
	for (const char *at = output; at && *at; at = strchr(at, '\n') ? strchr(at, '\n') + 1 : NULL)
		if (!strncmp(at, prefix, length)) return at + length;
	return NULL;
}

static void wipe(char *buffer, size_t size) { volatile char *p = buffer; while (size--) *p++ = 0; }
/* The field's own copy of what was typed (in password mode the text area keeps it apart from the dots). */
static void field_wipe(lv_obj_t *field)
{
	if (!field) return;
	char *typed = (char *)lv_textarea_get_text(field);
	if (typed) wipe(typed, strlen(typed));
	lv_textarea_set_text(field, "");
}
static void flow_forget(struct flow *f)
{
	wipe(f->code, sizeof f->code); wipe(f->fresh, sizeof f->fresh);
	field_wipe(f->field);
}

/* ---------------------------------------------------------------- what the SIM asks for */
static bool ready_pending(void) { return sim.ready_until && plat_now_ms() < sim.ready_until; }
static bool sim_asks(void)
{
	/* Stock dismisses the SIM keyguard while airplane mode is on (KeyguardUpdateMonitor PinPukMeDismissFlag). */
	return sim.state == 2 && settings_read_int("flight_mode", 0) != 1 &&
	       (sim.kind == KIND_PIN || (sim.kind == KIND_PUK && sim.puk_left != 0));
}
static bool screen_asks(void) { return screen.locked && screen.kind != 0; }
/* The keyguard is up (the SIM's PIN or PUK, or the phone lock): emergency calls only, no other app. */
bool sim_lock_restricted(void) { return sim_asks() || screen_asks(); }
bool sim_lock_unusable(void) { return sim.state == 2 && sim.kind == KIND_PUK && sim.puk_left == 0; }
/* No PUK attempts left: stock removes the SIM screen; the status bar says "Unusable SIM". */
static bool guard_wanted(void) { return sim_lock_restricted(); }
static int guard_purpose(void) { return sim_asks() ? (sim.kind == KIND_PUK ? UNLOCK_PUK : UNLOCK_PIN) : SCREEN_UNLOCK; }

static void flow_show(struct flow *f);
static void guard_update(void);
static void counts_query(void);
/* One read-only question to the SIM, at most one of each kind in flight; its serial names the answer. */
static void sim_ask(const char *query, unsigned *request, job_cb done, int job)
{
	if (*request) return;
	*request = serial_next++;
	job_run_argv_input(modem_client, query, strlen(query), done, token(*request, job), true);
}
static void kind_done(int status, const char *output, void *user);
static void kind_query(void) { sim_ask("AT+CPIN?\n", &sim.kind_request, kind_done, JOB_KIND); }

static void kind_done(int status, const char *output, void *user)
{
	if (!sim.kind_request || token_serial(user, JOB_KIND) != sim.kind_request) return;
	sim.kind_request = 0;
	const char *state = output ? line_with(output, "+CPIN: ") : NULL;
	if (status || !state) { sim.retry_at = plat_now_ms() + RETRY_MS; return; }     /* radio unavailable: ask again */
	size_t length = strcspn(state, "\r\n");
	int kind = length == 7 && !strncmp(state, "SIM PIN", 7) ? KIND_PIN : length == 7 && !strncmp(state, "SIM PUK", 7) ? KIND_PUK :
		   length == 5 && !strncmp(state, "READY", 5) ? KIND_NONE : KIND_OTHER;
	sim.kind = kind;
	if (kind == KIND_PIN || kind == KIND_PUK) counts_query();
	else guard_update();
}

static void counts_done(int status, const char *output, void *user)
{
	if (!sim.count_request || token_serial(user, JOB_COUNT) != sim.count_request) return;
	sim.count_request = 0;
	const char *values = output && !status ? line_with(output, "+EPINC:") : NULL;
	int pin1, pin2, puk1, puk2;
	if (values && sscanf(values, "%d , %d , %d , %d", &pin1, &pin2, &puk1, &puk2) == 4 && pin1 >= 0 && pin1 <= 99 &&
	    puk1 >= 0 && puk1 <= 99) {
		sim.pin_left = pin1; sim.puk_left = puk1;
	} else sim.pin_left = sim.puk_left = -1;                    /* the SIM did not say: no number is shown */
	guard_update();
	flow_show(&sim.settings);
}
static void counts_query(void) { sim_ask("AT+EPINC\n", &sim.count_request, counts_done, JOB_COUNT); }

/* ---------------------------------------------------------------- one code page (unlock screen or Settings) */
static bool is_guard(const struct flow *f) { return f == &sim.guard; }
static int flow_left(const struct flow *f)
{
	if (f->stage != STAGE_CODE || screen_purpose(f->purpose)) return -1;
	return f->purpose == UNLOCK_PUK ? sim.puk_left : sim.pin_left;
}
static bool flow_valid(const struct flow *f)
{
	if (!f->field) return false;
	size_t n = strlen(lv_textarea_get_text(f->field));
	if (screen_purpose(f->purpose)) return n >= 4 && n <= CODE_MAX;     /* a password's letter: checked on OK */
	if (f->purpose == UNLOCK_PUK && f->stage == STAGE_CODE) return n == PUK_LENGTH;
	return n >= PIN_MIN && n <= PIN_MAX;
}
static const char *flow_title(const struct flow *f)
{
	if (screen_setting(f->purpose)) {
		bool pw = f->purpose == SCREEN_SET_PASSWORD;
		if (f->stage == STAGE_CODE) return screen.kind == 2 ? T_LOCK_OLD_PW : T_LOCK_OLD_PIN;
		if (f->stage == STAGE_NEW) return pw ? T_LOCK_NEW_PW : T_NEW;
		return pw ? T_LOCK_REPEAT_PW : T_REPEAT;
	}
	if (f->stage == STAGE_NEW) return T_NEW;
	if (f->stage == STAGE_REPEAT) return T_REPEAT;
	if (f->purpose == SCREEN_UNLOCK) return T_LOCK;
	return f->purpose == UNLOCK_PUK ? T_PUK : f->purpose == CHANGE ? T_OLD : T_PIN;
}
static void flow_show(struct flow *f)
{
	page_t *p = f->page;
	if (!p || f->closing) return;
	/* the phone lock: no entry while its kind is unknown or while wrong tries make it wait */
	int wait = f->purpose == SCREEN_UNLOCK && screen.wait_until > plat_now_ms() ?
		(int)((screen.wait_until - plat_now_ms() + 999) / 1000) : 0;
	bool entry = !f->sending && !wait && (f->purpose != SCREEN_UNLOCK || screen.kind > 0);
	snprintf(p->title, sizeof p->title, "%s", flow_title(f));
	/* the entry follows the purpose and the phone lock's kind: a password takes letters (T9) and up to 16 */
	int mode = !screen_purpose(f->purpose) ? 1 :
		   f->stage == STAGE_CODE ? (screen.kind == 2 ? 3 : 2) : f->purpose == SCREEN_SET_PASSWORD ? 3 : 2;
	if (mode != f->mode) { field_wipe(f->field); page_code_input_mode(f->field, mode == 1 ? PIN_MAX : CODE_MAX, mode != 3, mode == 3); f->mode = mode; }
	if (entry) lv_obj_remove_flag(f->field, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(f->field, LV_OBJ_FLAG_HIDDEN);
	page_loading_active(f->loading, f->sending && page_top() == p);
	/* As stock: the count once a try was wrong ("2 / 3 tries left"); the last one in the alert colour. */
	int left = entry ? flow_left(f) : -1, most = f->purpose == UNLOCK_PUK && f->stage == STAGE_CODE ? PUK_TRIES : PIN_TRIES;
	char note[40] = "";
	if (left >= 0 && left < most) snprintf(note, sizeof note, S_TRIES, left, most);
	if (wait) snprintf(note, sizeof note, wait == 1 ? S_LOCK_WAIT1 : S_LOCK_WAIT, wait);
	screen.shown_wait = wait;
	lv_label_set_text(f->note, note);
	page_text_role(f->note, left == 1 ? PAGE_TEXT_ALERT : PAGE_TEXT_ACCENT);
	if (entry) lv_group_focus_obj(f->field);
	const char *left_key = is_guard(f) ? S_EMERGENCY : "";
	if (f->sending || !entry) page_set_softkeys(p, left_key, "", "");
	else page_set_softkeys(p, left_key, flow_valid(f) ? "OK" : "", is_guard(f) && f->stage == STAGE_CODE ? "" : "Back");
	if (p == page_top()) page_refresh_softkeys();
}
static void flow_restart(struct flow *f)
{
	flow_forget(f);
	f->stage = STAGE_CODE;
	if (f->confirm && f->confirm == page_top()) page_pop();     /* its cancel lands here again: harmless */
	f->confirm = NULL;
	flow_show(f);
}
/* Leaves the stack only when on top; under the emergency dialer or a call it waits for its turn. */
static void flow_close(struct flow *f, const char *toast)
{
	flow_forget(f);
	if (f->page) {
		if (f->confirm && f->confirm == page_top()) page_pop();
		f->confirm = NULL;
		if (page_top() != f->page) f->closing = true;
		else page_pop();
	}
	if (toast) shell_toast_outcome(toast);
}

static void submitted(int status, const char *output, void *user);
static void flow_submit(struct flow *f)
{
	char payload[48];
	int n;
	if (screen_purpose(f->purpose)) {               /* the secrets on flip-lock's standard input, nowhere else */
		static const char *const set_pin[] = {"flip-lock", "set", "pin", NULL};
		static const char *const set_password[] = {"flip-lock", "set", "password", NULL};
		static const char *const clear[] = {"flip-lock", "clear", NULL};
		const char *const *argv = f->purpose == SCREEN_UNLOCK ? lock_check : f->purpose == SCREEN_CLEAR ? clear :
					  f->purpose == SCREEN_SET_PIN ? set_pin : set_password;
		n = screen_setting(f->purpose) && f->purpose != SCREEN_CLEAR ?
			snprintf(payload, sizeof payload, "%s\n%s\n", f->code, f->fresh) : snprintf(payload, sizeof payload, "%s\n", f->code);
		flow_forget(f);
		f->stage = STAGE_CODE; f->sending = true; f->request = serial_next++;
		if (n > 0 && (size_t)n < sizeof payload)
			job_run_argv_input(argv, payload, (size_t)n, submitted, token(f->request, JOB_SUBMIT), true);
		wipe(payload, sizeof payload);
		if (n <= 0 || (size_t)n >= sizeof payload) submitted(70, "", token(f->request, JOB_SUBMIT));
		else flow_show(f);
		return;
	}
	switch (f->purpose) {
	case UNLOCK_PIN: n = snprintf(payload, sizeof payload, "AT+FLIPPIN=%s\n", f->code); break;
	case UNLOCK_PUK: n = snprintf(payload, sizeof payload, "AT+FLIPPUK=%s,%s\n", f->code, f->fresh); break;
	case CHANGE: n = snprintf(payload, sizeof payload, "AT+FLIPPINCHANGE=%s,%s\n", f->code, f->fresh); break;
	default: n = snprintf(payload, sizeof payload, "AT+FLIPPINLOCK=%d,%s\n", f->purpose == LOCK_ON, f->code); break;
	}
	flow_forget(f);
	f->stage = STAGE_CODE; f->sending = true; f->request = serial_next++;
	if (n > 0 && (size_t)n < sizeof payload)
		job_run_argv_input(modem_client, payload, (size_t)n, submitted, token(f->request, JOB_SUBMIT), true);
	wipe(payload, sizeof payload);                                        /* the job keeps its own copy */
	if (n <= 0 || (size_t)n >= sizeof payload) submitted(1, "", token(f->request, JOB_SUBMIT));
	else flow_show(f);
}

static void puk_confirmed(void *user)
{
	struct flow *f = user;
	f->confirm = NULL;
	if (f->page && f->stage == STAGE_REPEAT && f->purpose == UNLOCK_PUK && f->code[0] && f->fresh[0] && sim_asks())
		flow_submit(f);
}
static void puk_cancelled(void *user)
{
	struct flow *f = user;
	f->confirm = NULL;
	flow_forget(f);
	f->stage = STAGE_CODE;
	flow_show(f);
}

/* OK on a code page: the next stage, or the request. */
static void flow_next(struct flow *f)
{
	if (f->sending || !flow_valid(f)) return;
	const char *typed = lv_textarea_get_text(f->field);
	/* a password needs a letter (stock LockPatternUtils, as flip-lock) */
	if (f->purpose == SCREEN_SET_PASSWORD && f->stage == STAGE_NEW) {
		bool letter = false;
		for (const char *c = typed; *c; c++) letter = letter || (*c >= 'a' && *c <= 'z') || (*c >= 'A' && *c <= 'Z');
		if (!letter) { field_wipe(f->field); shell_toast(S_LOCK_SHORT_PW); flow_show(f); return; }
	}
	bool two_codes = f->purpose == UNLOCK_PUK || f->purpose == CHANGE || f->purpose == SCREEN_SET_PIN ||
			 f->purpose == SCREEN_SET_PASSWORD;                       /* the phone lock's unlock and removal: one */
	if (f->stage == STAGE_CODE) {
		snprintf(f->code, sizeof f->code, "%s", typed);
		field_wipe(f->field);
		if (!two_codes) { flow_submit(f); return; }
		f->stage = STAGE_NEW; flow_show(f); return;
	}
	if (f->stage == STAGE_NEW) {
		snprintf(f->fresh, sizeof f->fresh, "%s", typed);
		field_wipe(f->field);
		f->stage = STAGE_REPEAT; flow_show(f); return;
	}
	bool same = !strcmp(typed, f->fresh);
	field_wipe(f->field);
	if (!same) {
		/* Stock: back to the new PIN; what was typed for the old PIN or the PUK stays. */
		wipe(f->fresh, sizeof f->fresh);
		f->stage = STAGE_NEW; flow_show(f); shell_toast(f->purpose == SCREEN_SET_PASSWORD ? S_MISMATCH_PW : S_MISMATCH); return;
	}
	if (f->purpose == CHANGE || screen_setting(f->purpose)) { flow_submit(f); return; }
	/* A wrong PUK costs one of the SIM's last attempts: never one key press away. */
	char left[32] = "";
	if (sim.puk_left >= 0) snprintf(left, sizeof left, S_TRIES, sim.puk_left, PUK_TRIES);
	page_confirm_choice("Unlock SIM?", left, "Unlock", puk_confirmed, puk_cancelled, f, true);
	if (page_top() != f->page) f->confirm = page_top();
}

static void flow_back(page_t *p)
{
	struct flow *f = p->ctx;
	if (f->sending) return;
	if (f->stage == STAGE_CODE || (screen_setting(f->purpose) && f->stage == STAGE_NEW && screen.kind == 0)) {
		if (!is_guard(f)) flow_close(f, NULL);       /* the unlock screen cannot be left */
		return;
	}
	field_wipe(f->field);
	if (f->stage == STAGE_REPEAT) wipe(f->fresh, sizeof f->fresh);
	else wipe(f->code, sizeof f->code);
	f->stage--;
	flow_show(f);
}
static void emergency(page_t *p) { (void)p; apps_open_dialer(-1); }

static bool flow_key(page_t *p, int code)
{
	struct flow *f = p->ctx;
	bool guard = is_guard(f);
	if (guard && (code == K_CALL || code == K_SOFT_LEFT)) { emergency(p); return true; }
	if (code == K_MESSAGES || code == K_CONTACTS || code == K_CAMERA) return guard;
	if (f->sending) return true;
	/* the phone lock while wrong tries make it wait (or before its kind is known): nothing is typed or tried */
	if (f->purpose == SCREEN_UNLOCK && (screen.wait_until > plat_now_ms() || screen.kind <= 0)) return true;
	if (code == K_OK) { flow_next(f); return true; }
	if (code == K_BACK) { flow_back(p); return true; }
	if (code == K_UP || code == K_DOWN) return true;
	/* a password field takes # (letters/digits), * (symbols) and the cursor keys; a PIN field none of them */
	if (code == K_LEFT || code == K_RIGHT || code == K_STAR || code == K_POUND) return f->mode != 3;
	return false;                                    /* digits and Erase: the shared field */
}
static void flow_changed(lv_event_t *e)
{
	struct flow *f = lv_event_get_user_data(e);
	if (f->page) { page_set_softkeys(f->page, f->page->sk_left, flow_valid(f) ? "OK" : "", f->page->sk_right); }
}
static void flow_shown(page_t *p)
{
	struct flow *f = p->ctx;
	if (f->closing) { f->closing = false; page_pop(); return; }
	flow_show(f);
}
static void flow_hidden(page_t *p) { struct flow *f = p->ctx; page_loading_active(f->loading, false); }
static void flow_destroyed(page_t *p)
{
	struct flow *f = p->ctx;
	flow_forget(f);
	f->page = f->confirm = NULL; f->field = f->note = f->loading = NULL;
	f->stage = STAGE_CODE; f->closing = false;
}

static bool flow_open(struct flow *f, int purpose)
{
	page_t *p = page_push(purpose == SCREEN_UNLOCK ? T_LOCK : T_PIN);
	if (!p) return false;
	f->page = p; f->purpose = purpose; f->stage = STAGE_CODE; f->confirm = NULL; f->closing = false;
	p->ctx = f; p->on_key = flow_key; p->on_right = flow_back; p->on_show = flow_shown; p->on_hide = flow_hidden;
	p->on_destroy = flow_destroyed;
	if (is_guard(f)) p->on_left = emergency;
	f->field = page_code_input(p, "", PIN_MAX, true, flow_changed, NULL, f);
	f->mode = 0;                                         /* flow_show sets it for the purpose */
	f->note = page_field_note(p->root);
	f->loading = page_loading(p->root);
	lv_obj_add_flag(f->loading, LV_OBJ_FLAG_IGNORE_LAYOUT);
	lv_obj_center(f->loading);
	flow_show(f);
	return true;
}

/* ---------------------------------------------------------------- the adapter's answer */
/* flip-lock check: 0 right, 1 wrong ("wait N" when that started a wait), 2 waiting ("wait N"), 3 no lock set; any
 * other answer (the tool missing or failing) keeps the phone locked: fail closed. */
static void screen_answer(struct flow *f, int status, const char *output)
{
	const char *wait = line_with(output, "wait ");
	if (wait && atoi(wait) > 0) screen.wait_until = plat_now_ms() + (long long)atoi(wait) * 1000;
	if (status == 0 || status == 3) {
		screen.locked = false; screen.wait_until = 0;
		if (status == 3) screen.kind = 0;
		guard_update();                              /* closes the floor and opens a notice chosen while locked */
		outer_draw();
		return;
	}
	flow_restart(f);
	shell_toast(status == 1 ? (screen.kind == 2 ? S_WRONG_LOCK_PW : S_WRONG_LOCK_PIN) : status == 2 ? "" : S_LOCK_FAILED);
}
/* flip-lock set / clear: 0 done, 1 the current code wrong ("wait N" when that started a wait), 2 waiting, 65 the new
 * code refused; any other answer: nothing changed that we know of, said so. */
static void screen_setting_answer(struct flow *f, int status, const char *output)
{
	const char *wait = line_with(output, "wait ");
	if (wait && atoi(wait) > 0) screen.wait_until = plat_now_ms() + (long long)atoi(wait) * 1000;
	if (status == 0) {
		screen.kind = f->purpose == SCREEN_CLEAR ? 0 : f->purpose == SCREEN_SET_PASSWORD ? 2 : 1;
		screen.locked = false; screen.wait_until = 0;
		flow_close(f, NULL);
		settings_tick();                             /* the Screen lock row says the new choice */
		return;
	}
	if (status == 1 || status == 2) {
		int left = screen.wait_until > plat_now_ms() ? (int)((screen.wait_until - plat_now_ms() + 999) / 1000) : 0;
		char text[48];
		if (left) {                                  /* wrong tries make it wait: nothing can be tried now */
			snprintf(text, sizeof text, left == 1 ? S_LOCK_WAIT1 : S_LOCK_WAIT, left);
			flow_close(f, text);
			return;
		}
		/* stock ConfirmLockPassword: a wrong current code is said and the page stays for another try */
		flow_restart(f); shell_toast(screen.kind == 2 ? S_WRONG_LOCK_PW : S_WRONG_LOCK_PIN);
		return;
	}
	flow_close(f, S_LOCK_FAILED);
}
static void submitted(int status, const char *output, void *user)
{
	unsigned serial = token_serial(user, JOB_SUBMIT);
	struct flow *f = serial == sim.guard.request ? &sim.guard : serial == sim.settings.request ? &sim.settings :
			 serial == screen.settings.request ? &screen.settings : NULL;
	if (!f || !f->request) return;
	f->request = 0; f->sending = false;
	if (!output) output = "";
	if (f->purpose == SCREEN_UNLOCK) { screen_answer(f, status, output); return; }
	if (screen_setting(f->purpose)) { screen_setting_answer(f, status, output); return; }
	(void)status;
	bool ok = job_output_line(output, "OK"), wrong = job_output_line(output, "ERROR sim code 3");
	const char *count = line_with(output, "+FLIPPIN: ");
	int left = count ? atoi(count) : -1;
	bool puk = f->purpose == UNLOCK_PUK;
	if (wrong && left >= 0) { if (puk) sim.puk_left = left; else sim.pin_left = left; }
	if (ok) {
		if (puk || f->purpose == UNLOCK_PIN) {
			/* The SIM is initialising: no unlock screen again until the published state catches up, and no
			 * answer asked before this one (it would still say PIN or PUK) is taken. */
			sim.kind = KIND_NONE; sim.pin_left = sim.puk_left = -1;
			sim.kind_request = sim.count_request = 0; sim.retry_at = 0;
			sim.ready_until = plat_now_ms() + READY_WAIT_MS;
			flow_close(f, puk ? S_UNBLOCKED : S_ACCEPTED);
			return;
		}
		if (f->purpose == CHANGE) { flow_close(f, S_CHANGED); counts_query(); return; }
		flow_close(f, f->purpose == LOCK_ON ? S_LOCKED : S_UNLOCKED);
		sim_lock_settings_query();                      /* the switch shows what the SIM says now */
		return;
	}
	if (wrong) {
		const char *toast = puk ? (left == 0 ? S_DEAD : S_WRONG_PUK) : S_WRONG_PIN;
		if (puk && left == 0) { sim.kind = KIND_PUK; guard_update(); kind_query(); shell_toast_outcome(toast); return; }
		if (is_guard(f)) {
			/* At no attempts left the SIM changes what it asks for; that, not this answer, moves the screen. */
			if (left == 0 || left < 0) kind_query();
			if (left < 0) counts_query();
			flow_restart(f); shell_toast(toast);
		} else if (left == 0) {
			flow_close(f, toast);                         /* the SIM now asks for its PUK: the unlock screen follows */
		} else {
			if (left < 0) counts_query();
			flow_restart(f); shell_toast(toast);
		}
		return;
	}
	/* Refused by the radio, the adapter or the transport: the attempts may have changed, ask the SIM again. */
	const char *toast = puk ? S_PUK_FAILED : f->purpose == LOCK_ON ? S_LOCK_FAIL : f->purpose == LOCK_OFF ? S_UNLOCK_FAIL : S_FAILED;
	counts_query();
	if (is_guard(f)) { kind_query(); flow_restart(f); shell_toast(toast); }
	else { flow_close(f, toast); sim_lock_settings_query(); }
}

/* A submission belongs to the backend it was sent to. One that restarted never answers it: it ends as a lost
 * transport does (stock: the phone process dying under the request is "SIM PIN operation failed"), the new backend
 * is asked for the SIM's state and tries, and the late answer matches no serial. */
static void flow_lost(struct flow *f) { if (f->request) submitted(1, "", token(f->request, JOB_SUBMIT)); }

/* ---------------------------------------------------------------- the unlock screen follows the state */
static void guard_update(void)
{
	struct flow *f = &sim.guard;
	if (!guard_wanted()) {
		if (f->page) flow_close(f, NULL);
		void (*after)(bool) = screen.after;
		screen.after = NULL;
		if (after) after(true);
		return;
	}
	int purpose = guard_purpose();
	if (f->page && f->closing) { f->closing = false; }
	if (!f->page) { if (!flow_open(f, purpose)) return; }
	else if (f->purpose != purpose) { f->purpose = purpose; flow_restart(f); return; }
	flow_show(f);
}

/* ---------------------------------------------------------------- the phone lock follows the screen */
static void screen_status_done(int status, const char *output, void *user)
{
	if (!screen.request || token_serial(user, JOB_SCREEN) != screen.request) return;
	screen.request = 0;
	int kind = status || !output ? -1 : !strncmp(output, "password", 8) ? 2 : !strncmp(output, "pin", 3) ? 1 :
		   !strncmp(output, "none", 4) ? 0 : -1;
	if (kind < 0) { screen.ask_at = plat_now_ms() + 5000; return; }   /* not known: still locked, asked again */
	screen.kind = kind;
	if (!kind) screen.locked = false;
	const char *wait = line_with(output, "wait ");
	if (wait && atoi(wait) > 0) screen.wait_until = plat_now_ms() + (long long)atoi(wait) * 1000;
	guard_update();
}
static void screen_status_query(void)
{
	if (screen.request) return;
	screen.request = serial_next++;
	job_run_argv(lock_status, screen_status_done, token(screen.request, JOB_SCREEN), false);
}
static bool credential_exists(void)
{
	const char *dir = getenv("FLIP_LOCK_DIR");
	char path[512];
	snprintf(path, sizeof path, "%s/credential", dir ? dir : "/var/lib/flip/lock");
	return access(path, F_OK) == 0;
}
static void screen_tick(void)
{
	if (!screen.started) {                       /* at start: locked when a credential exists, before anything is asked */
		screen.started = true;
		if (credential_exists()) { screen.locked = true; screen_status_query(); }
		else screen.kind = 0;
	}
	/* The main display went dark (lid, timeout, power key) outside a call: locked when it comes back (stock keyguard
	 * on screen off). Counted by the platform, so a dark spell with no tick in it is never missed. */
	if (screen.kind < 0 && screen.ask_at && plat_now_ms() >= screen.ask_at) { screen.ask_at = 0; screen_status_query(); }
	unsigned offs = plat_screen_offs();
	if (offs != screen.offs) screen.after = NULL;           /* the chosen notice is not opened after a dark spell */
	bool was = phone_locked();
	if (offs != screen.offs && screen.kind != 0 && !apps_call_in_progress()) screen.locked = true;
	screen.offs = offs;
	if (phone_locked() != was) outer_draw();       /* its notifications follow the lock-screen settings */
	if (sim.guard.page && sim.guard.purpose == SCREEN_UNLOCK) {   /* the countdown, once a second */
		int wait = screen.wait_until > plat_now_ms() ? (int)((screen.wait_until - plat_now_ms() + 999) / 1000) : 0;
		if (wait != screen.shown_wait) flow_show(&sim.guard);
	}
}

void sim_lock_tick(void)
{
	screen_tick();
	struct plat_modem now;
	plat_modem_status(&now);
	/* No live backend (sim -1, a restart) changes nothing: the last state stands until one is published. */
	if (now.sim >= 0 && (now.sim != sim.state || now.pid != sim.pid)) {
		bool same = now.sim == sim.state, restarted = sim.pid && now.pid != sim.pid;
		sim.state = now.sim; sim.pid = now.pid;
		sim.kind_request = sim.count_request = sim.lock_request = 0;   /* owed to the state or backend before */
		sim.retry_at = 0;
		if (restarted) sim.ready_until = 0;          /* the wait trusted the old backend: the new one is asked */
		/* A new backend is a new authority: what the old one said is unknown until it is asked again, except the
		 * PIN or PUK the unlock screen stands on (fail closed; stock keeps its last SIM state until a new one). */
		if (!same || restarted) {
			if (!same || (sim.kind != KIND_PIN && sim.kind != KIND_PUK)) sim.kind = now.sim == 1 ? KIND_NONE : KIND_UNKNOWN;
			sim.pin_left = sim.puk_left = sim.lock_state = -1;
		}
		if (now.sim != 2) {
			sim.ready_until = 0;
			sim.guard.request = 0; sim.guard.sending = false;
		}
		if (now.sim != 1 && sim.settings.page) flow_close(&sim.settings, now.sim == 0 ? S_NO_SIM : NULL);
		if (now.sim != 1) { sim.settings.request = 0; sim.settings.sending = false; }
		if (restarted) { flow_lost(&sim.guard); flow_lost(&sim.settings); }
		if (now.sim == 2 && !ready_pending()) kind_query();
		if (now.sim == 1) sim_lock_settings_query();
		guard_update();
		settings_tick();
	}
	if (sim.ready_until && !ready_pending()) {
		sim.ready_until = 0;                         /* the SIM never became ready: ask what it wants now */
		if (sim.state == 2) kind_query();
	}
	if (sim.state == 2 && sim.retry_at && plat_now_ms() >= sim.retry_at) {       /* any kind: PIN or PUK may move */
		sim.retry_at = 0; kind_query();
	}
	/* Stock resets the keyguard's entry when the screen goes off. */
	if ((!plat_screen_on() || plat_lid_closed()) && sim.guard.page && !sim.guard.sending &&
	    (sim.guard.stage != STAGE_CODE || sim.guard.code[0] || lv_textarea_get_text(sim.guard.field)[0]))
		flow_restart(&sim.guard);
	/* Wanted and shown agree (airplane mode, a failed push, the wait after a correct code). */
	if (guard_wanted() != (sim.guard.page && !sim.guard.closing)) guard_update();
}

void sim_lock_after_unlock(void (*open)(bool open)) { screen.after = open; }
/* Settings > Notifications, stock "Notifications on lock screen" and "Sensitive notifications" (both on by default):
 * what notices, the outer display and the counters show while the phone lock is engaged (lid closed included). */
bool lock_hides_notifications(void) { return phone_locked() && !settings_read_int("lock_notifications", 1); }
bool lock_hides_content(void) { return phone_locked() && !settings_read_int("lock_sensitive", 1); }
void sim_lock_home(void) { if (guard_wanted() && !sim.guard.page) guard_update(); }

/* ---------------------------------------------------------------- Settings > Security > SIM card lock */
static void lock_done(int status, const char *output, void *user)
{
	if (!sim.lock_request || token_serial(user, JOB_LOCK) != sim.lock_request) return;
	sim.lock_request = 0;
	const char *value = output && !status && job_output_line(output, "OK") ? line_with(output, "+FLIPPINLOCK: ") : NULL;
	sim.lock_state = value && (value[0] == '0' || value[0] == '1') && (!value[1] || value[1] == '\n' || value[1] == '\r') ? value[0] - '0' : -1;
	settings_tick();
}
void sim_lock_settings_query(void)
{
	if (sim.lock_request || sim.state != 1) { settings_tick(); return; }
	sim_ask("AT+FLIPPINLOCK?\n", &sim.lock_request, lock_done, JOB_LOCK);
	if (sim.pin_left < 0) counts_query();
	settings_tick();
}
int sim_lock_settings_state(void) { return sim.state == 1 ? sim.lock_state : -1; }
bool sim_lock_settings_busy(void) { return sim.lock_request || sim.settings.sending; }
static void settings_flow(int purpose)
{
	if (sim.state != 1 || sim.settings.page) return;
	if (sim_lock_settings_busy()) { shell_toast("Updating"); return; }
	if (sim.pin_left < 0) counts_query();
	flow_open(&sim.settings, purpose);
}
void sim_lock_settings_toggle(void)
{
	if (sim_lock_settings_state() < 0) return;
	settings_flow(sim.lock_state ? LOCK_OFF : LOCK_ON);
}
void sim_lock_settings_change(void)
{
	if (sim_lock_settings_state() == 1) settings_flow(CHANGE);
}

/* ---------------------------------------------------------------- Settings > Security > Screen lock */
int screen_lock_kind(void) { return screen.kind; }
static void screen_setting_open(void *purpose_value)
{
	int purpose = (int)(intptr_t)purpose_value;
	struct flow *f = &screen.settings;
	if (f->page || !flow_open(f, purpose)) return;
	if (purpose != SCREEN_CLEAR && screen.kind == 0) { f->stage = STAGE_NEW; flow_show(f); }   /* no current code */
}
static bool screen_lock_chosen(unsigned index, void *user)
{
	(void)user;
	if (screen.kind < 0) { shell_toast(S_LOCK_FAILED); return true; }
	if (index == 0 && screen.kind == 0) return true;                   /* None while none: nothing to do */
	int purpose = index == 0 ? SCREEN_CLEAR : index == 1 ? SCREEN_SET_PIN : SCREEN_SET_PASSWORD;
	lv_async_call(screen_setting_open, (void *)(intptr_t)purpose);   /* after the list has closed */
	return true;
}
/* stock "Choose screen lock": None, PIN, Password (no Swipe or Pattern: docs/ui/screen-lock.md) */
void screen_lock_settings_open(void)
{
	if (screen.kind < 0) { shell_toast(S_LOCK_FAILED); return; }
	static const struct page_sound choices[] = {{"None", NULL}, {"PIN", NULL}, {"Password", NULL}};
	page_sound_picker("Screen lock", choices, 3, (unsigned)screen.kind, screen_lock_chosen, NULL);
}

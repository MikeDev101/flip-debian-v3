/* Call settings (stock TctSettings tct_call_settings.xml and TeleService's call options, built from the
 * shared rows). Settings > Call settings holds, in stock's order, what applies here:
 *   Answer options      Flip open, Any key (both on), Auto with handsfree (off): switches the call screen reads
 *   Speed dial          the existing page
 *   Blocked calls       call_filter.c
 *   Call forwarding     (carrier call_forwarding_visibility_bool) Always forward, When busy, When unanswered,
 *                       When unreachable: each read from the network on opening ("Reading settings..."), then
 *                       "Off" or "Forwarding to <number>"; Change opens the number with Turn on / Update and
 *                       Turn off ("Updating settings...")
 *   Additional settings (carrier additional_settings_call_waiting_visibility_bool) Call waiting, a switch read
 *                       from and written to the network
 * Everything goes through the radio adapter's AT+FLIPSS (build/tools/rild-ss.h), which uses stock's requests. A
 * network that refuses shows stock's "Network or SIM card error" in place of the rows (stock: a dialog, then the
 * screen closes). Not here yet: Caller ID (stock applies it on every dial, which our dial path
 * must carry first), Call barring (needs its password screen), Call duration, Auto redial. */
#include "flipui.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { FORWARD_REASONS = 4 };
struct forward_edit;
static const char *const forward_titles[FORWARD_REASONS] = {"Always forward", "When busy", "When unanswered", "When unreachable"};

struct call_settings {
	page_t *page;
	lv_obj_t *summary[FORWARD_REASONS], *toggle, *list, *refused;
	int state[FORWARD_REASONS];                /* -1 reading, -2 failed, 0 off, 1 on */
	char number[FORWARD_REASONS][41];
	int asking;                                /* the reason being read, or -1 */
	bool waiting;                              /* the Additional settings page (call waiting), not forwarding */
	struct forward_edit *editing;              /* the number page open over it, if any */
	int changing;                              /* the reason a change was sent for, or -1 */
	unsigned refs;
};
static struct call_settings *shown;            /* the page answers may still reach; cleared when it closes */

/* The SIM carrier's stock CarrierConfig boolean (flip-carrier resolves it into /run/flip/carrier-config.json, readable
  * by this interface; were it unreadable, every key would read as absent and every row would show);
 * stock's default, true, when the file or the key is absent. */
bool carrier_config_bool(const char *key)
{
	const char *path = getenv("FLIP_CARRIER_CONFIG");
	FILE *f = fopen(path ? path : "/run/flip/carrier-config.json", "re");
	if (!f) return true;
	char text[65536]; size_t n = fread(text, 1, sizeof text - 1, f); fclose(f); text[n] = 0;
	char quoted[96]; snprintf(quoted, sizeof quoted, "\"%s\"", key);
	const char *at = strstr(text, quoted);
	if (!at) return true;
	at += strlen(quoted); at += strspn(at, " \t\r\n:");
	return strncmp(at, "false", 5) != 0;
}

static void release(struct call_settings *c) { if (c && --c->refs == 0) free(c); }
static void ask(struct call_settings *c, const char *command, job_cb done)
{
	char line[96]; int n = snprintf(line, sizeof line, "AT+FLIPSS=%s\n", command);
	static const char *const client[] = {"flip-modemd", "-c-", NULL};
	c->refs++;
	job_run_argv_input(client, line, (size_t)n, done, c, false);
}

/* The network refused (or answered nothing readable): stock shows its error and closes the screen. Here the rows,
 * whose state is unknown, give way to the shared empty-state text with the whole error; no action is offered. */
static void refused_show(struct call_settings *c)
{
	if (c->refused) return;
	lv_obj_add_flag(c->list, LV_OBJ_FLAG_HIDDEN);
	c->refused = page_text_role(page_empty(c->page->root, "Network or SIM card error"), PAGE_TEXT_CENTRED);
	page_set_softkeys(c->page, "", "", "Back");
}
/* The centre key of a row says Change only when Change works: the setting has been read and nothing is in flight. */
static const char *forward_centre(void *user)
{
	int reason = (int)(uintptr_t)user;
	return shown && !shown->waiting && shown->state[reason] >= 0 && shown->changing < 0 && !shown->editing ? "Change" : "";
}
static const char *waiting_centre(void *user)
{
	(void)user;
	return shown && shown->waiting && shown->state[0] >= 0 && shown->asking < 0 ? "Change" : "";
}
static const struct page_row_keys forward_keys = {NULL, forward_centre}, waiting_keys = {NULL, waiting_centre};

/* ---- Call forwarding ---------------------------------------------------------------------------------------- */
static void forward_show(struct call_settings *c)
{
	for (int i = 0; i < FORWARD_REASONS; i++) if (c->state[i] == -2) { refused_show(c); return; }
	for (int i = 0; i < FORWARD_REASONS; i++) {
		char text[96];
		if (c->state[i] == -1) snprintf(text, sizeof text, "Reading settings...");
		else if (c->state[i] == 0) snprintf(text, sizeof text, "Off");
		else if (!c->number[i][0]) snprintf(text, sizeof text, "Number is unavailable");
		else snprintf(text, sizeof text, i ? "Forwarding to %s" : "Forwarding all calls to %s", c->number[i]);
		lv_label_set_text(c->summary[i], text);
	}
	lv_obj_t *focused = lv_group_get_focused(c->page->group);      /* rows above it may have grown */
	lv_obj_update_layout(c->list);
	if (focused) lv_obj_scroll_to_view(focused, LV_ANIM_OFF);
	page_refresh_softkeys();
}
static void forward_next(struct call_settings *c);
/* "+FLIPSS: cf,<reason>,<status>,<class>,<time>,<number>" lines; the voice one counts (class 1, or 0 = all). */
static void forward_read(int status, const char *output, void *user)
{
	struct call_settings *c = user;
	if (shown == c && c->asking >= 0) {
		int reason = c->asking, on = 0; char number[41] = ""; bool malformed = false;
		bool ok = status == 0 && output && strstr(output, "OK\n");
		for (const char *line = output; ok && line && (line = strstr(line, "+FLIPSS: cf,")); line++) {
			int r, s, k, t, used = 0;
			if (sscanf(line, "+FLIPSS: cf,%d,%d,%d,%d,%n", &r, &s, &k, &t, &used) != 4 || !used) { malformed = true; continue; }
			if (r != reason || !(k == 0 || (k & 1))) continue;
			if (s != 0 && s != 1) { malformed = true; continue; }
			on = s == 1;
			size_t length = strcspn(line + used, "\n");
			if (on && length < sizeof number) { memcpy(number, line + used, length); number[length] = 0; }
		}
		/* A successful answer with no entry for voice is Off (stock: no matching entry = disabled; RIL 33 may answer an
		 * empty list); a line that cannot be read is not. */
		c->state[reason] = ok && !malformed ? on : -2;
		snprintf(c->number[reason], sizeof c->number[reason], "%s", number);
		c->asking = -1;
		forward_show(c);
		if (ok) forward_next(c);
		else for (int i = 0; i < FORWARD_REASONS; i++) if (c->state[i] == -1) c->state[i] = -2;   /* stock stops at the first refusal */
		forward_show(c);
	}
	release(c);
}
static void forward_next(struct call_settings *c)
{
	for (int i = 0; i < FORWARD_REASONS; i++) if (c->state[i] == -1) {
		char command[16]; snprintf(command, sizeof command, "cf?%d", i);
		c->asking = i; ask(c, command, forward_read); return;
	}
}

/* The number page of one reason. Its answer finds it through the owner (editing), cleared when it closes. */
struct forward_edit { struct call_settings *owner; page_t *page; int reason; lv_obj_t *field; bool sending; };
static void forward_changed(int status, const char *output, void *user)
{
	struct call_settings *c = user;
	bool ok = status == 0 && output && strstr(output, "OK\n") && !strstr(output, "ERROR");
	if (shown == c && c->changing >= 0) {
		int reason = c->changing;
		struct forward_edit *e = c->editing;          /* the number page, unless it was closed meanwhile */
		c->changing = -1;
		if (e) { e->sending = false; page_busy(e->page, NULL, NULL); }
		if (!ok) shell_toast("Network or SIM card error");
		else {
			if (e && page_top() == e->page) page_pop();
			c->state[reason] = -1; forward_show(c);
			if (c->asking < 0) forward_next(c);            /* read back what the network now has */
		}
	}
	release(c);
}
static void forward_send(page_t *p, bool on)
{
	struct forward_edit *e = p->ctx;
	if (e->sending) return;
	const char *number = lv_textarea_get_text(e->field);
	size_t length = strlen(number);
	if (on && (!length || length > 40 || strspn(number, "+0123456789") != length || strchr(number + 1, '+'))) {
		shell_toast("Invalid number"); return;
	}
	char command[80];
	if (on) snprintf(command, sizeof command, e->reason == 2 ? "cf,3,%d,%s,20" : "cf,3,%d,%s", e->reason, number);
	else snprintf(command, sizeof command, "cf,0,%d", e->reason);
	e->sending = true; e->owner->changing = e->reason;
	page_busy(p, "Updating settings...", NULL);
	ask(e->owner, command, forward_changed);
}
static void forward_turn_on(page_t *p) { forward_send(p, true); }
static void forward_turn_off(page_t *p) { forward_send(p, false); }
static bool forward_key(page_t *p, int code)
{
	if (code != K_OK) return false;
	forward_turn_on(p); return true;
}
static void forward_edit_closed(page_t *p)
{
	struct forward_edit *e = p->ctx;
	if (e->owner->editing == e) e->owner->editing = NULL;
	release(e->owner); free(e);
}
static void forward_edit(struct call_settings *c, int reason)
{
	if (c->state[reason] < 0 || c->editing || c->changing >= 0) return;           /* still reading, or the network refused */
	struct forward_edit *e = calloc(1, sizeof *e); if (!e) return;
	page_t *p = page_push(forward_titles[reason]); if (!p) { free(e); return; }
	e->owner = c; e->page = p; e->reason = reason; c->refs++; c->editing = e;
	p->ctx = e; p->on_destroy = forward_edit_closed; p->on_key = forward_key;
	page_inset(p);
	e->field = page_field(p, "Number", true, 40, c->number[reason]);
	page_phone_input(e->field);
	bool on = c->state[reason] == 1;
	page_set_softkeys(p, on ? "Turn off" : "", on ? "Update" : "Turn on", "Back");
	p->on_left = on ? forward_turn_off : NULL;
}
static void forward_clicked(lv_event_t *event)
{
	if (shown) forward_edit(shown, (int)(uintptr_t)lv_event_get_user_data(event));
}

/* ---- Additional settings: call waiting ---------------------------------------------------------------------- */
static void waiting_show(struct call_settings *c)
{
	int s = c->state[0];
	if (s == -2) { refused_show(c); return; }
	lv_label_set_text(c->summary[0], s == -1 ? "Reading settings..." : "During a call, notify me of incoming calls");
	if (s < 0) lv_obj_add_flag(c->toggle, LV_OBJ_FLAG_HIDDEN);       /* unknown is not Off: no switch until it is read */
	else lv_obj_remove_flag(c->toggle, LV_OBJ_FLAG_HIDDEN);
	if (s == 1) lv_obj_add_state(c->toggle, LV_STATE_CHECKED); else lv_obj_remove_state(c->toggle, LV_STATE_CHECKED);
	page_refresh_softkeys();
}
static void waiting_read(int status, const char *output, void *user)
{
	struct call_settings *c = user;
	if (shown == c) {
		const char *line = output ? strstr(output, "+FLIPSS: cw,") : NULL;
		int on = -1;
		if (status == 0 && line && strstr(output, "OK\n") && sscanf(line, "+FLIPSS: cw,%d", &on) != 1) on = -1;
		c->state[0] = on == 0 || on == 1 ? on : -2;
		c->asking = -1;
		page_busy(c->page, NULL, NULL);
		waiting_show(c);
	}
	release(c);
}
static void waiting_changed(int status, const char *output, void *user)
{
	struct call_settings *c = user;
	if (shown == c) {
		bool ok = status == 0 && output && strstr(output, "OK\n") && !strstr(output, "ERROR");
		if (!ok) { page_busy(c->page, NULL, NULL); c->asking = -1; shell_toast("Network or SIM card error"); waiting_show(c); }
		else { c->state[0] = -1; waiting_show(c); ask(c, "cw?", waiting_read); }
	}
	release(c);
}
static void waiting_clicked(lv_event_t *event)
{
	(void)event;
	struct call_settings *c = shown;
	if (!c || c->asking >= 0 || c->state[0] < 0) return;
	char command[8]; snprintf(command, sizeof command, "cw,%d", !c->state[0]);
	c->asking = 0;
	page_busy(c->page, "Updating settings...", NULL);
	ask(c, command, waiting_changed);
}

/* ---- the pages ---------------------------------------------------------------------------------------------- */
static void closed(page_t *p)
{
	struct call_settings *c = p->ctx;
	if (shown == c) shown = NULL;
	release(c);
}
static struct call_settings *open_page(const char *title, bool waiting)
{
	struct call_settings *c = calloc(1, sizeof *c); if (!c) return NULL;
	page_t *p = page_push(title); if (!p) { free(c); return NULL; }
	c->page = p; c->refs = 1; c->asking = -1; c->changing = -1; c->waiting = waiting;
	p->ctx = c; p->on_destroy = closed;
	for (int i = 0; i < FORWARD_REASONS; i++) c->state[i] = -1;
	shown = c;
	return c;
}
static void forwarding_open(lv_event_t *event)
{
	(void)event;
	struct call_settings *c = open_page("Call forwarding", false); if (!c) return;
	lv_obj_t *list = c->list = page_list(c->page), *text, *unused;
	for (int i = 0; i < FORWARD_REASONS; i++) {
		lv_obj_t *row = page_setting_row(c->page, list, LV_SYMBOL_CALL, forward_titles[i], false, &text, &c->summary[i], &unused);
		page_summary_whole(c->summary[i]);
		page_add_focusable(c->page, row);
		lv_obj_add_event_cb(row, forward_clicked, LV_EVENT_CLICKED, (void *)(uintptr_t)i);
		page_row_keys(row, &forward_keys, (void *)(uintptr_t)i);
	}
	page_set_softkeys(c->page, "", "", "Back");
	forward_show(c);
	forward_next(c);
}
static void additional_open(lv_event_t *event)
{
	(void)event;
	struct call_settings *c = open_page("Additional settings", true); if (!c) return;
	lv_obj_t *list = c->list = page_list(c->page), *text;
	lv_obj_t *row = page_setting_row(c->page, list, LV_SYMBOL_CALL, "Call waiting", true, &text, &c->summary[0], &c->toggle);
	page_summary_whole(c->summary[0]);
	page_add_focusable(c->page, row);
	lv_obj_add_event_cb(row, waiting_clicked, LV_EVENT_CLICKED, NULL);
	page_row_keys(row, &waiting_keys, NULL);
	page_set_softkeys(c->page, "", "", "Back");
	c->asking = 0;
	waiting_show(c);
	ask(c, "cw?", waiting_read);
}
/* ---- Answer options (stock AnswerOptionSettings; Settings.Global, defaults on, on, off): kept in the person's
 * settings and read by the call screen (apps.c) when a call rings, connects or the lid moves. ------------------ */
static const struct { const char *title, *key; int fallback; } answer_options[] = {
	{"Flip open", "flip_open_to_answer_call", 1},
	{"Any key", "any_key_to_answer_call", 1},
	{"Auto with handsfree", "auto_answer_with_handsfree", 0},
};
enum { ANSWER_OPTIONS = sizeof answer_options / sizeof answer_options[0] };
static lv_obj_t *answer_switch[ANSWER_OPTIONS];
static void answer_show(void)
{
	for (unsigned i = 0; i < ANSWER_OPTIONS; i++) if (answer_switch[i]) {
		if (settings_read_int(answer_options[i].key, answer_options[i].fallback) == 1) lv_obj_add_state(answer_switch[i], LV_STATE_CHECKED);
		else lv_obj_remove_state(answer_switch[i], LV_STATE_CHECKED);
	}
}
static void answer_clicked(lv_event_t *event)
{
	unsigned i = (unsigned)(uintptr_t)lv_event_get_user_data(event);
	int now = settings_read_int(answer_options[i].key, answer_options[i].fallback) == 1;
	settings_write_int(answer_options[i].key, !now);
	answer_show();
}
static void answer_closed(page_t *p) { (void)p; for (unsigned i = 0; i < ANSWER_OPTIONS; i++) answer_switch[i] = NULL; }
static void answer_open(lv_event_t *event)
{
	(void)event;
	page_t *p = page_push("Answer options"); if (!p) return;   /* text-lint: ok stock TctSettings page title, not a menu */
	p->on_destroy = answer_closed;
	lv_obj_t *list = page_list(p), *text, *summary;
	for (unsigned i = 0; i < ANSWER_OPTIONS; i++) {
		lv_obj_t *row = page_setting_row(p, list, "", answer_options[i].title, true, &text, &summary, &answer_switch[i]);
		lv_obj_add_flag(summary, LV_OBJ_FLAG_HIDDEN);
		page_add_focusable(p, row);
		lv_obj_add_event_cb(row, answer_clicked, LV_EVENT_CLICKED, (void *)(uintptr_t)i);
	}
	page_set_softkeys(p, "", "Change", "Back");
	answer_show();
}
static void speed_dial_open(lv_event_t *event) { (void)event; contacts_speed_settings(); }
static void blocked_open(lv_event_t *event) { (void)event; call_filter_open(); }
void call_settings_open(void)
{
	page_t *p = page_push("Call settings"); if (!p) return;
	lv_obj_t *list = page_list(p);
	list_item(p, list, LV_SYMBOL_CALL, "Answer options", answer_open, NULL);   /* text-lint: ok stock page title */
	list_item(p, list, LV_SYMBOL_CALL, "Speed dial", speed_dial_open, NULL);
	list_item(p, list, LV_SYMBOL_CLOSE, "Blocked calls", blocked_open, NULL);
	if (carrier_config_bool("call_forwarding_visibility_bool")) list_item(p, list, LV_SYMBOL_CALL, "Call forwarding", forwarding_open, NULL);
	if (carrier_config_bool("additional_settings_call_waiting_visibility_bool"))
		list_item(p, list, LV_SYMBOL_SETTINGS, "Additional settings", additional_open, NULL);
	page_set_softkeys(p, "", "Select", "Back");
}

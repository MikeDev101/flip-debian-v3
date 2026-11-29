/* Settings > Network > Hotspot: the phone's mobile data shared over Wi-Fi (backend: flip-hotspot, see
 * tools/platform/hotspot). Built only from shared components: setting rows with row keys, text field, choice
 * list, confirmation, information rows, empty state, toast. The backend is the authority for every value and
 * state; this page shows what `flip-hotspot status` says, and asks it again every 5 s while it is in front. */
#define _GNU_SOURCE
#include "flipui.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { ROW_SWITCH, ROW_NAME, ROW_PASSWORD, ROW_SECURITY, ROW_DEVICES, ROW_AUTO_OFF, ROW_COUNT };
enum { MAX_LISTED = 10 };
struct hotspot_device { char mac[18], ip[16], name[64]; };
static struct {
	char state[16], reason[32], ssid[136], security[8], password[72];
	int auto_off, devices;
	struct hotspot_device device[MAX_LISTED];
	unsigned listed;
	bool loaded;
} status;
struct hotspot_page {
	page_t *page;
	lv_obj_t *row[ROW_COUNT], *summary[ROW_COUNT], *toggle;
	lv_timer_t *timer;
};
static struct hotspot_page *shown;
static page_t *devices_page;
static bool fetching, switching, starting;
static int status_tag, switch_tag, save_tag, ended_tag;   /* ended_tag: never cancelled by the page */
static const int auto_off_minutes[] = {5, 10, 20, 30, 60, 0};
enum { AUTO_OFF_COUNT = sizeof auto_off_minutes / sizeof auto_off_minutes[0] };
static void fetch(void);
static void devices_fill(page_t *p);

static bool on(void) { return !strcmp(status.state, "on"); }
/* Stock: no hotspot in airplane mode (TctSettings ignores the switch; airplane mode turns a running one off). */
static bool switch_blocked(void) { return !on() && !switching && settings_read_int("flight_mode", 0) == 1; }

/* Why the last start did not happen, or "" when there is nothing to say (never started, stopped, idle). */
static const char *reason_text(const char *reason)
{
	if (!reason[0] || !strcmp(reason, "-") || !strcmp(reason, "stopped") || !strcmp(reason, "idle")) return "";
	static const struct { const char *word, *text; } texts[] = {
		{"airplane", "Airplane mode"}, {"no-internet", "No internet"},
		{"no-sim", "No SIM"}, {"no-data", "No mobile data"}, {"no-plan", "No data plan"}, {"ipv6-only", "Not available on this network"},
		{"entitlement", "Not included in your plan"}, {"entitlement-unavailable", "Network problem. Try later"},
		{"radio", "Wi-Fi unavailable"}, {"busy", "Busy"}, {"failed", "Stopped unexpectedly"},
	};
	for (unsigned i = 0; i < sizeof texts / sizeof texts[0]; i++) if (!strcmp(reason, texts[i].word)) return texts[i].text;
	return "Could not turn on";
}

static void copy_field(char *out, size_t size, const char *from, const char *end)
{
	size_t n = (size_t)(end - from);
	if (n >= size) n = size - 1;
	memcpy(out, from, n); out[n] = 0;
}

/* key<TAB>value lines; "device<TAB>mac<TAB>ip<TAB>name" lines. Anything else is ignored. */
static void parse(const char *out)
{
	memset(&status, 0, sizeof status);
	while (*out) {
		const char *end = strchr(out, '\n'); if (!end) end = out + strlen(out);
		const char *tab = memchr(out, '\t', (size_t)(end - out));
		if (tab) {
			size_t key = (size_t)(tab - out); const char *value = tab + 1;
#define IS(name) (key == strlen(name) && !strncmp(out, name, key))
			if (IS("state")) copy_field(status.state, sizeof status.state, value, end);
			else if (IS("reason")) copy_field(status.reason, sizeof status.reason, value, end);
			else if (IS("ssid")) copy_field(status.ssid, sizeof status.ssid, value, end);
			else if (IS("security")) copy_field(status.security, sizeof status.security, value, end);
			else if (IS("password")) copy_field(status.password, sizeof status.password, value, end);
			else if (IS("auto_off")) status.auto_off = atoi(value);
			else if (IS("devices")) status.devices = atoi(value);
			else if (IS("device") && status.listed < MAX_LISTED) {
				struct hotspot_device *d = &status.device[status.listed];
				const char *f2 = memchr(value, '\t', (size_t)(end - value)), *f3 = f2 ? memchr(f2 + 1, '\t', (size_t)(end - f2 - 1)) : NULL;
				if (f3) {
					copy_field(d->mac, sizeof d->mac, value, f2);
					copy_field(d->ip, sizeof d->ip, f2 + 1, f3);
					copy_field(d->name, sizeof d->name, f3 + 1, end);
					status.listed++;
				}
			}
#undef IS
		}
		out = *end ? end + 1 : end;
	}
	status.loaded = status.state[0] != 0;
	static bool was_on;                    /* the status bar shows the hotspot at once, not at the next minute */
	if (on() != was_on) { was_on = on(); shell_tick(); }
}

static void auto_off_text(char *out, size_t size, int minutes)
{
	if (minutes) snprintf(out, size, "%d min", minutes); else snprintf(out, size, "Never");
}

static void refresh(void)
{
	if (!shown) return;
	for (unsigned i = 0; i < ROW_COUNT; i++) {
		char value[160] = "";
		switch (i) {
		case ROW_SWITCH:
			if (switching) snprintf(value, sizeof value, "%s", starting ? "Turning on" : "Turning off");
			else if (switch_blocked()) snprintf(value, sizeof value, "Airplane mode");
			else if (!on()) snprintf(value, sizeof value, "%s", reason_text(status.reason));   /* a refused start stays said */
			break;
		case ROW_NAME: snprintf(value, sizeof value, "%s", status.ssid); break;
		case ROW_PASSWORD: snprintf(value, sizeof value, "%s", status.password); break;
		case ROW_SECURITY: snprintf(value, sizeof value, "%s", !strcmp(status.security, "open") ? "None" : status.security[0] ? "WPA2-Personal" : ""); break;
		case ROW_DEVICES: if (on()) { if (status.devices) snprintf(value, sizeof value, "%d", status.devices); else snprintf(value, sizeof value, "None"); } break;
		case ROW_AUTO_OFF: if (status.loaded) auto_off_text(value, sizeof value, status.auto_off); break;
		}
		if (!status.loaded && i != ROW_SWITCH) snprintf(value, sizeof value, "Updating");
		lv_label_set_text(shown->summary[i], value);
		if (value[0]) lv_obj_remove_flag(shown->summary[i], LV_OBJ_FLAG_HIDDEN);
		else lv_obj_add_flag(shown->summary[i], LV_OBJ_FLAG_HIDDEN);
		lv_obj_set_height(shown->row[i], value[0] ? 56 : 44);
	}
	/* an open network has no password to show or change */
	if (!strcmp(status.security, "open")) lv_obj_add_flag(shown->row[ROW_PASSWORD], LV_OBJ_FLAG_HIDDEN);
	else lv_obj_remove_flag(shown->row[ROW_PASSWORD], LV_OBJ_FLAG_HIDDEN);
	if (switch_blocked()) lv_obj_add_state(shown->row[ROW_SWITCH], LV_STATE_DISABLED);
	else lv_obj_remove_state(shown->row[ROW_SWITCH], LV_STATE_DISABLED);
	if (on() && !switching) lv_obj_add_state(shown->toggle, LV_STATE_CHECKED);
	else lv_obj_remove_state(shown->toggle, LV_STATE_CHECKED);
	page_refresh_softkeys();
}

static void fetched(int st, const char *out, void *user)
{
	(void)user; fetching = false;
	if (st == 0) parse(out);
	if (st == 0 && !status.loaded) memset(&status, 0, sizeof status);
	refresh();
	if (devices_page) devices_fill(devices_page);
}

static void fetch(void)
{
	if (fetching) return;
	fetching = true;
	const char *args[] = {"flip-hotspot", "status", NULL};
	job_run_argv(args, fetched, &status_tag, false);
}

/* ------------------------------------------------------------------------------ ended by itself: a notice */
/* Stock tells the user when the hotspot turns itself off (ServiceWifiResources: "Mobile Hotspot is turned off due to
 * inactivity.", "Mobile Hotspot has no internet access ..."). Here: one card on the shared notice when the tether
 * flag drops for a reason that was not the user's; held while the lid is closed or a call or alert is in front.
 * Called once a second from shell_tick (no timer of its own); the status is read only when the flag drops. */
static bool tether_was, ended_unseen;
static const char *ended_text;
static void ended_opened(bool open) { if (open) hotspot_open(); }
static const char *ended_reason_text(const char *reason)
{
	if (!strcmp(reason, "idle")) return "Due to inactivity";
	if (!strcmp(reason, "no-internet")) return "No internet access";
	if (!strcmp(reason, "entitlement") || !strcmp(reason, "entitlement-unavailable") || !strcmp(reason, "failed"))
		return reason_text(reason);
	return NULL;                                    /* stopped, airplane mode, Wi-Fi taken: the user's own doing */
}
static void ended_status(int st, const char *out, void *user)
{
	(void)user;
	if (st) return;
	parse(out);                                     /* the page's own fetch state is left alone */
	if (shown) refresh();
	if (on() || !(ended_text = ended_reason_text(status.reason))) return;
	ended_unseen = true;
}
void hotspot_tick(void)
{
	bool tether = plat_device_flag("tether");
	if (tether_was && !tether && !switching) {
		const char *args[] = {"flip-hotspot", "status", NULL};
		job_run_argv(args, ended_status, &ended_tag, false);
	}
	if (tether && !tether_was) { ended_unseen = false; shell_notice_dismiss(ended_opened); }
	tether_was = tether;
	if (ended_unseen && !plat_lid_closed() && plat_screen_on() && !shell_notice_visible()
	    && !apps_call_in_progress() && !alerts_foreground()) {
		shell_notice_show("Hotspot turned off", ended_text, ended_opened);
		ended_unseen = !shell_notice_visible();
	}
}

/* --------------------------------------------------------------------------------------------- on / off */
static void switch_status(int st, const char *out, void *user)
{
	(void)user;
	fetched(st, out, NULL);
	if (st) return;
	bool in_front = shown && page_top() == shown->page;        /* in front, the switch row says it */
	if (starting && !on() && !in_front) shell_toast_outcome(reason_text(status.reason)[0] ? reason_text(status.reason) : "Could not turn on");
	else if (!starting && on()) shell_toast_outcome("Could not turn off");
}

static void switched(int st, const char *out, void *user)
{
	(void)st; (void)out; (void)user;
	switching = false;
	job_cancel_user(&status_tag);         /* a poll from before the switch must not answer for it */
	fetching = true;
	const char *args[] = {"flip-hotspot", "status", NULL};
	job_run_argv(args, switch_status, &status_tag, true);
}

static void toggle(void)
{
	if (switching || !status.loaded) { shell_toast("Updating"); return; }
	if (switch_blocked()) return;                              /* the row says why */
	switching = true; starting = !on();
	refresh();
	const char *args[] = {"flip-hotspot", starting ? "start" : "stop", NULL};
	job_run_argv(args, switched, &switch_tag, true);
}

/* ----------------------------------------------------------------------------------------------- saving */
struct pending_save { char key[16], value[136]; bool secret; };
static struct pending_save save;

static void saved(int st, const char *out, void *user)
{
	(void)out; (void)user;
	if (st) { shell_toast_outcome("Not saved"); return; }
	if (job_completion_in_front() == 1) page_pop();     /* the editor or chooser, if it is still in front */
	job_cancel_user(&status_tag);
	fetch();
}

static void save_now(void *user)
{
	(void)user;
	if (save.secret) {
		char input[160]; int n = snprintf(input, sizeof input, "%s\n", save.value);
		const char *args[] = {"flip-hotspot", "set", save.key, NULL};
		job_run_argv_input(args, input, (size_t)n, saved, &save_tag, true);
		explicit_bzero(input, sizeof input);
	} else {
		const char *args[] = {"flip-hotspot", "set", save.key, save.value, NULL};
		job_run_argv(args, saved, &save_tag, true);
	}
	explicit_bzero(&save, sizeof save);
}

/* Stock: changing the setup disconnects every device, so it is confirmed while devices are connected. */
static void save_setting(const char *key, const char *value, bool secret)
{
	snprintf(save.key, sizeof save.key, "%s", key);
	snprintf(save.value, sizeof save.value, "%s", value);
	save.secret = secret;
	if (on() && status.devices) page_confirm_choice("Save changes?", "Connected devices will be disconnected", "Save", save_now, NULL, NULL, false);
	else save_now(NULL);
}

/* -------------------------------------------------------------------------------------- name, password */
static lv_obj_t *editor;
static bool editing_name;

static bool valid_text(const char *text)
{
	size_t n = strlen(text);
	if (editing_name) return n >= 1 && n <= 32;                /* bytes of UTF-8, as stock */
	if (n < 8 || n > 63) return false;
	for (size_t i = 0; i < n; i++) if ((unsigned char)text[i] < 32 || (unsigned char)text[i] > 126) return false;
	return true;
}

static void editor_keys(page_t *p)
{
	p->sk_mid = editor && valid_text(lv_textarea_get_text(editor)) ? "Save" : "";   /* stock hides Save until valid */
	page_refresh_softkeys();
}

static void editor_changed(lv_event_t *e) { (void)e; page_t *p = page_top(); if (p) editor_keys(p); }

static void editor_ready(lv_event_t *e)
{
	(void)e;
	if (!editor) return;
	const char *text = lv_textarea_get_text(editor);
	if (!valid_text(text)) return;
	save_setting(editing_name ? "name" : "password", text, true);
}

static void editor_closed(page_t *p) { (void)p; editor = NULL; }

static void edit(bool name)
{
	page_t *p = page_push(name ? "Name" : "Password");
	if (!p) { shell_toast("Unavailable"); return; }
	editing_name = name;
	p->on_destroy = editor_closed;
	p->sk_left = ""; p->sk_right = "Back";
	editor = page_textarea(p, p->root, name ? "Name" : "Password", false, false, true);
	lv_textarea_set_max_length(editor, name ? 32 : 63);
	lv_textarea_set_text(editor, name ? status.ssid : status.password);
	lv_obj_add_event_cb(editor, editor_changed, LV_EVENT_VALUE_CHANGED, NULL);
	lv_obj_add_event_cb(editor, editor_ready, LV_EVENT_READY, NULL);
	editor_keys(p);
}

/* -------------------------------------------------------------------------------- security, auto-off */
static void security_open_confirmed(void *user) { (void)user; save_setting("security", "open", false); }

static void security_picked(lv_event_t *e)
{
	bool open = (bool)(uintptr_t)lv_event_get_user_data(e);
	if (open == !strcmp(status.security, "open")) { page_pop(); return; }
	if (open) page_confirm_choice("No password?", "Anyone nearby can use your mobile data", "Continue", security_open_confirmed, NULL, NULL, false);
	else save_setting("security", "wpa2", false);
}

static void auto_off_picked(lv_event_t *e)
{
	int minutes = (int)(intptr_t)lv_event_get_user_data(e);
	if (minutes == status.auto_off) { page_pop(); return; }
	char value[8]; snprintf(value, sizeof value, "%d", minutes);
	save_setting("auto-off", value, false);
}

static void choose(const char *title, unsigned count, const char *const labels[], unsigned selected, lv_event_cb_t picked, const intptr_t values[])
{
	page_t *p = page_push(title);
	if (!p) { shell_toast("Unavailable"); return; }
	lv_obj_t *list = page_list(p);
	for (unsigned i = 0; i < count; i++)
		list_item(p, list, i == selected ? LV_SYMBOL_OK : "", labels[i], picked, (void *)values[i]);
	lv_obj_t *focus = lv_group_get_obj_by_index(p->group, selected);
	if (focus) lv_group_focus_obj(focus);
	page_set_softkeys(p, "", "Select", "Back");
}

static void security_open(void)
{
	static const char *const labels[] = {"WPA2-Personal", "None"};
	static const intptr_t values[] = {0, 1};
	choose("Security", 2, labels, !strcmp(status.security, "open"), security_picked, values);
}

static void auto_off_open(void)
{
	static const char *const labels[AUTO_OFF_COUNT] = {"5 min", "10 min", "20 min", "30 min", "60 min", "Never"};
	static intptr_t values[AUTO_OFF_COUNT];
	unsigned selected = 0;
	for (unsigned i = 0; i < AUTO_OFF_COUNT; i++) {
		values[i] = auto_off_minutes[i];
		if (auto_off_minutes[i] == status.auto_off) selected = i;
	}
	choose("Turn off when idle", AUTO_OFF_COUNT, labels, selected, auto_off_picked, values);
}

/* ------------------------------------------------------------------------------------------- devices */
static void devices_fill(page_t *p)
{
	lv_obj_clean(p->root); p->list = NULL;
	if (!on() || !status.listed) {
		page_empty(p->root, on() ? "No devices" : "Hotspot off");
		return;
	}
	for (unsigned i = 0; i < status.listed; i++) {
		const struct hotspot_device *d = &status.device[i];
		/* the name the device gave and its address (C3: the MAC is a detail nobody reads) */
		page_info_row(p->root, d->name[0] ? d->name : "Unnamed", d->ip[0] ? d->ip : "Connecting");
	}
}

static void devices_closed(page_t *p) { if (devices_page == p) devices_page = NULL; }

static void devices_open(void)
{
	page_t *p = page_push("Connected devices");
	if (!p) { shell_toast("Unavailable"); return; }
	devices_page = p;
	p->on_destroy = devices_closed;
	page_set_softkeys(p, "", "", "Back");
	devices_fill(p);
}

/* ---------------------------------------------------------------------------------------------- page */
static void clicked(lv_event_t *e)
{
	unsigned row = (unsigned)(uintptr_t)lv_event_get_user_data(e);
	if (row != ROW_SWITCH && !status.loaded) { shell_toast("Updating"); return; }
	switch (row) {
	case ROW_SWITCH: toggle(); break;
	case ROW_NAME: edit(true); break;
	case ROW_PASSWORD: edit(false); break;
	case ROW_SECURITY: security_open(); break;
	case ROW_DEVICES: devices_open(); break;
	case ROW_AUTO_OFF: auto_off_open(); break;
	}
}

static const char *centre(void *user)
{
	if ((uintptr_t)user != ROW_SWITCH) return "Open";
	return switch_blocked() ? "" : "Change";
}
static const struct page_row_keys row_keys = {.centre = centre};

static void tick(lv_timer_t *timer)
{
	(void)timer;
	page_t *top = page_top();
	if (shown && top && (top == shown->page || top == devices_page)) fetch();     /* only while it is looked at */
}
static void page_shown(page_t *p) { (void)p; refresh(); fetch(); }
static void page_closed(page_t *p)
{
	struct hotspot_page *c = p->ctx;
	if (c->timer) lv_timer_delete(c->timer);
	if (shown == c) shown = NULL;
	free(c);
	job_cancel_user(&status_tag);
}

void hotspot_open(void)
{
	if (shown) { page_reveal(shown->page); return; }
	struct hotspot_page *c = calloc(1, sizeof *c);
	if (!c) { shell_toast("Memory unavailable"); return; }
	page_t *p = page_push("Hotspot");
	if (!p) { free(c); return; }
	c->page = p; p->ctx = c; p->on_destroy = page_closed; p->on_show = page_shown;
	static const char *const titles[ROW_COUNT] = {"Hotspot", "Name", "Password", "Security", "Connected devices", "Turn off when idle"};
	static const char *const icons[ROW_COUNT] = {LV_SYMBOL_WIFI, LV_SYMBOL_EDIT, LV_SYMBOL_EYE_OPEN, LV_SYMBOL_SETTINGS, LV_SYMBOL_LIST, LV_SYMBOL_POWER};
	lv_obj_t *list = page_list(p), *text;
	for (unsigned i = 0; i < ROW_COUNT; i++) {
		c->row[i] = page_setting_row(p, list, icons[i], titles[i], i == ROW_SWITCH, &text, &c->summary[i], i == ROW_SWITCH ? &c->toggle : &text);
		page_add_focusable(p, c->row[i]);
		lv_obj_add_event_cb(c->row[i], clicked, LV_EVENT_CLICKED, (void *)(uintptr_t)i);
		page_row_keys(c->row[i], &row_keys, (void *)(uintptr_t)i);
	}
	page_set_softkeys(p, "", "Change", "Back");
	shown = c;
	c->timer = lv_timer_create(tick, 5000, NULL);
	refresh(); fetch();
}

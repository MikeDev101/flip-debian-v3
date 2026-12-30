/* The browser's Mozilla account: signing in (on Mozilla's own page), the pages open on the person's other devices, and
 * sending one there. What arrives comes as a notification (web_notice.c). docs/ui/browser.md */
#include "web.h"
#include <stdio.h>
#include <string.h>

#define DEVICES 16
#define THEIRS 48
static int state = -1;                  /* enum fweb_account; -1: not told yet */
static char whose[120];
static struct device { bool takes; char id[80], name[80]; } devices[DEVICES];
static struct theirs { char title[120], device[80], address[FWEB_TEXT]; } theirs[THEIRS];
static int device_count = -1, their_count = -1;
static page_t *page, *sending;
static void render(void);

static void field(char **from, char *out, size_t room) { char *value = strsep(from, "\t"); snprintf(out, room, "%s", value ? value : ""); }
/* One of a list told in order: true once it is whole. */
static bool listed(const struct fweb_message *m, int most, int *count)
{
	int all = m->b > most ? most : m->b;
	if (all && m->a != all - 1) return false;
	*count = all; return true;
}
void web_account_told(const struct fweb_message *m)
{
	char text[FWEB_TEXT], *rest = text; bool whole = true;
	memcpy(text, m->text, sizeof text);
	if (m->type == FWEB_ACCOUNT) {
		state = m->a; snprintf(whose, sizeof whose, "%.*s", (int)sizeof whose - 1, text);
		if (state != FWEB_SIGNED_IN) device_count = their_count = -1;
	} else if (m->a < 0) return;
	else if (m->type == FWEB_DEVICE) {
		if (m->a < DEVICES && m->a < m->b) {
			devices[m->a].takes = m->c;
			field(&rest, devices[m->a].id, sizeof devices->id); field(&rest, devices[m->a].name, sizeof devices->name);
		}
		whole = listed(m, DEVICES, &device_count);
	} else {
		if (m->a < THEIRS && m->a < m->b) {
			field(&rest, theirs[m->a].address, sizeof theirs->address); field(&rest, theirs[m->a].title, sizeof theirs->title); field(&rest, theirs[m->a].device, sizeof theirs->device);
		}
		whole = listed(m, THEIRS, &their_count);
	}
	if (whole) render();
}
void web_account_ended(void) { state = device_count = their_count = -1; render(); }
bool web_account_signed_in(void) { return state == FWEB_SIGNED_IN; }
bool web_account_seen(void) { page_t *top = page_top(); return top && (top == page || top == sending); }

static void sign_in(lv_event_t *e) { (void)e; web_view(NULL); web_say(FWEB_ACCOUNT_DO, FWEB_SIGN_IN, 0, 0, NULL); }
static void signed_out(void *unused) { (void)unused; web_say(FWEB_ACCOUNT_DO, FWEB_SIGN_OUT, 0, 0, NULL); }
static void sign_out(void *unused) { (void)unused; page_confirm_choice("Sign out?", whose, "Sign out", signed_out, NULL, NULL, true); }
static void options(page_t *p)
{
	(void)p; static const struct page_option items[] = {{LV_SYMBOL_CLOSE, "Sign out", sign_out}};
	page_options(items, 1, NULL);
}
static void open_theirs(lv_event_t *e) { int at = (int)(intptr_t)lv_event_get_user_data(e); if (at < their_count) web_view(theirs[at].address); }
static void send_to(lv_event_t *e)
{
	int at = (int)(intptr_t)lv_event_get_user_data(e);
	if (at >= device_count) return;
	char id[sizeof devices->id]; snprintf(id, sizeof id, "%s", devices[at].id);
	page_pop(); web_say(FWEB_ACCOUNT_DO, FWEB_SEND_PAGE, 0, 0, id);
}
static lv_obj_t *cleared(page_t *p) { lv_obj_clean(p->list); p->search_empty = NULL; return p->list; }
static void row(page_t *p, const char *icon, const char *title, const char *under, lv_event_cb_t pressed, int at)
{
	lv_obj_t *text, *summary, *item = page_setting_row(p, p->list, icon, title, false, &text, &summary, NULL);
	lv_label_set_text(summary, under);
	page_add_focusable(p, item); lv_obj_add_event_cb(item, pressed, LV_EVENT_CLICKED, (void *)(intptr_t)at);
}
static void note(page_t *p, const char *text) { page_text_role(page_label(p->list, text, NULL), PAGE_TEXT_CENTRED); }
static void render(void)
{
	if (page) {
		struct page_place place = page_place_note(page);
		lv_obj_t *list = cleared(page); bool in = state == FWEB_SIGNED_IN;
		web_starting(page, state < 0 && web_start());
		if (state < 0) { if (!web_start()) note(page, "Browser stopped"); }
		else if (!in) {
			if (whose[0]) page_info_row(list, "Account", whose);
			list_item(page, list, LV_SYMBOL_RIGHT, state == FWEB_SIGN_IN_AGAIN ? "Sign in again" : "Sign in", sign_in, NULL);
		} else {
			page_info_row(list, "Account", whose);
			for (int i = 0; i < their_count; i++) row(page, LV_SYMBOL_FILE, theirs[i].title, theirs[i].device, open_theirs, i);
			if (their_count <= 0) note(page, their_count ? "Loading" : "No pages open on other devices");
		}
		page->on_left = in ? options : NULL;
		page_set_softkeys(page, in ? "Options" : "", state >= 0 && (!in || their_count > 0) ? "Open" : "", "Back");
		page_place_restore(page, place, NULL);
	}
	if (sending) {
		struct page_place place = page_place_note(sending); int shown = 0;
		cleared(sending);
		for (int i = 0; i < device_count; i++) if (devices[i].takes) { list_item(sending, sending->list, LV_SYMBOL_UPLOAD, devices[i].name, send_to, (void *)(intptr_t)i); shown++; }
		if (!shown) note(sending, state == FWEB_SIGNED_IN && device_count < 0 ? "Loading" : "No other devices");
		page_set_softkeys(sending, "", shown ? "Send" : "", "Back");
		page_place_restore(sending, place, NULL);
	}
}
static void shown(page_t *p) { (void)p; web_start(); web_sight(); web_say(FWEB_ACCOUNT_DO, FWEB_ACCOUNT_TELL, 0, 0, NULL); render(); }
static void hidden(page_t *p) { (void)p; web_sight(); }
static void closed(page_t *p) { if (p == page) page = NULL; if (p == sending) sending = NULL; web_sight(); }
static void open_page(page_t **which, const char *title)
{
	if (!page_home_open(which, title, closed)) return;
	(*which)->on_show = shown; (*which)->on_hide = hidden;
	shown(*which);
}
void web_account_open(void *unused) { (void)unused; open_page(&page, "Mozilla account"); }
void web_account_send(void *unused) { (void)unused; open_page(&sending, "Send to device"); }

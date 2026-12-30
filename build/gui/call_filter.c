/* Settings > Call settings > Blocked calls: whose calls may ring, and the numbers that are blocked. This page only keeps
 * the person's choices; fc_screen (tools/ux/contacts) reads them for each call, for the ring hook and the call screen. */
#include "contacts.h"
#include "flipui.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { BLOCKED_MOST = 500 };
enum { ANYONE, ANYONE_EXCEPT };                      /* "call_filter"; 2: contacts only */
static const struct { const char *title, *key; } kinds[] = {
	{"Block unknown", "call_filter_unknown"}, {"Block restricted", "call_filter_restricted"}};
enum { KINDS = sizeof kinds / sizeof kinds[0] };
static struct { lv_obj_t *choice, *row[KINDS], *toggle[KINDS], *count; } shown;
static char (*blocked)[FC_NUMBER_MAX];
static unsigned blocked_count;
static void list_shown(page_t *p);

static const char *blocked_path(void)
{
	static char path[512];
	snprintf(path, sizeof path, "%s/blocked_numbers", settings_directory());
	return path;
}
/* The numbers as they are stored now; false: they cannot be read, and are not written over. */
static bool blocked_read(void)
{
	if (!blocked && !(blocked = calloc(BLOCKED_MOST, sizeof *blocked))) return false;
	blocked_count = 0;
	FILE *f = fopen(blocked_path(), "re");
	if (!f) return errno == ENOENT;
	char line[64];
	while (blocked_count < BLOCKED_MOST && fgets(line, sizeof line, f)) {
		line[strcspn(line, "\n")] = 0;
		if (line[0] && strlen(line) < sizeof *blocked) snprintf(blocked[blocked_count++], sizeof *blocked, "%s", line);
	}
	bool whole = !ferror(f);
	fclose(f);
	return whole;
}
static int blocked_find(const char *number)
{
	for (unsigned i = 0; i < blocked_count; i++) if (fc_number_equal(blocked[i], number)) return (int)i;
	return -1;
}
bool call_filter_blocked(const char *number) { return blocked_read() && blocked_find(number) >= 0; }
bool call_filter_block(const char *number, bool on)
{
	char kept[FC_NUMBER_MAX];
	if (!blocked_read()) { shell_toast("Could not save"); return false; }
	if (fc_normalize_number(kept, sizeof kept, number) || !strpbrk(kept, "0123456789")) { shell_toast("Invalid number"); return false; }
	int at = blocked_find(kept);
	if (on == (at >= 0)) return true;
	if (on && blocked_count == BLOCKED_MOST) { shell_toast("List is full"); return false; }
	char *text = malloc((blocked_count + 1) * (sizeof *blocked + 1) + 1); size_t used = 0;
	if (!text) { shell_toast("Memory unavailable"); return false; }
	text[0] = 0;
	for (unsigned i = 0; i < blocked_count; i++)         /* every form of the number goes: one left would still block it */
		if (on || !fc_number_equal(blocked[i], kept)) used += (size_t)sprintf(text + used, "%s\n", blocked[i]);
	if (on) sprintf(text + used, "%s\n", kept);
	bool saved = plat_write_file(blocked_path(), text);  /* says so itself when it fails */
	free(text);
	if (saved) shell_toast(on ? "Number blocked" : "Number unblocked");
	return saved;
}

/* ---- Blocked numbers */
static void number_typed(void *user, const char *number) { (void)user; if (call_filter_block(number, true)) page_pop(); }
static void number_add(page_t *p)
{
	(void)p;
	page_text_entry(&(struct page_entry){.title = "Block number", .placeholder = "Number", .verb = "Block", .max = FC_NUMBER_MAX - 1, .numeric = true},
	                number_typed, NULL, NULL);
}
static bool empty_key(page_t *p, int code) { if (code != K_OK) return false; number_add(p); return true; }
static void unblock_confirmed(void *number)
{
	call_filter_block(number, false); free(number);
	page_t *p = page_top(); if (p && p->on_show == list_shown) list_shown(p);
}
static void number_clicked(lv_event_t *e)
{
	unsigned i = (unsigned)(uintptr_t)lv_event_get_user_data(e);
	char *number = i < blocked_count ? strdup(blocked[i]) : NULL;
	if (number) page_confirm_choice("Unblock number?", contacts_name(number), "Unblock", unblock_confirmed, free, number, false);
}
static void list_shown(page_t *p)
{
	lv_obj_clean(p->list);
	bool read = blocked_read();
	for (unsigned i = 0; read && i < blocked_count; i++)
		list_item(p, p->list, LV_SYMBOL_CLOSE, contacts_name(blocked[i]), number_clicked, (void *)(uintptr_t)i);
	bool any = read && blocked_count;
	if (!any) page_empty(p->list, read ? "No blocked numbers" : "Blocked numbers unavailable");
	p->on_left = any ? number_add : NULL;
	p->on_key = read && !any ? empty_key : NULL;
	page_set_softkeys(p, any ? "Add" : "", any ? "Unblock" : read ? "Add" : "", "Back");
}
static void list_open(lv_event_t *e)
{
	(void)e;
	page_t *p = page_push("Blocked numbers"); if (!p) return;
	p->list = page_list(p); p->on_show = list_shown;
	list_shown(p);
}

/* ---- Blocked calls */
static void refresh(page_t *p)
{
	if (!shown.choice) return;
	int who = settings_read_int("call_filter", ANYONE);
	if (!lv_dropdown_is_open(shown.choice)) lv_dropdown_set_selected(shown.choice, (uint32_t)who);
	for (unsigned i = 0; i < KINDS; i++) {
		if (who == ANYONE_EXCEPT) lv_obj_remove_flag(shown.row[i], LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(shown.row[i], LV_OBJ_FLAG_HIDDEN);
		lv_obj_set_state(shown.toggle[i], LV_STATE_CHECKED, settings_read_int(kinds[i].key, 0) == 1);
	}
	if (!blocked_read()) lv_label_set_text(shown.count, "Unavailable");
	else if (!blocked_count) lv_label_set_text(shown.count, "None");
	else lv_label_set_text_fmt(shown.count, "%u", blocked_count);
	if (page_top() == p) page_refresh_softkeys();
}
static void chosen(lv_event_t *e)
{
	settings_write_int("call_filter", (int)lv_dropdown_get_selected(lv_event_get_target(e)));
	refresh(page_top());
}
static void kind_clicked(lv_event_t *e)
{
	const char *key = kinds[(uintptr_t)lv_event_get_user_data(e)].key;
	settings_write_int(key, settings_read_int(key, 0) != 1);
	refresh(page_top());
}
static void focused(lv_event_t *e)
{
	page_t *p = page_top(); if (!p) return;
	p->sk_mid = lv_event_get_user_data(e); page_refresh_softkeys();
}
static void closed(page_t *p) { (void)p; memset(&shown, 0, sizeof shown); }
void call_filter_open(void)
{
	page_t *p = page_push("Blocked calls"); if (!p) return;
	lv_obj_t *text, *unused;
	page_controls(p, true); p->on_destroy = closed; p->on_show = refresh;
	shown.choice = page_choice_row(p, "Allow calls from", "Anyone\nAnyone except\nContacts only", 0, chosen);
	lv_obj_add_event_cb(shown.choice, focused, LV_EVENT_FOCUSED, "");
	for (unsigned i = 0; i < KINDS; i++) {
		shown.row[i] = page_setting_row(p, p->root, NULL, kinds[i].title, true, &text, &unused, &shown.toggle[i]);
		lv_obj_add_flag(unused, LV_OBJ_FLAG_HIDDEN);
		page_add_focusable(p, shown.row[i]);
		lv_obj_add_event_cb(shown.row[i], kind_clicked, LV_EVENT_CLICKED, (void *)(uintptr_t)i);
		lv_obj_add_event_cb(shown.row[i], focused, LV_EVENT_FOCUSED, "Change");
	}
	lv_obj_t *numbers = page_setting_row(p, p->root, NULL, "Blocked numbers", false, &text, &shown.count, &unused);
	page_add_focusable(p, numbers);
	lv_obj_add_event_cb(numbers, list_open, LV_EVENT_CLICKED, NULL);
	lv_obj_add_event_cb(numbers, focused, LV_EVENT_FOCUSED, "Open");
	page_set_softkeys(p, "", "", "Back");
	refresh(p);
	lv_group_focus_obj(shown.choice);
}

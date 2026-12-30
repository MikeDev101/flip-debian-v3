/* The Menu: pages of nine with dots, the user's own order, hidden apps, grid or list (docs/ui/menu.md).
 * Stock Launcher3: 3 columns, all_app_layout_type (grid / list), page dots that wrap in its Simple mode; Move and
 * Hide are ours. The apps themselves are apps.c's table (apps_count/name/icon/launch). */
#include "flipui.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define MENU_MAX 32
#define PER_PAGE 9
#define COLUMNS 3
#define TILE 70

struct menu {
	page_t *page;
	lv_obj_t *grid, *dots, *list;
	unsigned char order[MENU_MAX], hidden[MENU_MAX], before[MENU_MAX];   /* app numbers: shown in order, hidden */
	unsigned count, n_hidden;
	unsigned at;                               /* the focused place among the shown apps */
	unsigned char away[MENU_MAX];              /* named by the file but not offered now (Minimal mode): first those of */
	unsigned n_away, n_away_shown;             /* the order, then the hidden ones; kept in the file as they were */
	bool as_list, moving, minimal;             /* minimal: the mode it was read in */
	unsigned came_from;                        /* move: the place the carried app was picked up at */
	lv_obj_t *tiles_of;                        /* the grid that show() last filled ... */
	unsigned tiles_first;                      /* ... with the page that starts at this place */
};
static struct menu *menu;                      /* the open Menu, one at most */

/* ---- the stored choice: /etc/flip/menu, "layout=", "order=", "hidden=" lines naming apps ---- */
static int app_named(const char *name, size_t length)
{
	for (unsigned i = 0; i < apps_count(); i++)
		if (strlen(apps_name(i)) == length && !memcmp(apps_name(i), name, length)) return (int)i;
	return -1;
}
static bool listed(const unsigned char *apps, unsigned count, unsigned app)
{
	for (unsigned i = 0; i < count; i++) if (apps[i] == app) return true;
	return false;
}
static unsigned settings_app(void) { int i = app_named("Settings", 8); return i < 0 ? 0 : (unsigned)i; }
/* Names of LINE (comma-separated) into APPS: each known app once, in the line's order. */
static unsigned names(const char *line, unsigned char *apps, unsigned count)
{
	while (*line) {
		size_t length = strcspn(line, ",\r\n");
		int app = app_named(line, length);
		if (app >= 0 && count < MENU_MAX && !listed(apps, count, (unsigned)app)) apps[count++] = (unsigned char)app;
		line += length; if (*line == ',') line++; else break;
	}
	return count;
}
/* Stock order, nothing hidden, grid; then what the file says, as far as it names apps this build has. An app the
 * file does not name (a newly added one) follows the named ones; Settings is never hidden. */
static void load(struct menu *m)
{
	char path[512], line[1024];
	m->count = m->n_hidden = m->n_away = m->n_away_shown = 0; m->as_list = false; m->minimal = minimal_mode();
	FILE *f = settings_path("menu", path, sizeof path) ? fopen(path, "r") : NULL;
	while (f && fgets(line, sizeof line, f)) {
		if (!strncmp(line, "layout=", 7)) m->as_list = !strncmp(line + 7, "list", 4);
		else if (!strncmp(line, "order=", 6) && !m->count) m->count = names(line + 6, m->order, 0);
		else if (!strncmp(line, "hidden=", 7) && !m->n_hidden) m->n_hidden = names(line + 7, m->hidden, 0);
	}
	if (f) fclose(f);
	unsigned kept = 0;
	for (unsigned i = 0; i < m->count; i++)                     /* hidden wins over order; Settings is never hidden */
		if (m->order[i] == settings_app() || !listed(m->hidden, m->n_hidden, m->order[i])) {
			if (apps_offered(m->order[i])) m->order[kept++] = m->order[i];
			else m->away[m->n_away++] = m->order[i];
		}
	m->count = kept; m->n_away_shown = m->n_away; kept = 0;
	for (unsigned i = 0; i < m->n_hidden; i++)
		if (m->hidden[i] == settings_app()) continue;
		else if (apps_offered(m->hidden[i])) m->hidden[kept++] = m->hidden[i];
		else m->away[m->n_away++] = m->hidden[i];
	m->n_hidden = kept;
	for (unsigned app = 0; app < apps_count() && m->count < MENU_MAX; app++)
		if (apps_offered(app) && !listed(m->order, m->count, app) && !listed(m->hidden, m->n_hidden, app)) m->order[m->count++] = (unsigned char)app;
}
static bool customized(const struct menu *m)
{
	if (m->as_list || m->n_hidden || m->n_away) return true;
	for (unsigned i = 1; i < m->count; i++) if (m->order[i] < m->order[i - 1]) return true;
	return false;
}
static bool save(const struct menu *m)
{
	char text[2048]; size_t used = 0;
	if (!customized(m)) return settings_write_text("menu", "");          /* the stock Menu needs no words */
#define ADD(...) do { int n_ = snprintf(text + used, sizeof text - used, __VA_ARGS__); \
	if (n_ < 0 || (size_t)n_ >= sizeof text - used) { shell_toast("Could not save"); return false; } used += (size_t)n_; } while (0)
	ADD("layout=%s\norder=", m->as_list ? "list" : "grid");
	for (unsigned i = 0; i < m->count; i++) ADD("%s%s", i ? "," : "", apps_name(m->order[i]));
	for (unsigned i = 0; i < m->n_away_shown; i++) ADD(",%s", apps_name(m->away[i]));
	ADD("\nhidden=");
	for (unsigned i = 0; i < m->n_hidden; i++) ADD("%s%s", i ? "," : "", apps_name(m->hidden[i]));
	for (unsigned i = m->n_away_shown; i < m->n_away; i++) ADD("%s%s", i > m->n_away_shown || m->n_hidden ? "," : "", apps_name(m->away[i]));
	ADD("\n");
#undef ADD
	return settings_write_text("menu", text);
}

/* ---- drawing ---- */
static unsigned pages(const struct menu *m) { return m->as_list ? 1 : (m->count + PER_PAGE - 1) / PER_PAGE; }
static void softkeys(struct menu *m)
{
	if (m->moving) page_set_softkeys(m->page, "", "Place", "Cancel");
	else page_set_softkeys(m->page, "Options", "Open", "Back");
}
static void opened(lv_event_t *e)
{
	struct menu *m = menu;
	if (!m || m->moving) return;
	apps_launch((unsigned)(uintptr_t)lv_event_get_user_data(e));
}
static void focused(lv_event_t *e) { if (menu) menu->at = (unsigned)(uintptr_t)lv_event_get_user_data(e); }
/* The page that holds place AT (or the whole list), with the focus on AT. */
static void show(struct menu *m)
{
	if (m->at >= m->count) m->at = m->count ? m->count - 1 : 0;
	lv_obj_t *holder = m->as_list ? m->list : m->grid, *focus = NULL;
	unsigned place = m->at;                          /* building moves the focus (and m->at with it) */
	lv_obj_clean(holder);
	unsigned first = m->as_list ? 0 : place / PER_PAGE * PER_PAGE, last = m->as_list ? m->count : LV_MIN(m->count, first + PER_PAGE);
	for (unsigned i = first; i < last; i++) {
		unsigned app = m->order[i];
		lv_obj_t *item = m->as_list ? list_item(m->page, holder, apps_icon(app), apps_name(app), opened, (void *)(uintptr_t)app)
		                            : page_grid_tile(m->page, holder, TILE, apps_icon(app), apps_name(app), NULL);
		if (!m->as_list) lv_obj_add_event_cb(item, opened, LV_EVENT_CLICKED, (void *)(uintptr_t)app);
		lv_obj_add_event_cb(item, focused, LV_EVENT_FOCUSED, (void *)(uintptr_t)i);
		if (i == place) focus = item;
	}
	m->tiles_of = m->as_list ? NULL : holder; m->tiles_first = first;
	if (focus) {
		lv_obj_update_layout(holder);                /* the rows have their places before the focused one is brought into view */
		lv_group_focus_obj(focus);
		if (m->as_list) lv_obj_scroll_to_view(focus, LV_ANIM_OFF);
	}
	m->at = place;
	if (m->dots) page_dots_set(m->dots, pages(m), place / PER_PAGE);
	snprintf(m->page->title, sizeof m->page->title, "%s", m->moving ? "Move" : "Menu");
	softkeys(m); page_refresh_softkeys();
}
/* The holders for the layout in use (the other layout's are deleted), then the apps. */
static void build(struct menu *m)
{
	page_t *p = m->page;
	unsigned place = m->at;                          /* deleting the old tiles moves the focus, and m->at with it */
	if (m->grid) { page_grid_paged_remove(p, m->grid, m->dots); m->grid = m->dots = NULL; }
	if (m->list) { lv_obj_delete(m->list); m->list = NULL; p->list = NULL; }
	if (m->as_list) { p->grid_cols = 0; m->list = page_list(p); }
	else { p->grid_cols = COLUMNS; m->grid = page_grid_paged(p, PER_PAGE / COLUMNS, TILE, &m->dots); }
	m->at = place;
	show(m);
}

/* ---- moving about ---- */
/* The place the arrow CODE leads to from AT in the grid (docs/ui/menu.md), or AT when it leads nowhere. */
static unsigned towards(const struct menu *m, unsigned at, int code)
{
	unsigned page = at / PER_PAGE, within = at % PER_PAGE, row = within / COLUMNS, column = within % COLUMNS, n = pages(m);
	unsigned page_last = LV_MIN(m->count, (page + 1) * PER_PAGE) - 1;
	if (code == K_UP) return row ? at - COLUMNS : at;
	if (code == K_DOWN) return at + COLUMNS <= page_last ? at + COLUMNS : row < (page_last % PER_PAGE) / COLUMNS ? page_last : at;
	if (code == K_RIGHT && column < COLUMNS - 1 && at < page_last) return at + 1;
	if (code == K_LEFT && column) return at - 1;
	if (n < 2) return at;
	unsigned other = code == K_RIGHT ? (page + 1) % n : (page + n - 1) % n;          /* the pages wrap, as stock */
	unsigned other_last = LV_MIN(m->count, (other + 1) * PER_PAGE) - 1;
	unsigned target = other * PER_PAGE + row * COLUMNS + (code == K_RIGHT ? 0 : COLUMNS - 1);
	return LV_MIN(target, other_last);
}
static void move_end(struct menu *m, bool keep)
{
	if (!keep) { memcpy(m->order, m->before, sizeof m->order); m->at = m->came_from; }
	m->moving = false;
	bool saved = !keep || save(m);
	if (keep && !saved) { memcpy(m->order, m->before, sizeof m->order); m->at = m->came_from; }
	show(m);
	if (keep && saved && m->at != m->came_from) shell_toast("Moved");
}
/* Before the focus or the carried app goes to TO: another page of tiles turns to that side, else the selection glides. */
static void moves(const struct menu *m, unsigned to, int code)
{
	if (!m->as_list && to / PER_PAGE != m->at / PER_PAGE) motion_turn(m->grid, code == K_LEFT);
	else motion_select();
}
static void carry(struct menu *m, unsigned to, int code)
{
	if (to == m->at) return;
	moves(m, to, code);
	unsigned char app = m->order[m->at];
	m->order[m->at] = m->order[to]; m->order[to] = app;      /* it trades places with the app it lands on */
	m->at = to; show(m);
}
/* The focus to PLACE: on the page already shown only the focus moves (rebuilding it on every key put the focus on
 * its first tile for a moment, which then faded out: a pale outline flashing on Phone at each move, and the work
 * of nine tiles per key); another page is built. */
static void go(struct menu *m, unsigned place)
{
	lv_obj_t *tile = NULL;
	if (m->grid && m->tiles_of == m->grid && place / PER_PAGE * PER_PAGE == m->tiles_first)
		tile = lv_obj_get_child(m->grid, (int32_t)(place - m->tiles_first));
	if (!tile) { m->at = place; show(m); return; }
	lv_group_focus_obj(tile);                    /* its FOCUSED event sets m->at */
	m->at = place;
	softkeys(m); page_refresh_softkeys();
}
static bool key(page_t *p, int code)
{
	struct menu *m = p->ctx;
	bool arrow = code == K_UP || code == K_DOWN || code == K_LEFT || code == K_RIGHT;
	if (m->moving) {
		if (code == K_OK) move_end(m, true);
		else if (code == K_BACK || code == K_SOFT_RIGHT) move_end(m, false);
		else if (arrow && !m->as_list) carry(m, towards(m, m->at, code), code);
		else if (code == K_UP && m->at) carry(m, m->at - 1, code);
		else if (code == K_DOWN && m->at + 1 < m->count) carry(m, m->at + 1, code);
		return true;                                           /* nothing else happens while an app is carried */
	}
	if (code >= K_1 && code <= K_1 + 8) {
		unsigned place = (m->as_list ? 0 : m->at / PER_PAGE * PER_PAGE) + (unsigned)(code - K_1);
		unsigned last = m->as_list ? m->count : LV_MIN(m->count, (m->at / PER_PAGE + 1) * PER_PAGE);
		if (place < last) { motion_select(); go(m, place); }
		return true;
	}
	if (!arrow || m->as_list) return false;                    /* a list moves by itself */
	unsigned to = towards(m, m->at, code);
	if (to != m->at) { moves(m, to, code); go(m, to); }
	return true;
}

/* ---- Options ---- */
static void option_move(void *user)
{
	struct menu *m = menu; (void)user; if (!m) return;
	memcpy(m->before, m->order, sizeof m->before); m->came_from = m->at; m->moving = true;
	show(m);
}
static void option_hide(void *user)
{
	struct menu *m = menu; (void)user; if (!m || m->at >= m->count || m->n_hidden >= MENU_MAX) return;
	struct menu was = *m;
	m->hidden[m->n_hidden++] = m->order[m->at];
	memmove(m->order + m->at, m->order + m->at + 1, m->count - m->at - 1); m->count--;
	if (!save(m)) { unsigned at = m->at; *m = was; m->at = at; return; }
	show(m); shell_toast("Hidden");
}
static void option_layout(void *user)
{
	struct menu *m = menu; (void)user; if (!m) return;
	m->as_list = !m->as_list;
	if (!save(m)) { m->as_list = !m->as_list; return; }
	build(m);
}
static void reset_confirmed(void *user)
{
	struct menu *m = menu; (void)user; if (!m) return;
	if (!settings_write_text("menu", "")) return;
	load(m); m->at = 0; build(m);
}
static void option_reset(void *user) { (void)user; page_confirm("Reset the Menu?", "Order and hidden apps", "Reset", reset_confirmed, NULL); }
static void hidden_shown(lv_event_t *e);
static void hidden_open(void *user)
{
	struct menu *m = menu; (void)user; if (!m) return;
	page_t *p = page_push("Hidden apps"); if (!p) return;
	lv_obj_t *list = page_list(p);
	for (unsigned i = 0; i < m->n_hidden; i++)
		list_item(p, list, apps_icon(m->hidden[i]), apps_name(m->hidden[i]), hidden_shown, (void *)(uintptr_t)m->hidden[i]);
	page_set_softkeys(p, "", "Show", "Back");
}
static void hidden_shown(lv_event_t *e)
{
	struct menu *m = menu; if (!m || m->count >= MENU_MAX) return;
	unsigned app = (unsigned)(uintptr_t)lv_event_get_user_data(e), at = 0;
	while (at < m->n_hidden && m->hidden[at] != app) at++;
	if (at == m->n_hidden) return;
	struct menu was = *m;
	memmove(m->hidden + at, m->hidden + at + 1, m->n_hidden - at - 1); m->n_hidden--;
	m->order[m->count++] = (unsigned char)app;                   /* it comes back at the end */
	if (!save(m)) { *m = was; return; }
	page_pop();                                                  /* the list as it is now, or the Menu when none is left */
	if (m->n_hidden) hidden_open(NULL);
}
static void options(page_t *p)
{
	struct menu *m = p->ctx;
	struct page_option items[5]; unsigned n = 0;
	if (m->count > 1) items[n++] = (struct page_option){LV_SYMBOL_SHUFFLE, "Move", option_move};
	if (m->at < m->count && m->order[m->at] != settings_app()) items[n++] = (struct page_option){LV_SYMBOL_EYE_CLOSE, "Hide", option_hide};
	if (m->n_hidden) items[n++] = (struct page_option){LV_SYMBOL_EYE_OPEN, "Hidden apps", hidden_open};
	items[n++] = (struct page_option){LV_SYMBOL_LIST, m->as_list ? "Grid view" : "List view", option_layout};
	if (customized(m)) items[n++] = (struct page_option){LV_SYMBOL_REFRESH, "Reset", option_reset};
	page_options(items, n, NULL);
}

/* ---- the page ---- */
static void shown(page_t *p)
{
	struct menu *m = p->ctx;
	if (m->moving) return;
	if (m->minimal != minimal_mode()) { load(m); build(m); return; }   /* changed in Settings meanwhile */
	show(m);                                           /* an app shown again from Hidden apps is on its page */
}
static void destroyed(page_t *p) { if (menu == p->ctx) menu = NULL; free(p->ctx); }
void menu_open(void)
{
	struct menu *m = calloc(1, sizeof *m);
	if (!m) { shell_toast("Memory unavailable"); return; }
	page_t *p = page_push("Menu");
	if (!p) { free(m); return; }
	p->rises = true;
	m->page = p; p->ctx = m; menu = m;
	p->on_key = key; p->on_left = options; p->on_show = shown; p->on_destroy = destroyed;
	load(m); build(m);
}

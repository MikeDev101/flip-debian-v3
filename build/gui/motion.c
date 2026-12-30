/* Motion between two finished pictures of the main display. Nothing is drawn again: the picture on the panel when a
 * frame begins and the one LVGL draws in its place are combined, a step per beat, until the new one stands alone.
 *   a page:       a deeper one comes in from the right, the one under it (Back, End) from the left; a page that rises
 *                 (Menu, Notifications, Shortcuts) comes up over the page under it and goes down again;
 *                 End takes any page down to Home
 *   a page turn:  one part of a page changes sideways (the Menu's pages)
 *   a selection:  the highlight glides from the old row to the new, and the list scrolls smoothly under it
 * Keys act at once: whatever comes next starts from the picture shown. A full-screen page (camera, video) or an urgent
 * one (call, alert) is there at once, and so is everything after a dark display. */
#include "flipui.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { PAGE_MS = 200, RISE_MS = 240, SELECT_MS = 200, SELECT_LEAST_MS = 60 };
enum motion_kind { STILL, SIDE, RISE, SELECT };

struct place {                          /* where the selection stood in a drawn picture */
	lv_obj_t *focus, *area;         /* the focused control; what scrolls */
	lv_area_t at;
	int32_t scroll;
};
static struct {
	enum motion_kind kind;
	uint32_t *from, *shown;         /* the picture that goes; the one on the panel meanwhile. Pages are SCR_W wide */
	unsigned serial;                /* the page last drawn, how deep it was, and what kind of page */
	int depth;
	char title[sizeof ((page_t *)0)->title];
	bool plain, rises;
	bool back;
	int top, bottom;                /* the rows that move */
	long long start, asked;         /* start 0: the new picture is not drawn yet; asked: the last selection */
	int length;
	bool turn, turn_back, select, home;     /* wanted for the next frame */
	int turn_top, turn_bottom;
	struct place place;             /* in the picture last drawn */
	lv_area_t old, new, view;       /* a selection's way, both as the old picture stood; the area that scrolls */
	int32_t scrolled;
	int radius;
} m;

void motion_turn(lv_obj_t *part, bool back)
{
	lv_area_t at;
	lv_obj_get_coords(part, &at);
	m.turn = true; m.turn_back = back; m.turn_top = LV_MAX(at.y1, 0); m.turn_bottom = LV_MIN(at.y2 + 1, SCR_H);
}
void page_way_shown(lv_obj_t *part, int *way)
{
	if (*way) motion_turn(part, *way < 0);
	*way = 0;
}
void motion_select(void) { m.select = true; }
void motion_home(void) { m.home = true; }
void motion_stop(void) { m.kind = STILL; }
void motion_dark(void) { motion_stop(); m.serial = 0; m.turn = m.select = m.home = false; }
bool motion_running(void) { return m.kind != STILL; }

static struct place place_now(const page_t *page)
{
	struct place now = {.focus = lv_group_get_focused(page->group), .area = page->list ? page->list : page->root};
	if (now.focus) lv_obj_get_coords(now.focus, &now.at);
	now.scroll = lv_obj_get_scroll_y(now.area);
	return now;
}
/* The way of the selection from the picture last drawn to this one; false: nothing that can glide. */
static bool selection_way(const struct place *was, const struct place *now)
{
	if (!was->focus || !now->focus || was->area != now->area || !lv_obj_is_valid(was->focus)) return false;
	if (lv_obj_get_parent(was->focus) != lv_obj_get_parent(now->focus)) return false;
	m.scrolled = now->scroll - was->scroll;
	lv_obj_get_coords(now->area, &m.view);
	m.view.x1 = LV_MAX(m.view.x1, 0); m.view.x2 = LV_MIN(m.view.x2, SCR_W - 1);
	m.view.y1 = LV_MAX(m.view.y1, STATUS_H); m.view.y2 = LV_MIN(m.view.y2, SCR_H - SOFT_H - 1);
	if (abs(m.scrolled) > m.view.y2 - m.view.y1) return false;
	lv_area_t left;                         /* the old control must stand where the scroll took it: else the list is another */
	lv_obj_get_coords(was->focus, &left);
	if (left.y1 != was->at.y1 - m.scrolled || left.x1 != was->at.x1 || lv_area_get_height(&left) != lv_area_get_height(&was->at)) return false;
	m.old = was->at; m.new = now->at;
	m.new.y1 += m.scrolled; m.new.y2 += m.scrolled;
	m.radius = LV_MIN(lv_obj_get_style_radius(now->focus, LV_PART_MAIN), 16);
	return m.scrolled || was->focus != now->focus;
}

/* A frame begins: PANEL still holds the picture on the panel (or the finished one a motion was on its way to). */
void motion_frame(const uint32_t *panel, unsigned pitch)
{
	page_t *page = page_top();
	if (!page) return;
	size_t size = (size_t)pitch * 4 * SCR_H;
	bool plain = page->fullscreen || page->urgent;
	struct place now = place_now(page);
	enum motion_kind kind = STILL;
	int depth = page_depth();
	if (page->serial != m.serial) {
		/* a page that took the place of one of the same name is that page made anew (Files after a search digit) */
		bool same = depth == m.depth && !strcmp(page->title, m.title);
		if (m.serial && !plain && !m.plain && !same) {
			m.back = depth < m.depth;
			kind = (m.back ? m.rises || m.home : page->rises) ? RISE : SIDE;
			m.top = STATUS_H; m.bottom = SCR_H - SOFT_H; m.length = kind == RISE ? RISE_MS : PAGE_MS;
		} else motion_stop();
	} else if (m.turn) {
		kind = SIDE; m.back = m.turn_back; m.top = m.turn_top; m.bottom = m.turn_bottom; m.length = PAGE_MS;
	} else if (m.select && (m.kind == STILL || m.kind == SELECT)) {
		long long time = plat_now_ms();
		if (selection_way(&m.place, &now)) {    /* held: each step ends as the next comes, so the glide is steady */
			kind = SELECT; m.length = LV_CLAMP(SELECT_LEAST_MS, time - m.asked, SELECT_MS);
			m.asked = time;
		} else motion_stop();
	}
	if (kind != STILL) {
		if (!m.from) m.from = malloc(size);
		if (!m.shown) m.shown = malloc(size);
		if (m.from && m.shown) {
			/* a selection needs the old picture whole; the others go on from what is seen */
			memcpy(m.from, m.kind != STILL && m.start && kind != SELECT ? m.shown : panel, size);
			m.kind = kind; m.start = 0;
		} else motion_stop();
	}
	m.serial = page->serial; m.depth = depth; snprintf(m.title, sizeof m.title, "%s", page->title);
	m.plain = plain; m.rises = page->rises; m.place = now;
	m.turn = m.select = m.home = false;
}

/* how far a row DEEP rows inside a box of rounded corners begins from its side */
static int corner(int radius, int deep)
{
	if (deep >= radius) return 0;
	int up = radius - deep, in = 0;
	while (in < radius && (radius - in) * (radius - in) + up * up > radius * radius) in++;
	return in;
}
static void copy_span(uint32_t *out, const uint32_t *in, int x1, int x2)
{
	if (x2 >= x1) memcpy(out + x1, in + x1, (size_t)(x2 - x1 + 1) * 4);
}
/* The inside of BOX (its border left out) that lies between X1 and X2, on row Y */
static void copy_inside(uint32_t *out, const uint32_t *in, const lv_area_t *box, int y, int x1, int x2)
{
	if (y <= box->y1 || y >= box->y2) return;
	int side = corner(m.radius, LV_MIN(y - box->y1, box->y2 - y));
	side += side ? 2 : 1;                   /* the soft edge of a rounded border is wider */
	copy_span(out, in, LV_MAX(x1, box->x1 + side), LV_MIN(x2, box->x2 - side));
}
static int between(int a, int b, int part) { return a + (b - a) * part / 1024; }
/* The rows scroll by, all but one unselected; over them the highlight, holding what the rows look like selected.
 * Heights are the old picture's: row C of it is row C - scrolled of the new one. */
static void selection_step(const uint32_t *now, unsigned pitch, int part)
{
	lv_area_t box = {LV_MAX(between(m.old.x1, m.new.x1, part), 0), between(m.old.y1, m.new.y1, part),
	                 LV_MIN(between(m.old.x2, m.new.x2, part), SCR_W - 1), between(m.old.y2, m.new.y2, part)};
	lv_area_t new_x = m.new;
	new_x.x1 = LV_MAX(new_x.x1, 0); new_x.x2 = LV_MIN(new_x.x2, SCR_W - 1);
	int top = m.new.y1 - m.scrolled, middle = top + lv_area_get_height(&m.new) / 2;     /* the selected look's colours */
	const uint32_t *edge = now + LV_CLAMP(0, top, SCR_H - 1) * pitch, *inside = now + LV_CLAMP(0, middle, SCR_H - 1) * pitch;
	uint32_t border = edge[(new_x.x1 + new_x.x2) / 2], fill = inside[LV_MIN(new_x.x1 + 3, new_x.x2)];
	for (int y = m.view.y1; y <= m.view.y2; y++) {
		int c = y + m.scrolled * part / 1024, moved = c - m.scrolled;
		bool in_old = c >= m.view.y1 && c <= m.view.y2, in_new = moved >= m.view.y1 && moved <= m.view.y2;
		const uint32_t *old = m.from + LV_CLAMP(0, c, SCR_H - 1) * pitch, *new = now + LV_CLAMP(0, moved, SCR_H - 1) * pitch;
		uint32_t *out = m.shown + y * pitch;
		copy_span(out, in_new || !in_old ? new : old, m.view.x1, m.view.x2);
		if (in_old && c >= m.new.y1 && c <= m.new.y2) copy_span(out, old, new_x.x1, new_x.x2);
		if (c < box.y1 || c > box.y2) continue;
		int side = corner(m.radius, LV_MIN(c - box.y1, box.y2 - c)), x1 = box.x1 + side, x2 = box.x2 - side;
		bool line = c == box.y1 || c == box.y2;
		for (int x = x1; x <= x2; x++) out[x] = line || x == x1 || x == x2 ? border : fill;
		if (line) continue;
		if (in_old) copy_inside(out, old, &m.old, c, x1 + 1, x2 - 1);
		if (in_new) copy_inside(out, new, &m.new, c, x1 + 1, x2 - 1);
	}
}

/* The picture to show on the way to NOW; NULL: NOW itself, the motion is over (or there is none). */
const uint32_t *motion_picture(const uint32_t *now, unsigned pitch)
{
	if (m.kind == STILL) return NULL;
	long long time = plat_now_ms();
	if (!m.start) m.start = time - LV_DEF_REFR_PERIOD;      /* the first picture has already moved */
	int left = m.length - (int)(time - m.start);
	if (left <= 0) { motion_stop(); return NULL; }
	left = left * 1024 / m.length;
	/* fast at first, then slower; a held key's steps at one speed, or the glide would throb */
	int part = 1024 - (m.kind == SELECT && m.length < SELECT_MS ? left : left * left / 1024);
	memcpy(m.shown, now, (size_t)pitch * 4 * SCR_H);
	if (m.kind == SELECT) { selection_step(now, pitch, part); return m.shown; }
	int high = m.bottom - m.top, in = SCR_W * part / 1024, up = high * (m.back ? 1024 - part : part) / 1024;
	const uint32_t *under = m.back ? now : m.from, *over = m.back ? m.from : now;
	for (int y = m.top; y < m.bottom; y++) {
		const uint32_t *old = m.from + y * pitch, *new = now + y * pitch;
		uint32_t *out = m.shown + y * pitch;
		if (m.kind == RISE) {
			memcpy(out, y < m.bottom - up ? under + y * pitch : over + (y - (high - up)) * pitch, SCR_W * 4);
			continue;
		}
		memcpy(m.back ? out + in : out, m.back ? old : old + in, (size_t)(SCR_W - in) * 4);
		memcpy(m.back ? out : out + SCR_W - in, m.back ? new + SCR_W - in : new, (size_t)in * 4);
	}
	return m.shown;
}

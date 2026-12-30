/* A page change slides: forward from the right, back from the left, the bars still; an interrupted one goes on from
 * the picture shown; none for full-screen or urgent pages or after a dark display; no timer is left behind.
 * Real ARM GUI objects, fake framebuffers (tools/ui-slide-test.sh). */
#include "flipui.h"
#include <assert.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

enum { LINE = 1024, FRAME = LINE * SCR_H };
static unsigned char now[FRAME], before[FRAME], shown[64][FRAME];

static void settle(unsigned ms)
{
	for (long long end = plat_now_ms() + ms; plat_now_ms() < end; usleep(2000)) { plat_draw_lit(); lv_timer_handler(); }
}
static void panel(unsigned char *out)
{
	int fd = open(getenv("FLIPUI_FAKEFB"), O_RDONLY);
	assert(fd >= 0 && pread(fd, out, FRAME, 0) == FRAME);
	close(fd);
}
static unsigned pictures(void)           /* read and forget the slide's pictures so far */
{
	int fd = open(getenv("FLIPUI_SLIDES"), O_RDWR | O_CREAT, 0600);
	unsigned n = 0;
	assert(fd >= 0);
	while (n < 64 && read(fd, shown[n], FRAME) == FRAME) n++;
	assert(!ftruncate(fd, 0));
	close(fd);
	return n;
}
static bool rows_same(const unsigned char *a, const unsigned char *b, int from, int to)
{
	for (int y = from; y < to; y++) if (memcmp(a + y * LINE, b + y * LINE, SCR_W * 4)) return false;
	return true;
}
/* how far the new page is in: every row between the bars is old and new side by side; -1: neither fits */
static int in_by(const unsigned char *picture, const unsigned char *old, const unsigned char *new, bool back)
{
	for (int in = 1; in <= SCR_W; in++) {
		bool fits = true;
		for (int y = STATUS_H; fits && y < SCR_H - SOFT_H; y++) {
			const unsigned char *p = picture + y * LINE, *o = old + y * LINE, *n = new + y * LINE;
			size_t moved = (size_t)in * 4, rest = (size_t)(SCR_W - in) * 4;
			fits = back ? !memcmp(p, n + rest, moved) && !memcmp(p + moved, o, rest)
			            : !memcmp(p, o + moved, rest) && !memcmp(p + rest, n, moved);
		}
		if (fits) return in;
	}
	return -1;
}
static void slid(bool back)
{
	panel(now);
	unsigned n = pictures();
	int last = 0;
	assert(n >= 3);
	for (unsigned i = 0; i < n; i++) {
		assert(rows_same(shown[i], now, 0, STATUS_H) && rows_same(shown[i], now, SCR_H - SOFT_H, SCR_H));
		int in = in_by(shown[i], before, now, back);
		if (in < last || in < 1) fprintf(stderr, "picture %u of %u: %d in, after %d\n", i, n, in, last);
		assert(in > 0 && in >= last);
		last = in;
	}
	printf("%s: %u pictures, the last %d of %d in\n", back ? "back" : "forward", n, last, SCR_W);
	memcpy(before, now, FRAME);
}
static void slid_from_panel(void) { panel(before); assert(pictures() >= 3); }
/* The rising page covers the one under it, which stands still: how many of its rows show */
static int risen(const unsigned char *picture, const unsigned char *under, const unsigned char *over)
{
	for (int up = 0; up <= SCR_H - SOFT_H - STATUS_H; up++) {
		bool fits = rows_same(picture, under, STATUS_H, SCR_H - SOFT_H - up);
		for (int row = 0; fits && row < up; row++)
			fits = !memcmp(picture + (SCR_H - SOFT_H - up + row) * LINE, over + (STATUS_H + row) * LINE, SCR_W * 4);
		if (fits) return up;
	}
	return -1;
}
static void rose(bool back)
{
	panel(now);
	unsigned n = pictures();
	assert(n >= 3);
	for (unsigned i = 0, last = back ? SCR_H : 0; i < n; i++) {
		int up = back ? risen(shown[i], now, before) : risen(shown[i], before, now);
		assert(up >= 0 && (back ? (unsigned)up <= last : (unsigned)up >= last));
		last = (unsigned)up;
	}
	printf("%s: %u pictures\n", back ? "down" : "up", n);
	memcpy(before, now, FRAME);
}
/* The highlight's first row in a picture, one box of ROW rows in a column that holds no text; -1: none, or broken */
enum { ROW = 44, COLUMN = SCR_W - 12 };
static int highlight(const unsigned char *picture)
{
	int first = -1, rows = 0;
	for (int y = STATUS_H + 23; y < SCR_H - SOFT_H; y++) {
		if (picture[y * LINE + COLUMN * 4] > 0x40) continue;            /* light: not selected */
		if (first < 0) first = y;
		if (y != first + rows++) return -1;
	}
	return rows >= ROW - 2 && rows <= ROW ? first : -1;
}
static void glided(page_t *p, int steps, unsigned each, bool scrolls)
{
	panel(before);
	int start = highlight(before), last = start;
	for (int i = 0; i < abs(steps); i++) {
		motion_select();
		if (steps > 0) lv_group_focus_next(p->group); else lv_group_focus_prev(p->group);
		lv_obj_scroll_to_view(lv_group_get_focused(p->group), LV_ANIM_OFF);
		settle(each);
	}
	settle(300);
	panel(now);
	unsigned n = pictures();
	int end = highlight(now);
	assert(n >= 3 && start >= 0 && end >= 0);
	for (unsigned i = 0; i < n; i++) {
		int at = highlight(shown[i]);
		if (at < 0 || (steps > 0 ? at < last - 1 : at > last + 1)) fprintf(stderr, "picture %u of %u: highlight at %d after %d\n", i, n, at, last);
		assert(at >= 0 && (steps > 0 ? at >= last - 1 : at <= last + 1));       /* 1: a drawn border */
		last = at;
	}
	assert(abs(last - end) <= 8);           /* one beat from the end */
	assert(scrolls || abs(end - start) == abs(steps) * ROW);
	printf("selection by %d%s: %u pictures, %d to %d\n", steps, scrolls ? ", scrolling" : "", n, start, end);
}
static page_t *page(const char *title, bool urgent)
{
	page_t *p = urgent ? page_push_urgent(title) : page_push(title);
	assert(p);
	for (int i = 0; i < 6; i++) {
		char text[24];
		snprintf(text, sizeof text, "%s %d", title, i * 7);
		page_label(p->root, text, &flip_font_roboto_14);
	}
	return p;
}
static unsigned timers(void)
{
	unsigned n = 0;
	for (lv_timer_t *t = lv_timer_get_next(NULL); t; t = lv_timer_get_next(t)) n++;
	return n;
}

int main(void)
{
	assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK") && getenv("FLIPUI_SLIDES"));
	plat_init();
	shell_init();
	apps_start();
	page("First", false);
	settle(600);
	pictures(); panel(before);
	unsigned idle = timers();

	page("Second", false); settle(400); slid(false);
	assert(timers() == idle);
	page_pop(); settle(400); slid(true);

	/* a list that changes places with another in one go (pop, then push) still goes forward */
	page_pop(); page("Third", false); settle(400); slid(false);

	/* the same page made anew stays; two left and the lower one made anew is a way back */
	page_pop(); page("Third", false); settle(400); assert(!pictures());
	page("Upper", false); settle(400); slid(false);
	page_pop(); page_pop(); page("Third", false); settle(400); slid(true);

	/* another folder's rows in the same page */
	page_t *folder = page("Folder", false); settle(400); slid(false);
	int way = 1;
	page_way_shown(folder->root, &way); lv_obj_clean(folder->root); page_label(folder->root, "Deeper", NULL);
	settle(400); assert(!way && pictures() >= 3);
	page_way_shown(folder->root, &way); page_label(folder->root, "More", NULL); settle(400); assert(!pictures());
	page_pop(); settle(400); slid_from_panel();

	/* a second change halfway: from the picture on the panel, no jump */
	page("Fourth", false); settle(60);
	unsigned n = pictures();
	assert(n >= 1);
	memcpy(before, shown[n - 1], FRAME);
	page("Fifth", false); settle(400); slid(false);

	page_set_fullscreen(page("Camera", false), true); settle(400); assert(!pictures());
	page_pop(); settle(400); assert(!pictures());
	page("Call", true); settle(400); assert(!pictures());
	page_pop(); settle(400); assert(!pictures());

	/* a page that rises, and goes down again */
	page("Rising", false)->rises = true; settle(400); rose(false);
	page_pop(); settle(400); rose(true);

	/* End: from two pages deep, down; the next Back is sideways again */
	page("Deep", false); settle(400); slid(false);
	page("Deeper", false); settle(400); slid(false);
	motion_home(); page_pop(); page_pop(); settle(400); rose(true);
	page("Again", false); settle(400); slid(false);
	page_pop(); settle(400); slid(true);

	/* a list: one row, back, several quickly, and past its lower edge */
	page_t *rows = page_push("Rows");
	assert(rows);
	lv_obj_t *list = page_list(rows);
	for (int i = 0; i < 12; i++) list_item(rows, list, "", "Row", NULL, NULL);
	page_refresh_softkeys(); settle(400); pictures();
	glided(rows, 1, 0, false); glided(rows, -1, 0, false); glided(rows, 3, 140, false); glided(rows, 5, 140, true); glided(rows, -7, 140, true);
	page_pop(); settle(400); pictures(); panel(before);

	/* dark in the middle: it ends, and the page under it is there at once when lit */
	page("Sixth", false); settle(40); plat_backlight(false); settle(40);
	assert(timers() == idle);
	pictures(); page_pop(); plat_backlight(true); settle(400); assert(!pictures());
	panel(now); assert(rows_same(now, before, STATUS_H, SCR_H));

	shell_shutdown();
	plat_shutdown();
	puts("Pages slide the right way, whole, and only where they should: OK");
}

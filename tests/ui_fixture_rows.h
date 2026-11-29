/* For the device fixtures: a row is chosen by what it says, never by its place in a list. A place breaks the day a
 * row is added above it ("Send message" and "Share" came before "Edit" in a contact's Options and two
 * fixtures that pressed OK on the first row stopped working, unnoticed). Include after the interface's sources. */
#ifndef FLIP_UI_FIXTURE_ROWS_H
#define FLIP_UI_FIXTURE_ROWS_H
#include <string.h>

/* The words of the focused row of PAGE: its last label (a list row is a symbol, then its text). */
static const char *fixture_focused_text(page_t *page)
{
	lv_obj_t *row = lv_group_get_focused(page->group);
	const char *text = "";
	for (uint32_t i = 0; row && i < lv_obj_get_child_count(row); i++) {
		lv_obj_t *child = lv_obj_get_child(row, (int32_t)i);
		if (lv_obj_check_type(child, &lv_label_class)) text = lv_label_get_text(child);
	}
	return text;
}
/* Move down the top page (DOWN presses the fixture's Down key) until the focused row says WORDS. False: no such row. */
static bool fixture_focus_row(const char *words, void (*down)(void))
{
	for (int rows = 0; rows < 24 && strcmp(fixture_focused_text(page_top()), words); rows++) down();
	return !strcmp(fixture_focused_text(page_top()), words);
}
#endif

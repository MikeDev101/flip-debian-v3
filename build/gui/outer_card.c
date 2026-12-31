/* Outer display (128x128, lid closed): its layouts, one implementation.
 *   outer_clock()  idle: time large, date, counters, battery
 *   outer_playing() music: the time and battery above, the cover, title and artist, which scroll when long
 *   outer_view()   an empty surface for a picture (the camera), with one short line over it
 *   outer_volume() the volume of what plays, over the foot of the first two for 3 s after a volume key
 *   outer_card()   something is happening (call, alert, message, alarm): what it is, large; a short second
 *                  line; the time small at the top. No battery line: the event has the space.
 * Callers pass text only (docs/ui/STANDARD.md, components). */
#include "flipui.h"
#include <stdio.h>
#include <string.h>

static lv_obj_t *clock_box, *clock_time, *clock_ampm, *clock_date, *clock_counters, *clock_battery;
static lv_obj_t *card_box, *card_time, *card_glyph, *card_title, *card_subtitle;
static lv_obj_t *play_box, *play_time, *play_battery, *play_art, *play_title, *play_by, *play_marks; static char play_picture[512];
static lv_obj_t *view_box, *view_says;
static lv_obj_t *volume_box, *volume_glyph, *volume_number, *volume_bar; static lv_timer_t *volume_timer;
#define COVER 64

static lv_obj_t *text(lv_obj_t *parent, const lv_font_t *font, lv_color_t color)
{
	lv_obj_t *label = lv_label_create(parent);
	lv_obj_set_style_text_font(label, font, 0); lv_obj_set_style_text_color(label, color, 0);
	lv_obj_set_style_text_align(label, LV_TEXT_ALIGN_CENTER, 0);
	return label;
}
static lv_obj_t *column(lv_obj_t *screen)
{
	lv_obj_t *box = lv_obj_create(screen); lv_obj_remove_style_all(box);
	lv_obj_set_size(box, OUT_W, OUT_H); lv_obj_set_flex_flow(box, LV_FLEX_FLOW_COLUMN);
	lv_obj_set_flex_align(box, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	lv_obj_set_style_pad_row(box, 4, 0); lv_obj_remove_flag(box, LV_OBJ_FLAG_SCROLLABLE);
	return box;
}
static lv_obj_t *spread(lv_obj_t *parent)     /* a line with something at each end */
{
	lv_obj_t *row = lv_obj_create(parent); lv_obj_remove_style_all(row);
	lv_obj_set_size(row, lv_pct(100), LV_SIZE_CONTENT); lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
	lv_obj_set_flex_align(row, LV_FLEX_ALIGN_SPACE_BETWEEN, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	return row;
}
static bool build(void)
{
	lv_display_t *display = plat_outer_display(); if (!display) return false;
	if (clock_box) return true;
	lv_obj_t *screen = lv_display_get_screen_active(display);
	lv_obj_set_style_bg_color(screen, lv_color_black(), 0); lv_obj_set_style_bg_opa(screen, LV_OPA_COVER, 0);
	lv_obj_remove_flag(screen, LV_OBJ_FLAG_SCROLLABLE);
	lv_color_t white = lv_color_white(), accent = lv_color_hex(FLIP_ACCENT_HEX), muted = lv_color_hex(0xaeb6c2);

	clock_box = column(screen);
	lv_obj_t *row = lv_obj_create(clock_box); lv_obj_remove_style_all(row);
	lv_obj_set_size(row, LV_SIZE_CONTENT, LV_SIZE_CONTENT); lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
	lv_obj_set_flex_align(row, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_END, LV_FLEX_ALIGN_CENTER);
	lv_obj_set_style_pad_column(row, 3, 0);
	clock_time = text(row, &lv_font_montserrat_28, white);
	clock_ampm = text(row, &lv_font_montserrat_12, white); lv_obj_set_style_pad_bottom(clock_ampm, 4, 0);
	clock_date = text(clock_box, &lv_font_montserrat_14, accent);
	clock_counters = text(clock_box, &lv_font_montserrat_12, accent);
	clock_battery = text(clock_box, &lv_font_montserrat_14, lv_color_hex(0x7ee787));

	card_box = column(screen); lv_obj_set_style_pad_hor(card_box, 6, 0);
	card_time = text(card_box, &lv_font_montserrat_12, muted);
	card_glyph = text(card_box, &lv_font_montserrat_20, accent);
	card_title = text(card_box, &lv_font_montserrat_16, white);
	lv_obj_set_width(card_title, OUT_W - 12); lv_label_set_long_mode(card_title, LV_LABEL_LONG_DOT);
	lv_obj_set_style_max_height(card_title,2*lv_font_montserrat_16.line_height,0);
	card_subtitle = text(card_box, &lv_font_montserrat_12, accent);
	lv_obj_set_width(card_subtitle, OUT_W - 12); lv_label_set_long_mode(card_subtitle, LV_LABEL_LONG_DOT);
	lv_obj_set_style_max_height(card_subtitle,2*lv_font_montserrat_12.line_height,0);

	play_box = column(screen); lv_obj_set_style_pad_row(play_box, 2, 0); lv_obj_set_style_pad_hor(play_box, 4, 0);
	row = spread(play_box);
	play_time = text(row, &lv_font_montserrat_12, white);
	play_battery = text(row, &lv_font_montserrat_12, lv_color_hex(0x7ee787));
	play_title = text(play_box, &lv_font_montserrat_14, white); play_by = text(play_box, &lv_font_montserrat_12, accent);
	for (unsigned i = 0; i < 2; i++) {
		lv_obj_t *label = i ? play_by : play_title;
		lv_obj_set_width(label, lv_pct(100)); lv_label_set_long_mode(label, LV_LABEL_LONG_SCROLL_CIRCULAR);
	}
	play_marks = text(play_box, &lv_font_montserrat_14, accent); lv_obj_add_flag(play_marks, LV_OBJ_FLAG_IGNORE_LAYOUT);
	lv_obj_align(play_marks, LV_ALIGN_LEFT_MID, 2, -8);           /* beside the cover */

	volume_box = column(screen); lv_obj_set_size(volume_box, OUT_W, 42); lv_obj_align(volume_box, LV_ALIGN_BOTTOM_MID, 0, 0);   /* title and artist */
	lv_obj_set_style_bg_color(volume_box, lv_color_black(), 0); lv_obj_set_style_bg_opa(volume_box, LV_OPA_COVER, 0);
	lv_obj_set_style_pad_hor(volume_box, 4, 0); lv_obj_add_flag(volume_box, LV_OBJ_FLAG_HIDDEN);
	row = spread(volume_box);
	volume_glyph = text(row, &lv_font_montserrat_14, accent); volume_number = text(row, &lv_font_montserrat_14, white);
	volume_bar = lv_obj_create(volume_box); lv_obj_remove_style_all(volume_bar);
	lv_obj_set_size(volume_bar, lv_pct(100), 12); lv_obj_set_style_text_color(volume_bar, accent, 0);

	view_box = lv_obj_create(screen); lv_obj_remove_style_all(view_box); lv_obj_set_size(view_box, OUT_W, OUT_H);
	lv_obj_remove_flag(view_box, LV_OBJ_FLAG_SCROLLABLE);
	view_says = text(screen, &lv_font_montserrat_12, white); lv_obj_align(view_says, LV_ALIGN_BOTTOM_MID, 0, -6);
	lv_obj_set_style_bg_color(view_says, lv_color_black(), 0); lv_obj_set_style_bg_opa(view_says, LV_OPA_70, 0);
	lv_obj_set_style_radius(view_says, 4, 0); lv_obj_set_style_pad_hor(view_says, 6, 0); lv_obj_set_style_pad_ver(view_says, 3, 0);
	lv_obj_add_flag(view_says, LV_OBJ_FLAG_HIDDEN);
	return true;
}
static bool show(lv_obj_t *const *layout)
{
	if (!build()) return false;
	lv_obj_t *const all[] = {clock_box, card_box, play_box, view_box};
	for (unsigned i = 0; i < sizeof all / sizeof *all; i++)
		if (all[i] == *layout) lv_obj_remove_flag(all[i], LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(all[i], LV_OBJ_FLAG_HIDDEN);
	if (*layout != view_box) lv_obj_add_flag(view_says, LV_OBJ_FLAG_HIDDEN);
	if (*layout == card_box || *layout == view_box) lv_obj_add_flag(volume_box, LV_OBJ_FLAG_HIDDEN);
	if (*layout != play_box && play_art) { lv_obj_delete(play_art); play_art = NULL; }
	return true;
}
static void line(lv_obj_t *label, const char *value)
{
	/* A dotted label measures the height it already has, so a second line never came: wrap, lay out, then dot. */
	bool dotted = lv_label_get_long_mode(label) == LV_LABEL_LONG_DOT;
	if (dotted) lv_label_set_long_mode(label, LV_LABEL_LONG_WRAP);
	lv_label_set_text(label, value ? value : "");
	if (dotted) { lv_obj_update_layout(label); lv_label_set_long_mode(label, LV_LABEL_LONG_DOT); }
	if (value && value[0]) lv_obj_remove_flag(label, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(label, LV_OBJ_FLAG_HIDDEN);
}
void outer_clock(const char *time, const char *ampm, const char *date, const char *counters, const char *battery)
{
	if (!show(&clock_box)) return;
	lv_label_set_text(clock_time, time ? time : ""); line(clock_ampm, ampm);
	line(clock_date, date); line(clock_counters, counters); line(clock_battery, battery);
}
void outer_card(const char *glyph, const char *title, const char *subtitle, const char *time)
{
	if (!show(&card_box)) return;
	line(card_time, time); line(card_glyph, glyph); line(card_title, title); line(card_subtitle, subtitle);
}
static void same_or(lv_obj_t *label, const char *value) { if (strcmp(lv_label_get_text(label), value)) lv_label_set_text(label, value); }     /* or its scrolling begins again */
void outer_playing(const char *title, const char *by, const char *picture, const char *time, const char *battery, const char *marks)
{
	if (!show(&play_box)) return;
	same_or(play_marks, marks);
	same_or(play_time, time); same_or(play_battery, battery); same_or(play_title, title); same_or(play_by, by);
	if (!play_art || strcmp(play_picture, picture ? picture : "")) {
		if (play_art) lv_obj_delete(play_art);
		play_art = inline_picture(play_box, picture, COVER, LV_SYMBOL_AUDIO, &lv_font_montserrat_28);
		snprintf(play_picture, sizeof play_picture, "%s", picture ? picture : "");
		if (play_art) lv_obj_move_to_index(play_art, 1);
	}
	lv_obj_update_layout(play_box);
	inline_photos_load(NULL);
}
static void volume_gone(lv_timer_t *timer) { (void)timer; volume_timer = NULL; lv_obj_add_flag(volume_box, LV_OBJ_FLAG_HIDDEN); }
bool outer_volume_shown(void) { return volume_box && !lv_obj_has_flag(volume_box, LV_OBJ_FLAG_HIDDEN); }
void outer_volume(int level, int levels)
{
	if (!build()) return;
	lv_label_set_text(volume_glyph, level ? LV_SYMBOL_VOLUME_MAX : LV_SYMBOL_MUTE); lv_label_set_text_fmt(volume_number, "%d", level);
	page_level_bar(volume_bar, level, levels);
	lv_obj_remove_flag(volume_box, LV_OBJ_FLAG_HIDDEN); lv_obj_move_foreground(volume_box);
	timer_once(&volume_timer, 3000, volume_gone, NULL);
}
lv_obj_t *outer_view(void) { return show(&view_box) ? view_box : NULL; }
void outer_view_say(const char *text)
{
	if (view_says) { line(view_says, text); lv_obj_move_foreground(view_says); }
}

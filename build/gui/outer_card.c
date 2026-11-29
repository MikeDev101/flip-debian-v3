/* Outer display (128x128, lid closed): two layouts, one implementation.
 *   outer_clock()  idle: time large, date, counters, battery
 *   outer_card()   something is happening (call, alert, message, alarm): what it is, large; a short second
 *                  line; the time small at the top. No battery line: the event has the space.
 * Callers pass text only (docs/ui/STANDARD.md, components). */
#include "flipui.h"
#include <string.h>

static lv_obj_t *clock_box, *clock_time, *clock_ampm, *clock_date, *clock_counters, *clock_battery;
static lv_obj_t *card_box, *card_time, *card_glyph, *card_title, *card_subtitle;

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
static bool build(void)
{
	lv_display_t *display = plat_outer_display(); if (!display) return false;
	if (clock_box) return true;
	lv_obj_t *screen = lv_display_get_screen_active(display);
	lv_obj_set_style_bg_color(screen, lv_color_black(), 0); lv_obj_set_style_bg_opa(screen, LV_OPA_COVER, 0);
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
	if (!build()) return;
	lv_obj_add_flag(card_box, LV_OBJ_FLAG_HIDDEN); lv_obj_remove_flag(clock_box, LV_OBJ_FLAG_HIDDEN);
	lv_label_set_text(clock_time, time ? time : ""); line(clock_ampm, ampm);
	line(clock_date, date); line(clock_counters, counters); line(clock_battery, battery);
}
void outer_card(const char *glyph, const char *title, const char *subtitle, const char *time)
{
	if (!build()) return;
	lv_obj_add_flag(clock_box, LV_OBJ_FLAG_HIDDEN); lv_obj_remove_flag(card_box, LV_OBJ_FLAG_HIDDEN);
	line(card_time, time); line(card_glyph, glyph); line(card_title, title); line(card_subtitle, subtitle);
}

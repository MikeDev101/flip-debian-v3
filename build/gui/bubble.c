/* Conversation bubble: one message in a thread. Sent on the right, received on the left, 8 px apart,
 * hugging its text (at most 82 % of the width, the whole text as stock Messages; Down/Up read through one
 * taller than the screen), time small at the bottom right, focus as an
 * accent outline that never moves or resizes the bubble. Callers pass direction, text and time.
 * A conversation list scrolls freely (bubbles differ in height). docs/ui/STANDARD.md C1, C3, C10. */
#include "flipui.h"
#include <stdio.h>
#include <string.h>

#define BUBBLE_SHARE 82      /* percent of the list width */
#define BUBBLE_MIN 94

static lv_style_t bubble_in_style, bubble_out_style, bubble_stamp_style;
static bool bubble_styles_ready;

void bubble_theme(void)
{
	bool report = bubble_styles_ready;
	if (!bubble_styles_ready) {
		lv_style_init(&bubble_in_style);
		lv_style_init(&bubble_out_style);
		lv_style_init(&bubble_stamp_style);
		bubble_styles_ready = true;
	}
	bool dark = shell_dark_mode();
	lv_color_t ink = lv_color_hex(dark ? 0xf2f4f7 : 0x18202a);
	lv_style_set_bg_color(&bubble_in_style, lv_color_hex(dark ? 0x161b23 : 0xe9eef5));
	lv_style_set_text_color(&bubble_in_style, ink);
	lv_style_set_bg_color(&bubble_out_style, lv_color_hex(dark ? 0x263447 : 0xdfeaff));
	lv_style_set_text_color(&bubble_out_style, ink);
	lv_style_set_text_color(&bubble_stamp_style, lv_color_hex(dark ? 0xaeb9c9 : 0x566478));
	if (report) {
		lv_obj_report_style_change(&bubble_in_style);
		lv_obj_report_style_change(&bubble_out_style);
		lv_obj_report_style_change(&bubble_stamp_style);
	}
}

static void place(lv_obj_t *bubble, lv_obj_t *list, int width, bool outgoing)
{
	int available = lv_obj_get_content_width(list), limit = available * BUBBLE_SHARE / 100;
	if (width < BUBBLE_MIN) width = BUBBLE_MIN;
	if (width > limit) width = limit;
	lv_obj_set_width(bubble, width); lv_obj_set_style_translate_x(bubble, outgoing ? available - width : 0, 0);
}
lv_obj_t *bubble_add(page_t *page, lv_obj_t *list, bool outgoing, const char *text, const char *time, lv_event_cb_t clicked, void *user)
{
	if (!bubble_styles_ready) bubble_theme();
	lv_obj_t *bubble = list_item(page, list, NULL, text, clicked, user);
	/* A conversation: bubbles 8 px apart and 8 px from the panel's sides. */
	lv_obj_set_style_pad_row(list, 8, 0);lv_obj_set_style_pad_bottom(list,4,0);lv_obj_set_style_pad_hor(page->root,8,0);
	lv_obj_add_flag(list,LV_OBJ_FLAG_USER_1);
	const lv_style_t *tone = outgoing ? &bubble_out_style : &bubble_in_style;
	static const lv_state_t states[] = {0, LV_STATE_FOCUSED, LV_STATE_FOCUS_KEY};
	for (unsigned i = 0; i < 3; i++) {
		lv_obj_add_style(bubble, tone, states[i]);
		lv_obj_set_style_radius(bubble, 8, states[i]);
		lv_obj_set_style_border_opa(bubble, i ? LV_OPA_COVER : LV_OPA_TRANSP, states[i]);
		lv_obj_set_style_border_color(bubble, lv_color_hex(FLIP_ACCENT_HEX), states[i]);
	}
	lv_obj_set_style_bg_opa(bubble, LV_OPA_COVER, 0);
	lv_obj_set_style_border_side(bubble, LV_BORDER_SIDE_FULL, 0);
	lv_obj_set_style_pad_ver(bubble, 6, 0); lv_obj_set_style_pad_row(bubble, 4, 0);
	lv_obj_set_flex_flow(bubble, LV_FLEX_FLOW_COLUMN);
	lv_obj_update_layout(list);
	lv_obj_t *body = lv_obj_get_child(bubble, 0); const lv_font_t *font = lv_obj_get_style_text_font(body, 0);
	int limit = lv_obj_get_content_width(list) * BUBBLE_SHARE / 100;
	lv_point_t extent; lv_text_get_size(&extent, text, font, 0, 2, limit - 18, LV_TEXT_FLAG_NONE);
	int width = extent.x + 18, time_width = lv_text_get_width(time, (uint32_t)strlen(time), &lv_font_montserrat_12, 0) + 34;
	place(bubble, list, width > time_width ? width : time_width, outgoing);
	lv_obj_set_style_text_line_space(body, 2, 0);
	lv_obj_set_width(body, lv_pct(100)); lv_obj_set_flex_grow(body, 0);
	lv_obj_update_layout(bubble);
	lv_text_get_size(&extent, text, font, 0, 2, lv_obj_get_width(body), LV_TEXT_FLAG_NONE);
	/* The whole message, however long (stock Messages): a bubble taller than the screen is read through with
	 * Down/Up (the shell scrolls within a tall row before moving on). Was three lines: long texts were cut off. */
	lv_label_set_long_mode(body, LV_LABEL_LONG_WRAP);          /* not a row's "...": the text stays whole to read */
	lv_obj_set_height(body, extent.y);
	if (!text[0]) lv_obj_add_flag(body, LV_OBJ_FLAG_HIDDEN);                 /* attachment-only message */
	else page_text_links(body);
	lv_obj_t *stamp = lv_label_create(bubble); lv_label_set_text(stamp, time);
	lv_obj_set_width(stamp, lv_pct(100)); lv_obj_set_style_text_align(stamp, LV_TEXT_ALIGN_RIGHT, 0);
	lv_obj_set_style_text_font(stamp, &lv_font_montserrat_12, 0);
	lv_obj_add_style(stamp, &bubble_stamp_style, 0);
	lv_obj_set_height(bubble, LV_SIZE_CONTENT); lv_obj_set_style_min_height(bubble, 0, 0);
	lv_obj_set_user_data(bubble, (void *)(uintptr_t)outgoing);
	return bubble;
}
lv_obj_t *bubble_text(lv_obj_t *bubble) { return lv_obj_get_child(bubble, -2); }       /* before its time */
/* A message's state where its time goes (stock FPMessaging): "Not sent" in the alert colour, "Sending..." as the
 * time itself. */
void bubble_set_state(lv_obj_t *bubble, const char *state, const char *time, bool alert)
{
	lv_obj_t *stamp = lv_obj_get_child(bubble, -1);
	lv_label_set_text_fmt(stamp, "%s  %s", state, time);
	if (alert) page_text_role(stamp, PAGE_TEXT_ALERT);
	const char *line = lv_label_get_text(stamp);          /* a short message's bubble was sized to its time alone */
	int need = lv_text_get_width(line, (uint32_t)strlen(line), &lv_font_montserrat_12, 0) + 34;
	if (need > lv_obj_get_width(bubble))
		place(bubble, lv_obj_get_parent(bubble), need, (bool)(uintptr_t)lv_obj_get_user_data(bubble));
}
/* Content shown above the text (a photo, a player line): it becomes the bubble's first child and the bubble
 * grows to hold it. */
void bubble_set_content(lv_obj_t *bubble, lv_obj_t *content, int content_width)
{
	lv_obj_t *list = lv_obj_get_parent(bubble); bool outgoing = lv_obj_get_user_data(bubble) != NULL;
	lv_obj_move_to_index(content, 0);
	int width = lv_obj_get_width(bubble); if (width < content_width + 18) width = content_width + 18;
	int available = lv_obj_get_content_width(list); if (width > available) width = available;
	lv_obj_set_width(bubble, width); lv_obj_set_style_translate_x(bubble, outgoing ? available - width : 0, 0);
}
/* One line above the text, as content: an attachment that is not drawn ("Video", a file's name) or how many a message
 * holds (stock MessageListItem's slideshow: "3 attachments"). One line, cut short with "..." if it must be. */
lv_obj_t *bubble_set_line(lv_obj_t *bubble, const char *symbol, const char *text)
{
	char line[200]; snprintf(line, sizeof line, "%s  %.160s", symbol, text);
	lv_obj_t *label = page_label(bubble, line, NULL);
	lv_label_set_long_mode(label, LV_LABEL_LONG_DOT);
	const lv_font_t *font = lv_obj_get_style_text_font(label, 0);
	int limit = lv_obj_get_content_width(lv_obj_get_parent(bubble)) * BUBBLE_SHARE / 100 - 18;   /* its padding */
	int width = lv_text_get_width(line, (uint32_t)strlen(line), font, 0);
	lv_obj_set_height(label, font->line_height);
	bubble_set_content(bubble, label, width < limit ? width : limit);
	return label;
}

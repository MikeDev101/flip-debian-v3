/* What a person would read on the screen, as one JSON line. Diagnostic, opt-in, dormant unless enabled.
 *
 *   FLIPUI_STATE_DUMP=FILE    append one line per call of state_dump("reason")
 *   FLIPUI_STATE_DUMP_METADATA=1   metadata mode even on fixtures (to test that mode)
 *
 * Two modes, chosen by the build of the environment, not by the caller:
 *   text       only with mocked commands and a fake framebuffer.
 *              Every visible label's text is included.
 *   metadata   everywhere else (a real phone). NO user text at all: no label text, no field content or
 *              length, no title. Only structure: roles, geometry, focus, flags, and the three softkey
 *              labels, which are a fixed vocabulary of the interface and never user data.
 *
 * Leaf file: uses the public page and LVGL interfaces plus one accessor of the shell (shell_state_roles) and the
 * volume panel's (page_volume_panel_object).
 * Nothing here runs unless FLIPUI_STATE_DUMP is set; there is no timer and no allocation at idle. */
#include "flipui.h"
#include <fcntl.h>
#include <stdio.h>
#include <sys/stat.h>
#include <unistd.h>
#include <stdlib.h>
#include <string.h>

enum { ROLE_TITLE, ROLE_SOFT_LEFT, ROLE_SOFT_MIDDLE, ROLE_SOFT_RIGHT, ROLE_TOAST, ROLE_BUSY, ROLE_NOTICE, ROLE_VOLUME, ROLE_COUNT };
int shell_state_roles(const lv_obj_t *objects[ROLE_VOLUME]);    /* the shell's own fixed objects (NULL when absent); returns the page depth */

static const char *const role_names[ROLE_COUNT] = {"title", "soft-left", "soft-middle", "soft-right", "toast", "busy", "notice", "volume"};
static const lv_obj_t *roles[ROLE_COUNT];
static bool with_text;
static FILE *out;
static unsigned items;

static void put_string_until(const char *text, unsigned char stop)
{
	fputc('"', out);
	for (const unsigned char *c = (const unsigned char *)text; *c && *c != stop; c++) {
		if (*c == '"' || *c == '\\') fprintf(out, "\\%c", *c);
		else if (*c < 0x20) fprintf(out, "\\u%04x", *c);
		else fputc(*c, out);
	}
	fputc('"', out);
}

static void put_string(const char *text)
{
	put_string_until(text, '\0');
}

static bool shown(const lv_obj_t *object)
{
	for (const lv_obj_t *o = object; o; o = lv_obj_get_parent(o)) if (lv_obj_has_flag(o, LV_OBJ_FLAG_HIDDEN)) return false;
	return true;
}

static int role_of(const lv_obj_t *object)
{
	for (int role = 0; role < ROLE_COUNT; role++)
		for (const lv_obj_t *o = object; o; o = lv_obj_get_parent(o)) if (roles[role] && o == roles[role]) return role;
	return -1;
}

static bool in_focus(const lv_obj_t *object)
{
	for (const lv_obj_t *o = object; o; o = lv_obj_get_parent(o)) if (lv_obj_has_state(o, LV_STATE_FOCUSED)) return true;
	return false;
}

/* The part of the object that its ancestors let through. */
static bool visible_part(const lv_obj_t *object, lv_area_t *part)
{
	lv_obj_get_coords(object, part);
	for (const lv_obj_t *o = lv_obj_get_parent(object); o; o = lv_obj_get_parent(o)) {
		lv_area_t parent; lv_obj_get_coords(o, &parent);
		if (parent.x1 > part->x1) part->x1 = parent.x1;
		if (parent.y1 > part->y1) part->y1 = parent.y1;
		if (parent.x2 < part->x2) part->x2 = parent.x2;
		if (parent.y2 < part->y2) part->y2 = parent.y2;
		if (part->x1 > part->x2 || part->y1 > part->y2) return false;
	}
	return true;
}

/* A label whose text does not fit the box it was given: the user sees it cut or ending in dots. */
static bool truncated(const lv_obj_t *label)
{
	const char *text = lv_label_get_text(label);
	lv_label_long_mode_t mode = lv_label_get_long_mode(label);
	if (!text[0] || mode == LV_LABEL_LONG_SCROLL || mode == LV_LABEL_LONG_SCROLL_CIRCULAR) return false;
	const lv_font_t *font = lv_obj_get_style_text_font(label, LV_PART_MAIN);
	int32_t letter = lv_obj_get_style_text_letter_space(label, LV_PART_MAIN), line = lv_obj_get_style_text_line_space(label, LV_PART_MAIN);
	int32_t width = lv_obj_get_content_width(label), height = lv_obj_get_content_height(label);
	lv_point_t size;
	if (mode == LV_LABEL_LONG_WRAP) {
		lv_text_get_size(&size, text, font, letter, line, width, LV_TEXT_FLAG_NONE);
		return size.y > height + 1;
	}
	lv_text_get_size(&size, text, font, letter, line, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
	return size.x > width + 1;
}

static const char *kind_of(const lv_obj_t *object)
{
	if (lv_obj_check_type(object, &lv_textarea_class)) return "field";
	if (lv_obj_check_type(object, &lv_label_class)) return "text";
	if (lv_obj_check_type(object, &lv_switch_class)) return "switch";
	if (lv_obj_check_type(object, &lv_slider_class)) return "slider";
	if (lv_obj_check_type(object, &lv_dropdown_class)) return "choice";
	if (lv_obj_check_type(object, &lv_roller_class)) return "column";
	if (lv_obj_check_type(object, &lv_bar_class)) return "bar";
	if (lv_obj_check_type(object, &lv_image_class)) return "picture";
	return NULL;
}

static void item(const lv_obj_t *object, const char *kind)
{
	lv_area_t box, part;
	lv_obj_get_coords(object, &box);
	bool any = visible_part(object, &part);
	int role = role_of(object);
	bool focused = in_focus(object);
	fprintf(out, "%s{\"kind\":\"%s\"", items++ ? "," : "", kind);
	if (role >= 0) fprintf(out, ",\"role\":\"%s\"", role_names[role]);
	fprintf(out, ",\"box\":[%d,%d,%d,%d]", (int)box.x1, (int)box.y1, (int)lv_area_get_width(&box), (int)lv_area_get_height(&box));
	if (!any) fputs(",\"cut\":\"all\"", out);
	else if (lv_area_get_width(&part) != lv_area_get_width(&box) || lv_area_get_height(&part) != lv_area_get_height(&box)) fputs(",\"cut\":\"part\"", out);
	if (focused) fputs(",\"focused\":true", out);
	bool softkey = role == ROLE_SOFT_LEFT || role == ROLE_SOFT_MIDDLE || role == ROLE_SOFT_RIGHT;
	if (!strcmp(kind, "text")) {
		if (truncated(object)) fputs(",\"truncated\":true", out);
		if (with_text || softkey) { fputs(",\"text\":", out); put_string(lv_label_get_text(object)); }
	} else if (!strcmp(kind, "field")) {
		bool secret = lv_textarea_get_password_mode(object);
		if (secret) fputs(",\"secret\":true", out);
		if (with_text && !secret) { fputs(",\"text\":", out); put_string(lv_textarea_get_text(object)); }   /* a secret field never, in any mode */
	} else if (!strcmp(kind, "switch")) fprintf(out, ",\"on\":%s", lv_obj_has_state(object, LV_STATE_CHECKED) ? "true" : "false");
	else if (!strcmp(kind, "choice")) {
		unsigned selected = lv_dropdown_get_selected(object);
		fprintf(out, ",\"selected\":%u,\"options\":%u,\"open\":%s", selected,
			(unsigned)lv_dropdown_get_option_count(object), lv_dropdown_is_open((lv_obj_t *)object) ? "true" : "false");
		if (with_text) {
			/* The open list can highlight a choice before it is committed. */
			const char *option = lv_dropdown_get_options(object);
			for (unsigned i = 0; i < selected; i++) {
				const char *end = strchr(option, '\n');
				option = end ? end + 1 : "";
			}
			fputs(",\"text\":", out);
			put_string_until(option, '\n');
		}
	} else if (!strcmp(kind, "column")) {
		char option[32];
		lv_roller_get_selected_str(object, option, sizeof option);
		fprintf(out, ",\"selected\":%u,\"options\":%u", (unsigned)lv_roller_get_selected(object), (unsigned)lv_roller_get_option_count(object));
		if (with_text) { fputs(",\"text\":", out); put_string(option); }
	} else if (!strcmp(kind, "slider")) fprintf(out, ",\"value\":%d,\"range\":[%d,%d]", (int)lv_slider_get_value(object), (int)lv_slider_get_min_value(object), (int)lv_slider_get_max_value(object));
	fputc('}', out);
}

static void walk(const lv_obj_t *object)
{
	if (lv_obj_has_flag(object, LV_OBJ_FLAG_HIDDEN)) return;
	const char *kind = kind_of(object);
	if (kind) { item(object, kind); if (strcmp(kind, "text")) return; }       /* a field's own inner label is not a second item */
	uint32_t count = lv_obj_get_child_count(object);
	for (uint32_t i = 0; i < count; i++) walk(lv_obj_get_child(object, (int32_t)i));
}

void state_dump(const char *reason)
{
	const char *path = getenv("FLIPUI_STATE_DUMP");
	if (!path || !path[0]) return;
	int fd=open(path,O_WRONLY|O_APPEND|O_CREAT|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK,0600);
 if (fd<0) return;
 struct stat status;
 if (fstat(fd,&status) || !S_ISREG(status.st_mode) || status.st_nlink!=1 ||
     (status.st_mode&077) || status.st_size>=8*1024*1024) {close(fd);return;}
 out=fdopen(fd,"a");
 if (!out) {close(fd);return;}
 with_text=getenv("FLIPUI_MOCK") && getenv("FLIPUI_FAKEFB") && !getenv("FLIPUI_STATE_DUMP_METADATA");
 lv_obj_update_layout(lv_screen_active());
	int depth = shell_state_roles(roles);
	roles[ROLE_VOLUME] = page_volume_panel_object();
	page_t *page = page_top();
	lv_display_t *display = lv_display_get_default();
	fprintf(out, "{\"reason\":"); put_string(reason ? reason : "");
	fprintf(out, ",\"mode\":\"%s\",\"screen\":[%d,%d],\"depth\":%d", with_text ? "text" : "metadata",
		(int)lv_display_get_horizontal_resolution(display), (int)lv_display_get_vertical_resolution(display), depth);
	fprintf(out, ",\"displays\":{\"main\":%s,\"outer\":%s,\"lid_closed\":%s}", plat_screen_on() ? "true" : "false",
		plat_outer_on() ? "true" : "false", plat_lid_closed() ? "true" : "false");
	if (page) {
		lv_obj_t *focus = lv_group_get_focused(page->group);
		fprintf(out, ",\"page\":{\"home\":%s,\"busy\":%s,\"cancel\":%s,\"pending\":%s,\"grid\":%d,\"searching\":%s,\"fullscreen\":%s,\"focusable\":%u,\"has_focus\":%s",
			page->title[0] ? "false" : "true", page->busy_text[0] ? "true" : "false", page->busy_cancel ? "true" : "false",
			page->input_pending ? "true" : "false", page->grid_cols, page->search[0] ? "true" : "false", page->fullscreen ? "true" : "false",
			(unsigned)lv_group_get_obj_count(page->group), focus ? "true" : "false");
		if (focus) {
			lv_area_t box, part; lv_obj_get_coords(focus, &box);
			bool any = visible_part(focus, &part);
			fprintf(out, ",\"focus_box\":[%d,%d,%d,%d],\"focus_seen\":\"%s\"", (int)box.x1, (int)box.y1, (int)lv_area_get_width(&box), (int)lv_area_get_height(&box),
				!any ? "none" : lv_area_get_height(&part) == lv_area_get_height(&box) && lv_area_get_width(&part) == lv_area_get_width(&box) ? "all" : "part");
		}
		if (with_text) { fputs(",\"title\":", out); put_string(page->title); if (page->busy_text[0]) { fputs(",\"busy_text\":", out); put_string(page->busy_text); } }
		fputc('}', out);
	}
	fprintf(out, ",\"toast\":%s,\"notice\":%s,\"busy_shown\":%s,\"volume\":%s", roles[ROLE_TOAST] && shown(roles[ROLE_TOAST]) ? "true" : "false",
		roles[ROLE_NOTICE] && shown(roles[ROLE_NOTICE]) ? "true" : "false", roles[ROLE_BUSY] && shown(roles[ROLE_BUSY]) ? "true" : "false",
		roles[ROLE_VOLUME] && shown(roles[ROLE_VOLUME]) ? "true" : "false");
	fputs(",\"items\":[", out);
	items = 0;
	walk(lv_screen_active());
	walk(lv_layer_top());
	/* the outer display's own screen, drawn or not (displays.outer says whether it is lit) */
	lv_display_t *outer = plat_outer_display();
	fputs("],\"outer\":[", out);
	items = 0;
	if (outer) walk(lv_display_get_screen_active(outer));
	fputs("]}\n", out);
	fclose(out); out = NULL;
}

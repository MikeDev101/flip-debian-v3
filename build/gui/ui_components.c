/* Shared controls; app controllers supply data and actions, never variant layouts. */
#include "flipui.h"
#include "src/misc/lv_text_private.h"
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>

/* A fixed, narrow rotating dash replaces the thick expanding sweep. */
static void loading_rotate(void *object,int32_t angle) {lv_arc_set_rotation(object,(int)angle);}
void page_loading_active(lv_obj_t *loading,bool active)
{
 lv_anim_delete(loading,loading_rotate);
 if(!active){lv_obj_add_flag(loading,LV_OBJ_FLAG_HIDDEN);return;}
 lv_obj_remove_flag(loading,LV_OBJ_FLAG_HIDDEN);
 lv_anim_t motion;lv_anim_init(&motion);lv_anim_set_var(&motion,loading);
 lv_anim_set_exec_cb(&motion,loading_rotate);lv_anim_set_values(&motion,0,360);
 lv_anim_set_duration(&motion,1000);lv_anim_set_repeat_count(&motion,LV_ANIM_REPEAT_INFINITE);
 lv_anim_start(&motion);
}
lv_obj_t *page_loading(lv_obj_t *parent)
{
 lv_obj_t *loading=lv_arc_create(parent);lv_obj_remove_style_all(loading);
 lv_obj_set_size(loading,28,28);lv_obj_remove_flag(loading,LV_OBJ_FLAG_CLICKABLE|LV_OBJ_FLAG_SCROLLABLE);
 lv_obj_set_style_arc_opa(loading,LV_OPA_TRANSP,LV_PART_MAIN);
 lv_obj_set_style_arc_width(loading,2,LV_PART_INDICATOR);
 lv_obj_set_style_arc_color(loading,lv_color_hex(FLIP_ACCENT_HEX),LV_PART_INDICATOR);
 lv_obj_set_style_arc_rounded(loading,true,LV_PART_INDICATOR);
 lv_arc_set_angles(loading,0,72);page_loading_active(loading,true);return loading;
}

lv_obj_t *page_progress(lv_obj_t *parent, int maximum)
{
 lv_obj_t *bar=lv_bar_create(parent);
 lv_obj_set_size(bar,184,8);
 lv_bar_set_range(bar,0,maximum);
 lv_obj_set_style_bg_color(bar,lv_color_hex(FLIP_ACCENT_HEX),LV_PART_INDICATOR);
 return bar;
}

void page_progress_set(lv_obj_t *bar, int value)
{
 if(bar)lv_bar_set_value(bar,value,LV_ANIM_OFF);
}

page_t *page_code_dialog(const char *title,const char *peer,const char *code,int progress_max,lv_obj_t **progress_out)
{
 if(progress_out)*progress_out=NULL;
 page_t *p=page_push(title);if(!p)return NULL;
 page_inset(p);
 lv_obj_set_flex_align(p->root,LV_FLEX_ALIGN_CENTER,LV_FLEX_ALIGN_CENTER,LV_FLEX_ALIGN_CENTER);
 lv_obj_set_style_pad_row(p->root,10,0);
 bool has_code=code && code[0];
 lv_obj_t *who=page_label(p->root,peer?peer:"",has_code?&lv_font_montserrat_16:&lv_font_montserrat_20);
 int lh=lv_font_get_line_height(lv_obj_get_style_text_font(who,0));
 lv_obj_set_style_max_height(who,lh+2,0);
 lv_label_set_long_mode(who,LV_LABEL_LONG_DOT);
 page_text_role(who,has_code?(PAGE_TEXT_CENTRED|PAGE_TEXT_MUTED):PAGE_TEXT_CENTRED);
 if(has_code){
  size_t clen=strlen(code);
  lv_obj_t *digits=page_label(p->root,code,clen<=8?&lv_font_montserrat_28:&lv_font_montserrat_16);
  page_text_role(digits,PAGE_TEXT_CENTRED);
 }
 if(progress_max>0){
  lv_obj_t *bar=page_progress(p->root,progress_max);
  if(progress_out)*progress_out=bar;
 }
 return p;
}

/* A code field: digits only, or any characters starting on digits (a Bluetooth PIN) or on letters (a password) */
void page_code_input_mode(lv_obj_t *ta,unsigned max_len,bool digits_only,bool letters_first)
{
 lv_textarea_set_max_length(ta,max_len);
 lv_textarea_set_accepted_chars(ta,digits_only?"0123456789":NULL);
 if(digits_only || letters_first)lv_obj_remove_flag(ta,LV_OBJ_FLAG_USER_1);else lv_obj_add_flag(ta,LV_OBJ_FLAG_USER_1);
 page_textarea_numeric(ta,digits_only);
}
lv_obj_t *page_code_input(page_t *p,const char *placeholder,unsigned max_len,bool digits_only,
			  lv_event_cb_t changed,lv_event_cb_t ready,void *user)
{
 page_inset(p);
 lv_obj_t *ta=page_textarea(p,p->root,placeholder,digits_only,true,true);
 page_field_no_clipboard(ta);
 page_code_input_mode(ta,max_len,digits_only,false);
 if(changed)lv_obj_add_event_cb(ta,changed,LV_EVENT_VALUE_CHANGED,user);
 if(ready)lv_obj_add_event_cb(ta,ready,LV_EVENT_READY,user);
 return ta;
}

void shell_battery_text(char *out,size_t size,int capacity,const char *status)
{
 bool charging=!strcmp(status,"Charging");
 if(capacity<0) {
  snprintf(out,size,"%s",charging?LV_SYMBOL_CHARGE:"");
  return;
 }
 const char *icon=capacity>80?LV_SYMBOL_BATTERY_FULL:capacity>55?LV_SYMBOL_BATTERY_3:
                  capacity>30?LV_SYMBOL_BATTERY_2:capacity>10?LV_SYMBOL_BATTERY_1:LV_SYMBOL_BATTERY_EMPTY;
 snprintf(out,size,"%s%s %d%%",charging?LV_SYMBOL_CHARGE " ":"",icon,capacity);
}

/* Text role colours, [0] on the page's own surfaces (Light: #ffffff, cards #e9eef5, bubbles #dfeaff) and [1] on a
 * dark one (every surface in Dark, a focused row's fill in Light, a picture): each at least 4.5:1 on all of them. */
enum { ROLE_MUTED, ROLE_ACCENT, ROLE_ALERT, ROLE_COUNT };
static const uint32_t role_colors[ROLE_COUNT][2] = {
	{0x475365, 0xaeb6c2}, {FLIP_ACCENT_LIGHT_HEX, FLIP_ACCENT_HEX}, {0xb42318, 0xff8577},
};
/* role_text follows the appearance; role_on_dark holds [1] for text on a dark fill (PAGE_STATE_ON_DARK) or a picture. */
static lv_style_t role_text[ROLE_COUNT], role_on_dark[ROLE_COUNT], setting_row_style, grid_app_style, text_chosen_style;
static bool component_styles_ready;
#define PAGE_STATE_ON_DARK LV_STATE_USER_1

static void ensure_component_styles(void)
{
	if (!component_styles_ready) page_components_theme();
}

static bool dark_fill(lv_obj_t *obj)
{
	return lv_obj_get_style_bg_opa(obj, LV_PART_MAIN) >= LV_OPA_50 &&
	       lv_color_luminance(lv_obj_get_style_bg_color(obj, LV_PART_MAIN)) < 128;
}
/* tone: -1 outside a focused control; inside one, 1 when the nearest fill (the control's own, or a surface of
 * its own nested in it: a bubble's tone, a card) is dark, else 0. */
static void focus_surface_tree(lv_obj_t *obj, int tone)
{
	if (lv_obj_has_state(obj, LV_STATE_FOCUSED) || (tone >= 0 && lv_obj_get_style_bg_opa(obj, LV_PART_MAIN) >= LV_OPA_50))
		tone = dark_fill(obj);
	lv_obj_set_state(obj, PAGE_STATE_ON_DARK, tone == 1);
	for (uint32_t i = 0, count = lv_obj_get_child_count(obj); i < count; i++)
		focus_surface_tree(lv_obj_get_child(obj, i), tone);
}
void page_focus_surface(lv_obj_t *obj)
{
	if (!obj) return;
	int tone = -1;
	lv_obj_t *fill = NULL;
	for (lv_obj_t *above = lv_obj_get_parent(obj); above; above = lv_obj_get_parent(above)) {
		if (!fill && lv_obj_get_style_bg_opa(above, LV_PART_MAIN) >= LV_OPA_50) fill = above;
		if (lv_obj_has_state(above, LV_STATE_FOCUSED)) { tone = fill && dark_fill(fill); break; }
	}
	focus_surface_tree(obj, tone);
}

lv_obj_t *page_text_role(lv_obj_t *obj, unsigned roles)
{
	if (roles & PAGE_TEXT_CENTRED) lv_obj_set_style_text_align(obj, LV_TEXT_ALIGN_CENTER, 0);
	if (roles & PAGE_TEXT_END) { lv_obj_set_style_text_align(obj, LV_TEXT_ALIGN_RIGHT, 0); lv_obj_set_width(obj, lv_pct(100)); }
	if (roles & PAGE_TEXT_LARGE) lv_obj_set_style_text_font(obj, &lv_font_montserrat_28, 0);
	if (roles & PAGE_TEXT_INSET) lv_obj_set_style_pad_left(obj, 12, 0);
	if (!(roles & (PAGE_TEXT_MUTED | PAGE_TEXT_ON_BLACK | PAGE_TEXT_ACCENT | PAGE_TEXT_ALERT))) return obj;
	ensure_component_styles();
	for (unsigned i = 0; i < ROLE_COUNT; i++)      /* a role replaces the one before (the newest style wins) */
		lv_obj_remove_style(obj, &role_on_dark[i], LV_PART_MAIN | LV_STATE_ANY);
	lv_obj_remove_local_style_prop(obj, LV_STYLE_TEXT_COLOR, 0);
	int role = roles & PAGE_TEXT_ALERT ? ROLE_ALERT : roles & PAGE_TEXT_ACCENT ? ROLE_ACCENT :
		   roles & PAGE_TEXT_MUTED ? ROLE_MUTED : -1;
	if (role < 0) lv_obj_set_style_text_color(obj, lv_color_white(), 0);
	else if (roles & PAGE_TEXT_ON_BLACK) lv_obj_add_style(obj, &role_on_dark[role], 0);
	else {
		lv_obj_add_style(obj, &role_text[role], 0);
		lv_obj_add_style(obj, &role_on_dark[role], PAGE_STATE_ON_DARK);
		page_focus_surface(obj);
	}
	return obj;
}
void page_inset(page_t *page) { lv_obj_set_style_pad_hor(page->root, 16, 0); }
void page_flush(page_t *page) { lv_obj_set_style_pad_all(page->root, 0, 0); lv_obj_set_style_pad_row(page->root, 0, 0); }

struct confirmation { void (*confirmed)(void *user),(*cancelled)(void *user); void *user; bool accepted,destructive; };
static void confirm_destroy(page_t *p) {struct confirmation *c=p->ctx;if(!c->accepted && c->cancelled)c->cancelled(c->user);free(c);}
static void confirm_accepted(page_t *p);
static bool confirm_key(page_t *p,int code) {if(code!=K_OK)return false;struct confirmation *c=p->ctx;if(!c->destructive)confirm_accepted(p);return true;}
static void confirm_accepted(page_t *p)
{
	struct confirmation *c = p->ctx; void (*confirmed)(void *) = c->confirmed; void *user = c->user;
	c->accepted=true;page_pop(); if (confirmed) confirmed(user);
}
void page_confirm(const char *question,const char *what,const char *verb,void (*confirmed)(void *),void *user)
{page_confirm_choice(question,what,verb,confirmed,NULL,user,true);}
lv_obj_t *page_dialog_text(page_t *p,const char *text)
{
	page_inset(p);
	lv_obj_set_flex_align(p->root, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	bool name = text && text[0] && strlen(text) <= 20 && !strchr(text, '\n');
	lv_obj_t *label = page_label(p->root, text ? text : "", name ? &lv_font_montserrat_20 : NULL);
	if (!text || !strstr(text, "\xe2\x80\xa2")) page_text_role(label, PAGE_TEXT_CENTRED);      /* a list with bullets keeps its left edge */
	if (text && !name) {
		lv_obj_set_style_max_height(label, 11 * lv_obj_get_style_text_font(label, 0)->line_height + 4, 0);
		lv_obj_update_layout(label);           /* or the dots are put where the text ended before it was laid out */
		lv_label_set_long_mode(label, LV_LABEL_LONG_DOT);
	}
	return label;
}
void page_confirm_choice(const char *question,const char *what,const char *verb,void (*confirmed)(void *),void (*cancelled)(void *),void *user,bool destructive)
{
	struct confirmation *c = calloc(1, sizeof *c); if (!c) {if(cancelled)cancelled(user); shell_toast("Memory unavailable"); return; }
	page_t *p = page_push(question); if (!p) { free(c);if(cancelled)cancelled(user); return; }
	c->confirmed = confirmed;c->cancelled=cancelled;c->destructive=destructive; c->user = user; p->ctx = c; p->on_destroy = confirm_destroy;
	p->on_key = confirm_key; p->on_left = destructive?confirm_accepted:NULL;
	page_dialog_text(p,what);
	page_set_softkeys(p,destructive?verb:"",destructive?"":verb,"Cancel");
}
lv_obj_t *page_info(page_t *p, const char *label, const char *value)
{
	page_flush(p);
	return page_info_row(p->root, label, value);
}
/* A label and a value that fit on one line share it: the label left, the value right, the one-line row. When they
 * do not fit, the value goes under the label, whole and wrapping at the row's full width, and the row grows: an
 * address, a file name or a version is not broken inside a right-hand column. Decided again whenever the row gets
 * its width or the value changes (LV_OBJ_FLAG_USER_1 on the row: it is stacked). */
static void info_row_layout(lv_obj_t *row)
{
	lv_obj_t *name = lv_obj_get_child(row, 0), *text = lv_obj_get_child(row, 1);
	int32_t room = lv_obj_get_content_width(row) - lv_obj_get_style_pad_column(row, 0);
	if (!name || !text || room <= 0) return;
	lv_point_t label, value;
	lv_text_get_size(&label, lv_label_get_text(name), lv_obj_get_style_text_font(name, 0), 0, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
	lv_text_get_size(&value, lv_label_get_text(text), lv_obj_get_style_text_font(text, 0), 0, 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
	bool stacked = label.x + value.x > room;
	if (stacked == lv_obj_has_flag(row, LV_OBJ_FLAG_USER_1)) return;          /* as it is laid out already */
	lv_obj_update_flag(row, LV_OBJ_FLAG_USER_1, stacked);
	lv_obj_set_flex_flow(row, stacked ? LV_FLEX_FLOW_COLUMN : LV_FLEX_FLOW_ROW);
	lv_obj_set_flex_align(row, stacked ? LV_FLEX_ALIGN_CENTER : LV_FLEX_ALIGN_START, stacked ? LV_FLEX_ALIGN_START : LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	lv_obj_set_flex_grow(name, stacked ? 0 : 1); lv_obj_set_width(name, stacked ? lv_pct(100) : 0);
	lv_obj_set_width(text, stacked ? lv_pct(100) : LV_SIZE_CONTENT);
	lv_obj_set_style_text_align(text, stacked ? LV_TEXT_ALIGN_LEFT : LV_TEXT_ALIGN_RIGHT, 0);
	lv_obj_set_style_pad_row(row, stacked ? 2 : 0, 0);
	lv_obj_set_style_pad_ver(row, stacked ? 6 : 0, 0);
	lv_obj_set_height(row, stacked ? LV_SIZE_CONTENT : lv_obj_get_style_min_height(row, 0));
}
static void info_row_resized(lv_event_t *e) { info_row_layout(lv_event_get_current_target(e)); }
static void info_value_resized(lv_event_t *e) { info_row_layout(lv_obj_get_parent(lv_event_get_target(e))); }
lv_obj_t *page_info_row(lv_obj_t *parent, const char *label, const char *value)
{
	lv_obj_t *row = lv_obj_create(parent); lv_obj_remove_style_all(row); page_row_style(row, false);
	lv_obj_remove_flag(row, LV_OBJ_FLAG_SCROLLABLE); lv_obj_set_style_min_height(row, lv_obj_get_style_height(row, 0), 0);
	lv_obj_t *name = lv_label_create(row); lv_label_set_text(name, label); lv_obj_set_width(name, 0); lv_obj_set_flex_grow(name, 1);
	lv_obj_t *text = lv_label_create(row); lv_label_set_text(text, value ? value : "");
	lv_obj_set_width(text, LV_SIZE_CONTENT); lv_obj_set_style_text_align(text, LV_TEXT_ALIGN_RIGHT, 0);
	lv_obj_set_style_text_opa(text, LV_OPA_70, 0);
	lv_obj_add_event_cb(row, info_row_resized, LV_EVENT_SIZE_CHANGED, NULL);
	lv_obj_add_event_cb(text, info_value_resized, LV_EVENT_SIZE_CHANGED, NULL);
	return row;
}

/* ---- type-to-search for any list page ------------------------------------------------------------- */
static char search_digit(unsigned char ch)
{
	static const char *const keys[] = {"abc", "def", "ghi", "jkl", "mno", "pqrs", "tuv", "wxyz"};
	if (ch >= '0' && ch <= '9') return (char)ch;
	if (ch >= 'A' && ch <= 'Z') ch = (unsigned char)(ch - 'A' + 'a');
	for (unsigned i = 0; i < 8; i++) if (strchr(keys[i], ch) && ch) return (char)('2' + i);
	return 0;
}
bool page_search_matches(const char *text, const char *digits)
{
	size_t length = strlen(digits);
	for (const char *word = text; *word; word++) {
		bool start = word == text || !search_digit((unsigned char)word[-1]);
		if (!start) continue;
		size_t i = 0;
		while (i < length && word[i] && search_digit((unsigned char)word[i]) == digits[i]) i++;
		if (i == length) return true;
	}
	return false;
}
static void search_text(lv_obj_t *obj, char *out, size_t size)
{
	if (lv_obj_check_type(obj, &lv_label_class)) {
		const char *text = lv_label_get_text(obj); size_t used = strlen(out);
		if (text && (unsigned char)text[0] < 0xE0 && used + 2 < size) snprintf(out + used, size - used, " %s", text);   /* skip icon glyphs */
	}
	for (uint32_t i = 0; i < lv_obj_get_child_count(obj); i++) search_text(lv_obj_get_child(obj, i), out, size);
}
static void search_header(page_t *p)
{
	if (!p->search_label) {
		p->search_label = page_text_role(page_label(p->root, "", NULL), PAGE_TEXT_INSET);
		lv_obj_move_to_index(p->search_label, 0);
	}
	lv_label_set_text_fmt(p->search_label, "Search  %s", p->search);
	if (p->search[0]) lv_obj_remove_flag(p->search_label, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(p->search_label, LV_OBJ_FLAG_HIDDEN);
 }
void page_search_refresh(page_t *p)
{
 lv_obj_t *list=p && p->searchable?p->list:NULL;if(!list)return;
 search_header(p);
	unsigned shown = 0; lv_obj_t *first = NULL, *focus = lv_group_get_focused(p->group); bool focus_shown = false;
	bool has_empty = false;
	for (uint32_t i = 0; i < lv_obj_get_child_count(list); i++) if (lv_obj_get_child(list, i) == p->search_empty) has_empty = true;
	if (!has_empty) p->search_empty = NULL;                       /* the list was rebuilt */
	for (uint32_t i = 0; i < lv_obj_get_child_count(list); i++) {
		lv_obj_t *row = lv_obj_get_child(list, i);
		if (row == p->search_empty || lv_obj_has_flag(row, LV_OBJ_FLAG_IGNORE_LAYOUT)) continue;
		char text[400] = ""; search_text(row, text, sizeof text);
		bool match = p->on_search || !p->search[0] || page_search_matches(text, p->search);
		if (match) { lv_obj_remove_flag(row, LV_OBJ_FLAG_HIDDEN); shown++; if (!first && lv_group_get_obj_count(p->group) && lv_obj_has_flag(row,LV_OBJ_FLAG_CLICKABLE)) first = row; if (row == focus) focus_shown = true; }
		else lv_obj_add_flag(row, LV_OBJ_FLAG_HIDDEN);
	}
	if (p->search[0] && !shown && !p->search_empty) p->search_empty = page_empty(list, "No matches");
	if (p->search_empty) { if (p->search[0] && !shown) lv_obj_remove_flag(p->search_empty, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(p->search_empty, LV_OBJ_FLAG_HIDDEN); }
	p->search_has_matches=shown!=0;
	if (!focus_shown) {
		focus = first;
		if (focus) lv_group_focus_obj(focus);
	}
	if (focus) {
		lv_obj_update_layout(list);
		lv_obj_scroll_to_view(focus, LV_ANIM_OFF);
	} else lv_obj_scroll_to_y(list, 0, LV_ANIM_OFF);
	if (p == page_top()) page_refresh_softkeys();
}
bool page_search_key(page_t *p, int code)
{
	if (!p->searchable) return false;
	/* No match: OK and Call would act on a hidden row, so they are held (and the centre label is blank). The
	 * softkeys stay the page's own: a page whose left key acts on a row clears it with its rows. */
	if (p->search[0] && !p->search_has_matches && (code==K_OK || code==K_CALL)) return true;
	size_t length = strlen(p->search);
	if (code >= K_1 && code <= K_0) {
		if (length < sizeof p->search - 1) { p->search[length] = code == K_0 ? '0' : (char)('1' + code - K_1); p->search[length + 1] = 0;search_header(p); if(p->on_search)p->on_search(p);else page_search_refresh(p); }
		return true;
	}
	if ((code == K_BACK || code==K_SOFT_RIGHT) && length) { p->search[length - 1] = 0;search_header(p); if(p->on_search)p->on_search(p);else page_search_refresh(p); return true; }
	return false;
}

static lv_obj_t *label_saying(lv_obj_t *obj, const char *text)
{
	if (lv_obj_check_type(obj, &lv_label_class) && !strcmp(lv_label_get_text(obj), text)) return obj;
	lv_obj_t *found = NULL;
	for (uint32_t i = 0; i < lv_obj_get_child_count(obj) && !found; i++) found = label_saying(lv_obj_get_child(obj, i), text);
	return found;
}
void page_show_titled(page_t *p, const char *title)
{
	lv_obj_t *label = label_saying(p->root, title), *shown = label, *control = NULL;
	if (!label) return;
	for (lv_obj_t *o = label; o != p->root && !control; o = lv_obj_get_parent(o)) {
		if (lv_obj_get_group(o) == p->group) control = o;                      /* the row it is in */
		else if (lv_obj_get_parent(o) == p->root) {                             /* a slider or a choice under its title */
			lv_obj_t *next = lv_obj_get_sibling(o, 1);
			if (next && lv_obj_get_group(next) == p->group) control = next;
		}
	}
	if (control) shown = control;
	if (control && !lv_obj_has_state(control, LV_STATE_DISABLED)) lv_group_focus_obj(control);
	lv_obj_update_layout(p->root);
	lv_obj_scroll_to_view_recursive(shown, LV_ANIM_OFF);
	if (p == page_top()) page_refresh_softkeys();
}

struct page_place page_place_note(page_t *p)
{
	lv_obj_t *focus = p->list ? lv_group_get_focused(p->group) : NULL;
	if (!focus || lv_obj_get_parent(focus) != p->list) return (struct page_place){-1, 0};
	return (struct page_place){(int)lv_obj_get_index(focus), lv_obj_get_y(focus) - lv_obj_get_scroll_y(p->list)};
}
void page_place_restore(page_t *p, struct page_place place, lv_obj_t *same)
{
	lv_obj_t *list = p->list, *target = same;
	if (!list || (!target && place.index < 0)) return;
	for (int i = LV_MIN(place.index, (int)lv_obj_get_child_count(list) - 1); !target && i >= 0; i--) {
		lv_obj_t *row = lv_obj_get_child(list, i);                /* the neighbour that took its place */
		if (lv_obj_get_group(row) == p->group && !lv_obj_has_flag(row, LV_OBJ_FLAG_HIDDEN)) target = row;
	}
	if (!target) return;
	lv_obj_update_layout(list);
	int top = lv_obj_get_scroll_y(list), bottom = top + lv_obj_get_scroll_bottom(list), y = lv_obj_get_y(target) - place.offset;
	if (place.index >= 0) lv_obj_scroll_to_y(list, LV_CLAMP(0, y, LV_MAX(bottom, 0)), LV_ANIM_OFF);
	lv_group_focus_obj(target);
}

/* Any number of entries; each runs with `users[index]` when given (page_options_each), otherwise with `user`. */
/* A drawing surface filling the page's content area: a canvas over a 0xAARRGGBB buffer the caller writes and then
 * invalidates (the Terminal draws its glyphs there). The buffer is freed with the canvas. NULL (and a toast) without
 * memory. */
static void canvas_freed(lv_event_t *event) { free(lv_event_get_user_data(event)); }
lv_obj_t *page_canvas(page_t *page, uint32_t **pixels, int *width, int *height)
{
	lv_obj_set_style_pad_all(page->root, 0, 0);
	lv_obj_set_style_bg_color(page->root, lv_color_black(), 0);
	lv_obj_set_style_bg_opa(page->root, LV_OPA_COVER, 0);
	lv_obj_update_layout(page->root);
	*width = lv_obj_get_content_width(page->root);
	*height = lv_obj_get_content_height(page->root);
	*pixels = calloc((size_t)*width * (size_t)*height, sizeof **pixels);
	if (!*pixels) { shell_toast("Memory unavailable"); return NULL; }
	lv_obj_t *canvas = lv_canvas_create(page->root);
	lv_canvas_set_buffer(canvas, *pixels, *width, *height, LV_COLOR_FORMAT_XRGB8888);
	lv_obj_add_event_cb(canvas, canvas_freed, LV_EVENT_DELETE, *pixels);
	return canvas;
}

struct options_menu { unsigned count; void *user;void (*release)(void *); void **users; struct page_option items[]; };
static void options_destroy(page_t *p) {struct options_menu *m=p->ctx;if(m->release)m->release(m->user);free(m);}
static void option_selected(lv_event_t *event)
{
	unsigned index = (unsigned)(uintptr_t)lv_event_get_user_data(event);
	page_t *p = page_top(); struct options_menu *menu = p ? p->ctx : NULL;
	if (!menu || p->on_destroy != options_destroy || index >= menu->count) return;
	void (*run)(void *) = menu->items[index].run; void *user = menu->users ? menu->users[index] : menu->user;
	void (*release)(void *)=menu->release;menu->release=NULL;
	void *owned = menu->user;
	page_pop(); if (run) run(user);if(release)release(owned);
}
static void options_open(const struct page_option *items,unsigned count,void *user,void (*release)(void *),void *const *users)
{
	if (!items || !count) {if(release)release(user);return;}
	struct options_menu *menu = calloc(1, sizeof *menu + count * sizeof *items + (users ? count * sizeof *users : 0));
	if (!menu) {if(release)release(user); shell_toast("Memory unavailable"); return; }
	memcpy(menu->items, items, count * sizeof *items); menu->count = count; menu->user = user;menu->release=release;
	if (users) { menu->users = (void **)(menu->items + count); memcpy(menu->users, users, count * sizeof *users); }
	page_t *p = page_push("Options"); if (!p) {if(release)release(user); free(menu); return; }
	p->ctx = menu; p->on_destroy = options_destroy;
	lv_obj_t *list = page_list(p);
	for (unsigned i = 0; i < count; i++) list_item(p, list, items[i].icon, items[i].label, option_selected, (void *)(uintptr_t)i);
	page_set_softkeys(p, "", "Select", "Back");
}
void page_options_owned(const struct page_option *items,unsigned count,void *user,void (*release)(void *)) {options_open(items,count,user,release,NULL);}
void page_options_each(const struct page_option *items,unsigned count,void *const *users) {options_open(items,count,NULL,NULL,users);}

void page_options(const struct page_option *items,unsigned count,void *user) {page_options_owned(items,count,user,NULL);}
void page_options_file(const struct page_option *items,unsigned count,const char *path)
{
 char *copy=path?strdup(path):NULL;if(!copy){shell_toast("File unavailable");return;}
 page_options_owned(items,count,copy,free);
}


lv_obj_t *page_setting_row(page_t *p, lv_obj_t *list, const char *icon, const char *title, bool toggle, lv_obj_t **text_out, lv_obj_t **summary, lv_obj_t **switch_control)
{
    ensure_component_styles();
    lv_obj_t *b = lv_button_create(list);
    page_row_style(b,true);
    lv_obj_add_style(b, &setting_row_style, 0);
    if (page_symbol_drawn(icon)) page_drawn_icon(b, icon, 0);
    else {
        lv_obj_t *ic = lv_label_create(b); lv_label_set_text(ic, icon ? icon : "");
        lv_obj_update_flag(ic, LV_OBJ_FLAG_HIDDEN, !icon);       /* no icon (NULL): the title begins where the page's other titles do */
        page_text_role(ic, PAGE_TEXT_CENTRED);
    }
    lv_obj_set_width(lv_obj_get_child(b, 0), 22);
    lv_obj_t *text = lv_obj_create(b); *text_out=text; lv_obj_remove_style_all(text); lv_obj_set_flex_grow(text, 1);
    lv_obj_set_height(text,LV_SIZE_CONTENT); lv_obj_set_flex_flow(text, LV_FLEX_FLOW_COLUMN); lv_obj_set_style_pad_row(text, 2, 0);
    lv_obj_t *label = lv_label_create(text); lv_label_set_text(label, title);
    lv_obj_set_width(label, lv_pct(100)); lv_label_set_long_mode(label, LV_LABEL_LONG_DOT);
    *summary = lv_label_create(text); lv_obj_set_width(*summary, lv_pct(100));
    lv_obj_set_style_text_font(*summary, &lv_font_montserrat_12, 0); lv_label_set_long_mode(*summary, LV_LABEL_LONG_DOT);
    /* One line each: a long title or summary ends in dots, it never wraps out of the row (stock maxLines 1). */
    lv_obj_set_height(label, lv_font_get_line_height(lv_obj_get_style_text_font(label, LV_PART_MAIN)));
    lv_obj_set_height(*summary, lv_font_get_line_height(&lv_font_montserrat_12));
    if (toggle) {
        *switch_control = lv_switch_create(b); lv_obj_set_size(*switch_control, 30, 17);
        lv_obj_remove_flag(*switch_control, LV_OBJ_FLAG_CLICKABLE);
        lv_obj_set_style_bg_color(*switch_control, lv_color_hex(0x647083), LV_PART_MAIN);
        lv_obj_set_style_bg_color(*switch_control, lv_color_hex(FLIP_ACCENT_HEX), LV_PART_INDICATOR | LV_STATE_CHECKED);
        lv_obj_set_style_bg_color(*switch_control, lv_color_hex(0x0b0e12), LV_PART_KNOB | LV_STATE_CHECKED);
    }
    return b;
}
/* The row is as high as its text, never lower than it was made (a set height: LVGL centres nothing in a row that is
 * as high as its content but held up by a minimum). Two lines of summary fit the row's own height. */
static void summary_resized(lv_event_t *e)
{
    lv_obj_t *text = lv_event_get_target(e), *row = lv_obj_get_parent(text);
    int32_t needed = lv_obj_get_height(text) + 6, least = lv_obj_get_style_min_height(row, 0);
    lv_obj_set_height(row, needed > least ? needed : least);
}
lv_obj_t *page_row_summary(lv_obj_t *row) { return lv_obj_get_child(lv_obj_get_child(row, 1), 1); }
void page_summary_whole(lv_obj_t *summary)
{
    lv_obj_t *text = lv_obj_get_parent(summary), *row = lv_obj_get_parent(text);
    lv_label_set_long_mode(summary, LV_LABEL_LONG_WRAP); lv_obj_set_height(summary, LV_SIZE_CONTENT);
    lv_obj_set_style_min_height(row, lv_obj_get_style_height(row, 0), 0); lv_obj_set_style_pad_ver(row, 3, 0);
    lv_obj_add_event_cb(text, summary_resized, LV_EVENT_SIZE_CHANGED, NULL);
}

enum { WIFI_MARK_SECURED=4 };          /* with the level (0..3) in the drawing's user data */
static void wifi_strength_draw(lv_event_t *event)
{
 lv_obj_t *icon=lv_event_get_target(event);lv_area_t box;lv_obj_get_coords(icon,&box);
 lv_layer_t *layer=lv_event_get_layer(event);unsigned mark=(unsigned)(uintptr_t)lv_event_get_user_data(event);
 unsigned level=mark&3;bool secured=mark&WIFI_MARK_SECURED;
 lv_color_t color=lv_obj_get_style_text_color(icon,0);
 for(unsigned i=1;i<=3;i++) {
  lv_draw_arc_dsc_t arc;lv_draw_arc_dsc_init(&arc);arc.color=color;arc.width=2;arc.rounded=1;
  arc.center=(lv_point_t){box.x1+11,box.y1+15};arc.radius=i*3+1;
  arc.start_angle=225;arc.end_angle=315;arc.opa=i<=level?LV_OPA_COVER:LV_OPA_30;
  lv_draw_arc(layer,&arc);
 }
 lv_draw_rect_dsc_t dot;lv_draw_rect_dsc_init(&dot);dot.bg_color=color;dot.bg_opa=LV_OPA_COVER;dot.radius=LV_RADIUS_CIRCLE;
 lv_area_t pixel={box.x1+10,box.y1+14,box.x1+12,box.y1+16};lv_draw_rect(layer,&dot,&pixel);
 if(secured) {       /* a padlock at the mark's lower right, as stock's signal marks carry for a secured network */
  lv_draw_rect_dsc_t body;lv_draw_rect_dsc_init(&body);body.bg_color=color;body.bg_opa=LV_OPA_COVER;body.radius=1;
  lv_area_t block={box.x1+15,box.y1+12,box.x1+21,box.y1+17};lv_draw_rect(layer,&body,&block);
  lv_draw_arc_dsc_t shackle;lv_draw_arc_dsc_init(&shackle);shackle.color=color;shackle.width=1;
  shackle.center=(lv_point_t){box.x1+18,box.y1+12};shackle.radius=3;shackle.start_angle=180;shackle.end_angle=360;
  lv_draw_arc(layer,&shackle);
 }
}
/* A row icon that no symbol font has (airplane): the stock picture drawn in the label's own colour, so it follows
 * the theme and focus like the symbol icons around it (also the volume panel's mode mark). */
static void row_image_draw(lv_event_t *event)
{
 lv_obj_t *icon=lv_event_get_target(event);const lv_image_dsc_t *image=lv_event_get_user_data(event);
 lv_area_t box;lv_obj_get_coords(icon,&box);
 lv_coord_t x=box.x1+(lv_area_get_width(&box)-(lv_coord_t)image->header.w)/2,y=box.y1+(lv_area_get_height(&box)-(lv_coord_t)image->header.h)/2;
 lv_area_t area={x,y,x+(lv_coord_t)image->header.w-1,y+(lv_coord_t)image->header.h-1};
 lv_draw_image_dsc_t draw;lv_draw_image_dsc_init(&draw);draw.src=image;
 draw.recolor=lv_obj_get_style_text_color(icon,0);draw.recolor_opa=LV_OPA_COVER;
 lv_draw_image(lv_event_get_layer(event),&draw,&area);
}
void page_row_image_icon(lv_obj_t *row,const lv_image_dsc_t *image)
{
 lv_obj_t *icon=lv_obj_get_child(row,0);lv_obj_set_size(icon,22,18);
 lv_obj_add_event_cb(icon,row_image_draw,LV_EVENT_DRAW_MAIN,(void *)image);
}
lv_obj_t *page_wifi_row(page_t *p,lv_obj_t *list,const char *name,const char *summary,int dbm,bool secured,lv_event_cb_t clicked,void *user)
{
 lv_obj_t *text,*sub;
 lv_obj_t *row=page_setting_row(p,list,"",name,false,&text,&sub,NULL);
 lv_label_set_text(sub,summary);if(!summary[0])lv_obj_add_flag(sub,LV_OBJ_FLAG_HIDDEN);
 lv_obj_t *icon=lv_obj_get_child(row,0);lv_obj_set_size(icon,22,18);
 unsigned level=dbm<=-88?0:dbm>=-55?3:(dbm+88)*3/33;
 lv_obj_add_event_cb(icon,wifi_strength_draw,LV_EVENT_DRAW_MAIN,(void *)(uintptr_t)(level|(secured?WIFI_MARK_SECURED:0)));
 page_add_focusable(p,row);lv_obj_add_event_cb(row,clicked,LV_EVENT_CLICKED,user);return row;
}

bool page_id_valid(const char *id)
{
 size_t length=strlen(id);
 return (length==32 || length==64) && strspn(id,"0123456789abcdef")==length;
}

bool page_fields_n(char *row, char **field, int count, bool check_id)
{
	field[0] = row;
	for (int i = 1; i < count; i++) {
		char *tab = strchr(field[i - 1], '\t');
		if (!tab) return false;
		*tab = 0; field[i] = tab + 1;
	}
	if (strchr(field[count - 1], '\t')) return false;
	for (int i = 0; i < count; i++) {
		char *out = field[i];
		for (char *in = field[i]; *in; in++) {
			if (*in == '\\' && in[1]) {
				in++;
				*out++ = *in == 'n' ? '\n' : *in == 'r' ? '\r' : *in == 't' ? '\t' : *in;
			} else *out++ = *in;
		}
		*out = 0;
	}
	return !check_id || page_id_valid(field[0]);
}
bool page_fields(char *row, char **field, bool check_id) { return page_fields_n(row, field, 6, check_id); }

/* Filter serialized records before rendering. A collection adapter pages its source until EOF or100 matches;
 * this bounded accumulator is shared by Messages and Call history. Names resolve through the contacts book. */
lv_timer_t *timer_once(lv_timer_t **slot, uint32_t ms, lv_timer_cb_t cb, void *user)
{
	if (*slot) { lv_timer_delete(*slot); *slot = NULL; }
	if (!ms) return NULL;
	*slot = lv_timer_create(cb, ms, user);
	if (*slot) lv_timer_set_repeat_count(*slot, 1);
	return *slot;
}
static void field_fit(lv_event_t *e)
{
	lv_obj_t *field = lv_event_get_target(e);
	int pad = (int)(intptr_t)lv_event_get_user_data(e);          /* the field's vertical padding at the large size */
	size_t length = strlen(lv_textarea_get_text(field));
	const lv_font_t *large = &lv_font_montserrat_28,
	                *font = length <= 12 ? large : length <= 17 ? &lv_font_montserrat_20 : &lv_font_montserrat_16;
	if (lv_obj_get_style_text_font(field, 0) == font) return;
	int spare = lv_font_get_line_height(large) - lv_font_get_line_height(font);
	lv_obj_set_style_text_font(field, font, 0);
	lv_obj_set_style_pad_top(field, pad + spare / 2, 0); lv_obj_set_style_pad_bottom(field, pad + spare - spare / 2, 0);
}
/* Single-line readouts use the largest supplied font that fits the complete display text. Keep the largest
 * font's row height, so entering an operator or changing the sign never moves the rows below it. Fonts are
 * supplied largest first; labels retain their alignment and theme roles. If none fits, the smallest clips. */
void page_text_fit(lv_obj_t *label, const char *text, const lv_font_t *const *fonts, unsigned count)
{
	if (!label || !text || !fonts || !count) return;
	for (unsigned i = 0; i < count; i++) if (!fonts[i]) return;
	lv_obj_update_layout(lv_obj_get_parent(label));
	int32_t width = lv_obj_get_content_width(label);
	const lv_font_t *font = fonts[count - 1];
	for (unsigned i = 0; i < count; i++) {
		lv_point_t size;
		lv_text_get_size(&size, text, fonts[i], lv_obj_get_style_text_letter_space(label, LV_PART_MAIN),
		                 0, LV_COORD_MAX, LV_TEXT_FLAG_NONE);
		if (size.x <= width) { font = fonts[i]; break; }
	}
	lv_obj_set_height(label, lv_font_get_line_height(fonts[0]));
	lv_label_set_long_mode(label, LV_LABEL_LONG_CLIP);
	lv_obj_set_style_text_font(label, font, LV_PART_MAIN);
	lv_label_set_text(label, text);
}
void page_field_fit(lv_obj_t *field)
{
	/* the padding travels with the callback: the field's own user data belongs to its input mode */
	lv_obj_add_event_cb(field, field_fit, LV_EVENT_VALUE_CHANGED, (void *)(intptr_t)lv_obj_get_style_pad_top(field, 0));
}
bool page_scroll_step(lv_obj_t *area, int step)
{
	lv_obj_update_layout(area);
	lv_point_t end; lv_obj_get_scroll_end(area, &end);
	int32_t last = lv_obj_get_scroll_y(area) + lv_obj_get_scroll_bottom(area), target = end.y + step;
	if (target > last) target = last;
	if (target < 0) target = 0;
	if (target == end.y) return false;
	lv_obj_scroll_to_y(area, target, LV_ANIM_ON);
	return true;
}
/* ---- marks in a text: its links underlined, and a stretch of it chosen (a link, words to copy) */
struct text_marks { int width; unsigned rows; struct link_row { int x, y, width; } *row; unsigned count; struct span link[]; };
static uint32_t letter_at(const lv_obj_t *label, size_t byte) { return lv_text_encoded_get_char_id(lv_label_get_text(label), (uint32_t)byte); }
/* Where the lines go: one under each row of a link. Found again when the label has another width. */
static void links_place(lv_obj_t *label, struct text_marks *m)
{
	const char *all = lv_label_get_text(label); const lv_font_t *font = lv_obj_get_style_text_font(label, 0);
	int height = lv_font_get_line_height(font);
	m->width = lv_obj_get_content_width(label); m->rows = 0;
	for (unsigned i = 0; i < m->count; i++) {
		uint32_t to = letter_at(label, m->link[i].end), byte = (uint32_t)m->link[i].start;
		struct link_row *row = NULL;
		for (uint32_t c = letter_at(label, m->link[i].start); c < to; c++) {
			lv_point_t at; lv_label_get_letter_pos(label, c, &at);
			if (!row || at.y + height - 2 != row->y) {
				struct link_row *more = realloc(m->row, (m->rows + 1) * sizeof *more);
				if (!more) return;
				m->row = more; row = &more[m->rows++]; *row = (struct link_row){.x = at.x, .y = at.y + height - 2};
			}
			uint32_t letter = lv_text_encoded_next(all, &byte);
			row->width = at.x + lv_font_get_glyph_width(font, letter, 0) - row->x;
		}
	}
}
static void links_drawn(lv_event_t *event)
{
	struct text_marks *m = lv_event_get_user_data(event);
	lv_obj_t *label = lv_event_get_current_target(event); lv_area_t text; lv_obj_get_content_coords(label, &text);
	if (m->width != lv_obj_get_content_width(label)) links_place(label, m);
	lv_draw_rect_dsc_t line; lv_draw_rect_dsc_init(&line); line.bg_color = lv_color_hex(shell_dark_mode() ? FLIP_ACCENT_HEX : FLIP_ACCENT_LIGHT_HEX);
	for (unsigned i = 0; i < m->rows; i++) {
		int x = text.x1 + m->row[i].x, y = text.y1 + m->row[i].y;
		lv_draw_rect(lv_event_get_layer(event), &line, &(lv_area_t){x, y, x + m->row[i].width - 1, y});
	}
}
static void links_freed(lv_event_t *event) { struct text_marks *m = lv_event_get_user_data(event); free(m->row); free(m); }
unsigned page_text_links(lv_obj_t *label)
{
	const char *text = lv_label_get_text(label); struct span s; unsigned count = 0;
	for (size_t from = 0; count < PAGE_LINKS_MAX && text_link(text, from, &s); from = s.end) count++;
	struct text_marks *m = count ? malloc(sizeof *m + count * sizeof *m->link) : NULL;
	if (!m) return 0;
	*m = (struct text_marks){.width = -1};
	for (size_t from = 0; m->count < count && text_link(text, from, &s); from = s.end) m->link[m->count++] = s;
	lv_obj_add_event_cb(label, links_drawn, LV_EVENT_DRAW_MAIN_END, m); lv_obj_add_event_cb(label, links_freed, LV_EVENT_DELETE, m);
	return count;
}
bool page_text_link(lv_obj_t *label, unsigned index, struct span *link)
{
	for (size_t from = 0; text_link(lv_label_get_text(label), from, link); from = link->end) if (!index--) return true;
	return false;
}
void page_text_mark(lv_obj_t *label, const struct span *chosen)
{
	if (chosen) {
		ensure_component_styles(); lv_obj_remove_style(label, &text_chosen_style, LV_PART_SELECTED); lv_obj_add_style(label, &text_chosen_style, LV_PART_SELECTED);
	}
	lv_label_set_text_selection_start(label, chosen ? letter_at(label, chosen->start) : LV_DRAW_LABEL_NO_TXT_SEL);
	lv_label_set_text_selection_end(label, chosen ? letter_at(label, chosen->end) : LV_DRAW_LABEL_NO_TXT_SEL);
	lv_obj_invalidate(label);
}
int page_text_top(lv_obj_t *label, size_t byte, int *x)
{
	lv_point_t at; lv_label_get_letter_pos(label, letter_at(label, byte), &at);
	if (x) *x = at.x;
	return at.y;
}
int page_text_line(lv_obj_t *label) { return lv_font_get_line_height(lv_obj_get_style_text_font(label, 0)) + lv_obj_get_style_text_line_space(label, 0); }
size_t page_text_at(lv_obj_t *label, int x, int y)
{
	return lv_text_encoded_get_byte_id(lv_label_get_text(label), lv_label_get_letter_on(label, &(lv_point_t){x, y}, false));
}
bool page_text_visible(lv_obj_t *label, struct span s, lv_obj_t *area, bool scroll)
{
	lv_area_t text, view;
	lv_obj_update_layout(area); lv_obj_get_content_coords(label, &text); lv_obj_get_coords(area, &view);
	int height = lv_font_get_line_height(lv_obj_get_style_text_font(label, 0));
	int top = text.y1 + page_text_top(label, s.start, NULL) - view.y1, bottom = text.y1 + page_text_top(label, s.end - 1, NULL) + height - view.y2;
	if (top >= 0 && bottom <= 0) return true;
	if (scroll) lv_obj_scroll_by_bounded(area, 0, top < 0 ? 4 - top : -bottom - 4, LV_ANIM_OFF);
	return false;
}

int page_focused_row(page_t *p, const void *rows, unsigned count, size_t stride, size_t object_offset)
{
	lv_obj_t *focused = p ? lv_group_get_focused(p->group) : NULL;
	for (unsigned i = 0; focused && i < count; i++)
		if (*(lv_obj_t *const *)((const char *)rows + i * stride + object_offset) == focused) return (int)i;
	return -1;
}
void page_search_scan_reset(struct page_search_scan *scan) { free(scan->rows); *scan=(struct page_search_scan){0}; }
void page_search_restart(struct page_search_scan *scan, void *owner, bool *canceling)
{
 *canceling=true;job_cancel_user(owner);*canceling=false;page_search_scan_reset(scan);
}
int page_search_collect_rows(const char *digits,const char *output,struct page_search_scan *scan,bool text_only)
{
 unsigned count=0;const char *start=output,*end;bool kept=false;
 while((end=strchr(start,'\n'))) {
  size_t n=(size_t)(end-start);char *copy=strndup(start,n),*field[6];count++;
  if(!copy)return -1;
  bool row=page_fields(copy,field,true),part=row && text_only && !strcmp(field[1],"part");
  if(row && !part) kept=false;
  if(row && (part ? kept : scan->matches<100 &&
     (text_only ? page_search_matches(field[5],digits) :
      page_search_matches(contacts_name(field[4]),digits) || page_search_matches(field[4],digits) || page_search_matches(field[5],digits)))) {
   if(scan->bytes+n+2>4*1024*1024){free(copy);return -1;}
   char *grown=realloc(scan->rows,scan->bytes+n+2);if(!grown){free(copy);return -1;}
   scan->rows=grown;memcpy(grown+scan->bytes,start,n+1);scan->bytes+=n+1;grown[scan->bytes]=0;
   if(!part){(scan->matches)++;kept=true;}
  }
  free(copy);start=end+1;
 }
 return (int)count;
}
int page_search_collect(const char *digits,const char *output,struct page_search_scan *scan)
{
 return page_search_collect_rows(digits,output,scan,false);
}

void page_set_opacity(void *part,int32_t opacity){lv_obj_set_style_opa(part,(lv_opa_t)opacity,0);}   /* an animation's step */
/* A transient heads-up and conversation row use the same sender/preview hierarchy. */
lv_obj_t *page_notice_card(lv_obj_t *parent,const char *sender,const char *preview)
{
 lv_obj_t *card=lv_obj_create(parent);lv_obj_remove_style_all(card);
 lv_obj_set_size(card,SCR_W-16,LV_SIZE_CONTENT);lv_obj_set_pos(card,8,24);
 lv_obj_set_style_pad_all(card,12,0);lv_obj_set_style_pad_row(card,6,0);
 lv_obj_set_style_bg_color(card,lv_color_hex(0x182334),0);lv_obj_set_style_bg_opa(card,LV_OPA_COVER,0);
 lv_obj_set_style_border_width(card,1,0);lv_obj_set_style_border_color(card,lv_color_hex(FLIP_ACCENT_HEX),0);
 lv_obj_set_style_radius(card,8,0);lv_obj_set_style_text_color(card,lv_color_white(),0);
 lv_obj_set_flex_flow(card,LV_FLEX_FLOW_COLUMN);lv_obj_remove_flag(card,LV_OBJ_FLAG_CLICKABLE|LV_OBJ_FLAG_SCROLLABLE);
 lv_obj_t *name=page_label(card,sender,&lv_font_montserrat_16);lv_obj_set_height(name,lv_font_montserrat_16.line_height);lv_label_set_long_mode(name,LV_LABEL_LONG_DOT);
 lv_obj_t *body=page_label(card,preview,NULL);lv_obj_set_style_max_height(body,2*lv_obj_get_style_text_font(body,0)->line_height,0);
 lv_label_set_long_mode(body,LV_LABEL_LONG_DOT);return card;
}
void page_row_time(lv_obj_t *row,const char *time,int max_width)
{
 lv_obj_t *stamp=lv_label_create(row);
 lv_obj_set_style_text_font(stamp,&lv_font_montserrat_12,0);
 int letter_space=lv_obj_get_style_text_letter_space(stamp,0);
 int width=lv_text_get_width(time,strlen(time),&lv_font_montserrat_12,letter_space);
 lv_obj_set_width(stamp,LV_MIN(width,max_width));
 lv_label_set_long_mode(stamp,LV_LABEL_LONG_DOT);
 lv_obj_set_style_text_opa(stamp,LV_OPA_70,0);
 lv_label_set_text(stamp,time);
}

static void message_unread_draw(lv_event_t *event)
{
 lv_obj_t *mark=lv_event_get_target(event);
 lv_area_t box;
 lv_obj_get_coords(mark,&box);
 int y=(box.y1+box.y2)/2;
 lv_area_t area={box.x1,y-2,box.x1+4,y+2};
 lv_draw_rect_dsc_t dot;
 lv_draw_rect_dsc_init(&dot);
 dot.bg_color=lv_obj_get_style_text_color(mark,0);
 dot.bg_opa=LV_OPA_COVER;
 dot.radius=LV_RADIUS_CIRCLE;
 lv_draw_rect(lv_event_get_layer(event),&dot,&area);
}

lv_obj_t *page_message_row(page_t *p,lv_obj_t *list,const char *sender,const char *preview,const char *time,bool unread,const char *mark,lv_event_cb_t clicked,void *user)
{return page_notice_row(p,list,LV_SYMBOL_ENVELOPE,sender,preview,time,unread,mark,clicked,user);}
lv_obj_t *page_notice_row(page_t *p,lv_obj_t *list,const char *icon,const char *sender,const char *preview,const char *time,bool unread,const char *mark,lv_event_cb_t clicked,void *user)
{
 lv_obj_t *text,*summary;
 lv_obj_t *row=page_setting_row(p,list,icon,sender,false,&text,&summary,NULL);
 lv_obj_t *name=lv_obj_get_child(text,0),*header=lv_obj_create(text);
 lv_obj_remove_style_all(header);
 lv_obj_set_size(header,lv_pct(100),LV_SIZE_CONTENT);
 lv_obj_set_flex_flow(header,LV_FLEX_FLOW_ROW);
 lv_obj_set_style_pad_column(header,6,0);
 lv_obj_move_to_index(header,0);
 lv_obj_set_parent(name,header);
 lv_obj_set_width(name,0);
 lv_obj_set_flex_grow(name,1);
 lv_label_set_text(summary,preview);
 if (mark && mark[0]) {                    /* "Alex Rivera, Draft": the name keeps its place, the mark follows it */
  /* measured, not content-sized: a dotted label sized to its content measures its own dots */
  char named[160];snprintf(named,sizeof named,"%s,",sender);lv_point_t size;
  lv_text_get_size(&size,named,lv_obj_get_style_text_font(name,0),0,0,LV_COORD_MAX,LV_TEXT_FLAG_NONE);
  lv_obj_set_flex_grow(name,0);lv_obj_set_width(name,size.x<130?size.x:130);lv_label_set_text(name,named);   /* of 234: the mark and the time keep room */
  lv_obj_t *after=lv_label_create(header);lv_label_set_text(after,mark);lv_obj_set_flex_grow(after,1);
  lv_obj_set_style_text_font(after,lv_obj_get_style_text_font(name,0),0);
  lv_label_set_long_mode(after,LV_LABEL_LONG_CLIP);page_text_role(after,PAGE_TEXT_ALERT);
 }
 if (unread) {
  lv_obj_t *mark=lv_obj_create(header);
  lv_obj_remove_style_all(mark);
  lv_obj_set_size(mark,5,lv_font_montserrat_12.line_height);
  lv_obj_remove_flag(mark,LV_OBJ_FLAG_CLICKABLE|LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_add_event_cb(mark,message_unread_draw,LV_EVENT_DRAW_MAIN,NULL);
 }
 page_row_time(header,time,64);
 if (unread) lv_obj_set_style_text_opa(lv_obj_get_child(header,-1),LV_OPA_COVER,0);
 page_add_focusable(p,row);
 lv_obj_add_event_cb(row,clicked,LV_EVENT_CLICKED,user);
 return row;
}

/* ---- multi-select on a list of rows whose first child is the icon (page_setting_row, page_notice_row) ----
 * As the choice lists mark the chosen one: in select mode a row's icon place is empty, or a tick when selected; the
 * state is the row's PAGE_SELECTED flag (not LV_STATE_CHECKED: the theme would colour the row). `icon` is what the
 * rows show again when the mode ends. */
#define PAGE_SELECTED LV_OBJ_FLAG_USER_3
#define PAGE_UNSELECTABLE LV_OBJ_FLAG_USER_4     /* a row the mode leaves alone (a folder, More, Previous) */
#define PAGE_PICTURE LV_OBJ_FLAG_USER_4          /* on a row's leading picture (not an icon): the tick goes at the end */
void page_select_exclude(lv_obj_t *row) { lv_obj_add_flag(row, PAGE_UNSELECTABLE); }
static const char select_tick_tag;                  /* user data of a tick added at a row's end */
static void select_mark(lv_obj_t *row, const char *text)
{
	lv_obj_t *icon = lv_obj_get_child(row, 0);
	if (icon && lv_obj_check_type(icon, &lv_label_class) && !lv_obj_has_flag(icon, PAGE_PICTURE)) { lv_label_set_text(icon, text); return; }
	if (icon && lv_obj_check_type(icon, &lv_image_class) && !lv_obj_has_flag(icon, PAGE_PICTURE)) {
		lv_image_set_src(icon, text); return;                                   /* list_item's icon */
	}
	/* a picture in the icon's place (a photo's row) stays: the tick goes at the row's end */
	lv_obj_t *last = lv_obj_get_child(row, -1);
	bool has = last && lv_obj_get_user_data(last) == (void *)&select_tick_tag;
	bool tick = text && !strcmp(text, LV_SYMBOL_OK);
	if (tick && !has) {
		lv_obj_t *mark = lv_label_create(row); lv_label_set_text(mark, LV_SYMBOL_OK); lv_obj_set_user_data(mark, (void *)&select_tick_tag);
		if (lv_obj_get_style_layout(row, 0) != LV_LAYOUT_NONE) return;     /* a row: the last flex child, the name shortens */
		/* a tile (a photo in a grid): a badge in its corner, readable on any picture */
		lv_obj_add_flag(mark, LV_OBJ_FLAG_IGNORE_LAYOUT);
		lv_obj_set_style_bg_color(mark, lv_color_hex(FLIP_ACCENT_HEX), 0); lv_obj_set_style_bg_opa(mark, LV_OPA_COVER, 0);
		lv_obj_set_style_text_color(mark, lv_color_white(), 0); lv_obj_set_style_radius(mark, LV_RADIUS_CIRCLE, 0);
		lv_obj_set_style_pad_all(mark, 3, 0); lv_obj_align(mark, LV_ALIGN_TOP_RIGHT, -3, 3);
	}
	else if (!tick && has) lv_obj_delete(last);
}
/* every row of the list (its clickable children): `set` 1 selects, 0 clears, -1 clears and shows `icon` */
static void select_rows(lv_obj_t *list, int set, const char *icon)
{
	for (uint32_t i = 0; i < lv_obj_get_child_count(list); i++) {
		lv_obj_t *row = lv_obj_get_child(list, (int32_t)i);
		if (!lv_obj_has_flag(row, LV_OBJ_FLAG_CLICKABLE) || lv_obj_has_flag(row, PAGE_UNSELECTABLE)) continue;
		if (set == 1) lv_obj_add_flag(row, PAGE_SELECTED); else lv_obj_remove_flag(row, PAGE_SELECTED);
		select_mark(row, set == 1 ? LV_SYMBOL_OK : set == 0 ? "" : icon);
	}
}
void page_select_mode(lv_obj_t *list, bool on, const char *icon) { select_rows(list, on ? 0 : -1, icon); }
bool page_select_toggle(lv_obj_t *row)
{
	if (lv_obj_has_flag(row, PAGE_UNSELECTABLE)) return false;
	bool on = !lv_obj_has_flag(row, PAGE_SELECTED);
	if (on) lv_obj_add_flag(row, PAGE_SELECTED); else lv_obj_remove_flag(row, PAGE_SELECTED);
	select_mark(row, on ? LV_SYMBOL_OK : "");
	return on;
}
void page_select_all(lv_obj_t *list, bool on) { select_rows(list, on ? 1 : 0, NULL); }
bool page_select_any_unselected(lv_obj_t *list)
{
	for (uint32_t i = 0; i < lv_obj_get_child_count(list); i++) {
		lv_obj_t *row = lv_obj_get_child(list, (int32_t)i);
		if (lv_obj_has_flag(row, LV_OBJ_FLAG_CLICKABLE) && !lv_obj_has_flag(row, PAGE_UNSELECTABLE) && !page_is_selected(row)) return true;
	}
	return false;
}
void page_select_options(lv_obj_t *list, void (*all)(void *), const struct page_option *extra, void (*del)(void *), void *user)
{
	struct page_option items[3]; unsigned n = 0;
	items[n++] = (struct page_option){LV_SYMBOL_OK, page_select_any_unselected(list) ? "Select all" : "Deselect all", all};
	if (extra) items[n++] = *extra;
	items[n++] = (struct page_option){LV_SYMBOL_TRASH, "Delete", del};
	page_options(items, n, user);
}
/* what is selected, by id, kept while a list is rebuilt (its rows come and go; the ids stay) */
bool page_picks_has(const struct page_picks *s, const char *id)
{
	for (unsigned i = 0; i < s->n; i++) if (!strcmp(s->id[i], id)) return true;
	return false;
}
bool page_picks_set(struct page_picks *s, const char *id, bool on)
{
	for (unsigned i = 0; i < s->n; i++)
		if (!strcmp(s->id[i], id)) { if (!on) memmove(s->id[i], s->id[i + 1], (s->n-- - i - 1) * sizeof s->id[0]); return true; }
	if (!on) return true;
	if (s->n >= PAGE_PICKS || strlen(id) >= sizeof s->id[0]) return false;   /* never a cut id: it would match nothing */
	strcpy(s->id[s->n++], id);
	return true;
}
bool page_pick_toggle(struct page_picks *s, lv_obj_t *row, const char *id)
{
	bool on = page_select_toggle(row);
	if (page_picks_set(s, id, on)) return on;
	page_select_toggle(row);                              /* not kept: not shown as kept either */
	shell_toast(s->n >= PAGE_PICKS ? "Selection full" : "Cannot select");
	return false;
}
void page_picks_all(struct page_picks *s, const void *items, unsigned count, size_t size, size_t row_at, size_t id_at)
{
	bool all = false;
	for (unsigned i = 0; i < count && !all; i++) {
		lv_obj_t *row = *(lv_obj_t *const *)((const char *)items + i * size + row_at);
		all = row && !lv_obj_has_flag(row, PAGE_UNSELECTABLE) && !page_is_selected(row);
	}
	bool full = false;
	for (unsigned i = 0; i < count; i++) {
		lv_obj_t *row = *(lv_obj_t *const *)((const char *)items + i * size + row_at);
		const char *id = *(char *const *)((const char *)items + i * size + id_at);
		if (!row || !id || lv_obj_has_flag(row, PAGE_UNSELECTABLE)) continue;
		bool on = all && page_picks_set(s, id, true);
		if (all && !on) full = true;
		if (!all) page_picks_set(s, id, false);
		if (on) lv_obj_add_flag(row, PAGE_SELECTED); else lv_obj_remove_flag(row, PAGE_SELECTED);
		select_mark(row, on ? LV_SYMBOL_OK : "");
	}
	if (full) shell_toast("Selection full");
}
bool page_is_selected(lv_obj_t *row) { return row && lv_obj_has_flag(row, PAGE_SELECTED); }
unsigned page_selected(lv_obj_t *list, unsigned *indexes, unsigned max, unsigned *rows)
{
	unsigned n = 0, all = 0;
	for (uint32_t i = 0; i < lv_obj_get_child_count(list); i++) {
		lv_obj_t *row = lv_obj_get_child(list, (int32_t)i);
		if (!lv_obj_has_flag(row, LV_OBJ_FLAG_CLICKABLE)) continue;
		if (lv_obj_has_flag(row, PAGE_SELECTED) && n < max) indexes[n++] = all;
		all++;
	}
	if (rows) *rows = all;
	return n;
}

/* ---- pictures shown on their own (viewer, camera, Gallery) ---- */
void page_picture_surface(page_t *page,bool visible)
{
	lv_obj_t *root=page->root;
	if (visible) {
		lv_obj_set_style_bg_color(root,lv_color_black(),0);
		lv_obj_set_style_bg_opa(root,LV_OPA_COVER,0);
		page_text_role(root,PAGE_TEXT_ON_BLACK);
	} else {
		lv_obj_remove_local_style_prop(root,LV_STYLE_BG_COLOR,0);
		lv_obj_remove_local_style_prop(root,LV_STYLE_BG_OPA,0);
		lv_obj_remove_local_style_prop(root,LV_STYLE_TEXT_COLOR,0);
	}
}
lv_obj_t *page_picture(lv_obj_t *parent, int width, int height, const lv_image_dsc_t *image, bool zoom)
{
	if (zoom) {
		parent = lv_obj_create(parent);
		lv_obj_set_size(parent, width, height); lv_obj_set_style_pad_all(parent, 0, 0);
		lv_obj_set_style_border_width(parent, 0, 0); lv_obj_set_style_bg_color(parent, lv_color_black(), 0);
		lv_obj_set_style_anim_duration(parent, 140, 0);
	}
	lv_obj_t *picture = lv_image_create(parent);
	if (image) lv_image_set_src(picture, image);
	lv_obj_set_size(picture, width, height);
	if (zoom) lv_image_set_inner_align(picture, LV_IMAGE_ALIGN_STRETCH);
	return picture;
}

static void photo_deleted(lv_event_t *event)
{
	lv_image_dsc_t *image = lv_event_get_user_data(event);
	free((void *)image->data); free(image);
}
lv_obj_t *page_photo(lv_obj_t *parent, const char *path, unsigned side, bool centred)
{
	lv_image_dsc_t *image = calloc(1, sizeof *image);
	if (!image || !media_raw_read(path, side, image)) { free(image); return NULL; }
	lv_obj_t *band = NULL;
	if (centred) {                      /* a full-width band with the photo in its middle, on a left-aligned page */
		band = lv_obj_create(parent); lv_obj_remove_style_all(band);
		lv_obj_set_size(band, lv_pct(100), LV_SIZE_CONTENT); lv_obj_set_style_pad_top(band, 8, 0);
		parent = band;
	}
	lv_obj_t *picture = page_picture(parent, (int)side, (int)side, image, false);
	lv_obj_add_event_cb(picture, photo_deleted, LV_EVENT_DELETE, image);
	if (band) lv_obj_align(picture, LV_ALIGN_TOP_MID, 0, 0);
	return band ? band : picture;
}
/* A stock pictogram (a square BGRA file, as page_photo reads it) centred in a full-width band and drawn in the text
 * colour, as a row's stock icon is, so it follows the theme: a regulatory mark under the E-Label. NULL if none. */
lv_obj_t *page_mark(lv_obj_t *parent, const char *path, unsigned side)
{
	lv_obj_t *band = page_photo(parent, path, side, true);
	if (!band) return NULL;
	lv_obj_t *picture = lv_obj_get_child(band, 0);
	lv_obj_set_style_image_opa(picture, LV_OPA_TRANSP, 0);        /* its own drawing: row_image_draw's, recoloured */
	lv_obj_add_event_cb(picture, row_image_draw, LV_EVENT_DRAW_MAIN, (void *)lv_image_get_src(picture));
	return band;
}

/* ---- a text file read a window at a time (Files' text viewer, Legal info's licences) ---- */
struct text_file { char *path; off_t start, end, size; off_t *before; unsigned depth, room; };
static void text_file_deleted(lv_event_t *event)
{
	struct text_file *file = lv_event_get_user_data(event);
	free(file->path); free(file->before); free(file);
}
/* The window from file->start into the label: at most PAGE_TEXT_WINDOW bytes, ending at a line's end (or, in a line
 * longer than a window, before the character the window would split) when more of the file follows; control
 * characters but the line break shown as spaces. False: the file cannot be read (or ends before the window). */
static bool text_file_window(lv_obj_t *label, struct text_file *file)
{
	int fd = open(file->path, O_RDONLY | O_CLOEXEC);
	struct stat info; char *text = malloc(PAGE_TEXT_WINDOW + 1); ssize_t n = -1;
	if (fd >= 0 && text && !fstat(fd, &info) && S_ISREG(info.st_mode)) { file->size = info.st_size; n = pread(fd, text, PAGE_TEXT_WINDOW, file->start); }
	if (fd >= 0) close(fd);
	if (n < 0 || (n == 0 && file->start)) { free(text); return false; }
	size_t cut = (size_t)n;
	if (file->start + n < file->size) {
		while (cut && text[cut - 1] != '\n') cut--;
		if (!cut) {                                    /* no line's end in the window: before its last character */
			cut = (size_t)n - 1;
			while (cut && ((unsigned char)text[cut] & 0xC0) == 0x80) cut--;
			if (!cut) cut = (size_t)n;
		}
	}
	for (size_t i = 0; i < cut; i++) if ((unsigned char)text[i] < 32 && text[i] != '\n') text[i] = ' ';
	text[cut] = 0; file->end = file->start + (off_t)cut;
	lv_label_set_text(label, text); free(text);
	return true;
}
lv_obj_t *page_text_file(lv_obj_t *parent, const char *path)
{
	struct text_file *file = calloc(1, sizeof *file);
	lv_obj_t *label = file && (file->path = strdup(path)) ? page_label(parent, "", NULL) : NULL;
	bool read = label && text_file_window(label, file);
	if (read && file->size) {
		lv_obj_set_user_data(label, file);
		lv_obj_add_event_cb(label, text_file_deleted, LV_EVENT_DELETE, file);
		return label;
	}
	if (label) lv_obj_delete(label);
	if (file) free(file->path);
	free(file);
	page_empty(parent, read ? "No text" : "Text unavailable");
	return NULL;
}
bool page_text_file_scroll(lv_obj_t *reader, int step)
{
	if (!reader) return false;
	lv_obj_t *area = lv_obj_get_parent(reader);
	if (page_scroll_step(area, step)) return true;
	struct text_file *file = lv_obj_get_user_data(reader);
	off_t start = file->start;
	if (step > 0 && file->end < file->size) {        /* on into the next window, from its top */
		if (file->depth == file->room) {
			unsigned room = file->room ? file->room * 2 : 16;
			off_t *grown = realloc(file->before, room * sizeof *grown);
			if (!grown) return false;
			file->before = grown; file->room = room;
		}
		file->before[file->depth++] = start; file->start = file->end;
	} else if (step < 0 && file->depth) file->start = file->before[--file->depth];   /* back, from its bottom */
	else return false;
	if (!text_file_window(reader, file)) {             /* gone or changed meanwhile: what was shown stays */
		if (step > 0) file->depth--;
		else file->depth++;
		file->start = start; shell_toast("Text unavailable"); return false;
	}
	lv_obj_update_layout(area);
	lv_obj_scroll_to_y(area, step > 0 ? 0 : lv_obj_get_scroll_y(area) + lv_obj_get_scroll_bottom(area), LV_ANIM_OFF);
	return true;
}

void page_backdrop(lv_obj_t *container,uint32_t color,const void *image)
{
 lv_obj_set_style_bg_color(container,lv_color_hex(color),0);
 lv_obj_set_style_bg_opa(container,LV_OPA_COVER,0);
 lv_obj_set_style_bg_image_src(container,image,0);
}

/* ---- pages of controls (Display, Sound): one layout, one slider row, one choice row ---- */
void page_controls(page_t *page, bool spaced)
{
	page_inset(page);
	if (!spaced) return;
	lv_obj_set_style_pad_row(page->root, 10, 0);
	lv_obj_set_flex_align(page->root, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_START);
}
/* A title with the current value on its right, and the slider below it. The value label is the event's
 * user data, so the caller's handler writes what the value means (a percentage, a level). */
lv_obj_t *page_slider_row(page_t *page, const char *title, int min, int max, int value, lv_event_cb_t changed, lv_obj_t **value_label)
{
	lv_obj_t *row = lv_obj_create(page->root); lv_obj_remove_style_all(row);
	lv_obj_set_width(row, lv_pct(100)); lv_obj_set_height(row, LV_SIZE_CONTENT);
	lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
	lv_obj_set_flex_align(row, LV_FLEX_ALIGN_SPACE_BETWEEN, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	lv_obj_t *name = lv_label_create(row); lv_label_set_text(name, title);
	lv_obj_t *shown = lv_label_create(row); lv_label_set_text(shown, "");
	lv_obj_t *slider = lv_slider_create(page->root);
	lv_obj_set_width(slider, lv_pct(100));
	lv_slider_set_range(slider, min, max);
	lv_slider_set_value(slider, value, LV_ANIM_OFF);
	lv_obj_add_event_cb(slider, changed, LV_EVENT_VALUE_CHANGED, shown);
	page_add_focusable(page, slider);
	if (value_label) *value_label = shown;
	return slider;
}
/* A title and a drop-down of choices ("a\nb\nc") below it: the drop-down. */
lv_obj_t *page_choice_row(page_t *page, const char *title, const char *options, unsigned selected, lv_event_cb_t changed)
{
	page_label(page->root, title, NULL);
	lv_obj_t *choice = lv_dropdown_create(page->root);
	lv_obj_set_width(choice, lv_pct(100));
	lv_dropdown_set_options(choice, options);
	lv_dropdown_set_selected(choice, selected);
	lv_obj_add_event_cb(choice, changed, LV_EVENT_VALUE_CHANGED, NULL);
	page_add_focusable(page, choice);
	return choice;
}
/* A choice that is not used now: greyed with its title, and passed over by the keys */
void page_choice_enable(lv_obj_t *choice, bool enabled)
{
	lv_obj_set_state(choice, LV_STATE_DISABLED, !enabled);
	lv_obj_set_style_text_opa(lv_obj_get_sibling(choice, -1), enabled ? LV_OPA_COVER : LV_OPA_50, 0);
}
static void field_focused(lv_event_t *event)
{
	lv_obj_scroll_to_view_recursive(lv_obj_get_parent(lv_event_get_target(event)), LV_ANIM_OFF);
}
/* A persistent label and a one-line text field below it, scrolled together as one unit. */
lv_obj_t *page_field(page_t *page, const char *title, bool numeric, unsigned max_length, const char *text)
{
	lv_obj_set_style_pad_row(page->root, 7, 0);
	lv_obj_t *box = lv_obj_create(page->root); lv_obj_remove_style_all(box);
	lv_obj_set_size(box, lv_pct(100), LV_SIZE_CONTENT);
	lv_obj_set_flex_flow(box, LV_FLEX_FLOW_COLUMN);
	lv_obj_set_style_pad_row(box, 2, 0);
	lv_obj_remove_flag(box, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE);
	page_text_role(page_label(box, title, &lv_font_montserrat_12), PAGE_TEXT_MUTED | PAGE_TEXT_INSET);
	lv_obj_t *field = page_textarea(page, box, "", numeric, false, true);
	if (max_length) lv_textarea_set_max_length(field, max_length);
	if (text) lv_textarea_set_text(field, text);
	lv_obj_add_event_cb(field, field_focused, LV_EVENT_FOCUSED, NULL);
	return field;
}

lv_obj_t *page_field_note(lv_obj_t *parent)
{
	lv_obj_t *note = page_text_role(page_label(parent, "", &lv_font_montserrat_12), PAGE_TEXT_ACCENT);
	lv_obj_set_style_pad_left(note, 8, 0); lv_obj_set_style_pad_bottom(note, 6, 0);
	return note;
}

/* The Home clock: the time and AM/PM on one line, white on the wallpaper, and the date below it in the accent.
 * The page lays them out (Home centres its column); the caller sets the texts. */
void page_clock_face(page_t *page, bool picture, lv_obj_t **time, lv_obj_t **ampm, lv_obj_t **date)
{
	lv_obj_t *row = lv_obj_create(page->root);
	lv_obj_remove_style_all(row);
	lv_obj_set_size(row, LV_SIZE_CONTENT, LV_SIZE_CONTENT);
	lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
	lv_obj_set_flex_align(row, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_END, LV_FLEX_ALIGN_CENTER);
	lv_obj_set_style_pad_column(row, 5, 0);
	*time = lv_label_create(row);
	if (picture) lv_obj_set_style_text_color(*time, lv_color_white(), 0);
	lv_obj_set_style_text_font(*time, &lv_font_montserrat_48, 0);
	*ampm = lv_label_create(row);
	lv_obj_set_style_text_font(*ampm, &flip_font_roboto_14, 0);
	if (picture) lv_obj_set_style_text_color(*ampm, lv_color_white(), 0);
	lv_obj_set_style_pad_bottom(*ampm, 8, 0);
	*date = lv_label_create(page->root);
	/* The line under the time (Home's date, a ringing alarm's label): the page's width, wrapped and centred. Its
	 * own width ran off both edges of the screen for a long alarm label (a 60-letter one). */
	lv_obj_set_width(*date, lv_pct(100)); lv_label_set_long_mode(*date, LV_LABEL_LONG_WRAP);
	lv_obj_set_style_text_align(*date, LV_TEXT_ALIGN_CENTER, 0);
	lv_obj_set_style_text_font(*date, &lv_font_montserrat_16, 0);
	lv_obj_set_style_text_color(*date, lv_color_hex(FLIP_ACCENT_HEX), 0);
}

void page_grid_theme(void)
{
	static bool initialized;
	bool report = initialized;
	if (!initialized) {
		lv_style_init(&grid_app_style);
		initialized = true;
	}
	lv_style_set_bg_color(&grid_app_style, lv_color_hex(shell_dark_mode() ? 0x161b23 : 0xe9eef5));
	lv_style_set_text_color(&grid_app_style, lv_color_hex(shell_dark_mode() ? 0xffffff : 0x18202a));
	if (report) lv_obj_report_style_change(&grid_app_style);
}

void page_components_theme(void)
{
	bool report = component_styles_ready, dark = shell_dark_mode();
	if (!component_styles_ready) {
		for (unsigned i = 0; i < ROLE_COUNT; i++) {
			lv_style_init(&role_text[i]);
			lv_style_init(&role_on_dark[i]);
			lv_style_set_text_color(&role_on_dark[i], lv_color_hex(role_colors[i][1]));
		}
		lv_style_init(&setting_row_style); lv_style_init(&text_chosen_style);
		component_styles_ready = true;
	}
	for (unsigned i = 0; i < ROLE_COUNT; i++)      /* shell_set_dark_mode's theme re-init refreshes every object */
		lv_style_set_text_color(&role_text[i], lv_color_hex(role_colors[i][dark]));
	lv_style_set_bg_color(&text_chosen_style, lv_color_hex(dark ? FLIP_ACCENT_HEX : FLIP_ACCENT_LIGHT_HEX));
	lv_style_set_text_color(&text_chosen_style, dark ? lv_color_black() : lv_color_white());
	lv_style_set_text_color(&setting_row_style, lv_color_hex(dark ? 0xf2f4f7 : 0x18202a));
	if (report) lv_obj_report_style_change(&setting_row_style);
	page_grid_theme();
	bubble_theme();
	inline_media_theme();
}

lv_obj_t *page_grid(page_t *page, int height, int gap)
{
	lv_obj_t *grid = page->root;
	if (height) {
		/* The rows scroll inside the margins, so a sliding row is cut where a row at rest ends and never
		 * touches what is above or below the grid (Gallery's caption, the title bar). */
		lv_obj_t *frame = lv_obj_create(page->root);
		lv_obj_remove_style_all(frame);
		lv_obj_set_size(frame, lv_pct(100), height);
		lv_obj_set_style_pad_ver(frame, gap, 0);
		lv_obj_remove_flag(frame, LV_OBJ_FLAG_SCROLLABLE);
		grid = lv_obj_create(frame);
		lv_obj_remove_style_all(grid);
		lv_obj_set_size(grid, lv_pct(100), height - 2 * gap);
		lv_obj_set_scroll_dir(grid, LV_DIR_VER);
		lv_obj_set_scrollbar_mode(grid, LV_SCROLLBAR_MODE_OFF);
	}
	lv_obj_set_flex_flow(grid, LV_FLEX_FLOW_ROW_WRAP);
	lv_obj_set_style_pad_hor(grid, 6, 0);
	lv_obj_set_style_pad_ver(grid, height ? 0 : gap, 0);
	lv_obj_set_style_pad_gap(grid, gap, 0);
	return grid;
}

static lv_obj_t *grid_label(lv_obj_t *tile, const char *text)
{
	lv_obj_t *label = lv_label_create(tile);
	lv_label_set_text(label, text);
	return label;
}

/* ---- Symbols: stock's symbol table (KikaIME_TF LanguageModel.getCurrentLanguageSymbolTable, Latin; read from the
 * stock image, docs/ui/terminal.md): a new line, the 32 ASCII punctuation marks and 13 more, a space. A grid of
 * tiles; OK types the focused one into whoever opened it, * turns a page (stock: dpadStar), Back closes it. */
static const char *const stock_symbols[] = {
	"\n", ".", ",", "@", "!", "?", "-", ":", "&", "'", "(", ")", "#", "+", "=", "/", "\xc2\xa1", "\xc2\xbf", "*", ";",
	"$", "\\", "\"", "<", ">", "%", "^", "_", "~", "`", "|", "[", "]", "\xc3\x97", "{", "}", "\xc3\xb7", "\xe2\x80\xa2",
	"\xcb\x9a", "\xe2\x88\x9a", "\xc2\xae", "\xc2\xa9", "\xc2\xa3", "\xc2\xa5", "\xe2\x82\xac", "\xc2\xa2", " ",
};
enum { SYMBOLS = sizeof stock_symbols / sizeof stock_symbols[0], SYMBOL_SIDE = 34, SYMBOL_COLUMNS = 5, SYMBOL_ROWS = 5 };   /* what fits: 5 x 5 a page */
struct symbols_pick { void (*chosen)(const char *text, void *user); void *user; bool newline; lv_obj_t *grid, *dots; };
/* whole rows, one page of them at a time, its dots under the grid (as the Menu's pages) */
static void symbols_page_show(page_t *p)
{
	struct symbols_pick *pick = p->ctx;
	lv_obj_t *focus = lv_group_get_focused(p->group);
	if (!focus || lv_obj_get_parent(focus) != pick->grid) return;
	unsigned per = SYMBOL_COLUMNS * SYMBOL_ROWS, count = lv_obj_get_child_count(pick->grid);
	unsigned page = (unsigned)lv_obj_get_index(focus) / per;
	lv_obj_scroll_to_y(pick->grid, (int32_t)(page * SYMBOL_ROWS * (SYMBOL_SIDE + 6)), LV_ANIM_OFF);
	page_dots_set(pick->dots, (count + per - 1) / per, page);
}
static void symbol_focused(lv_event_t *event) { symbols_page_show(lv_event_get_user_data(event)); }
static void symbols_destroy(page_t *p) { free(p->ctx); }
static void symbol_clicked(lv_event_t *event)
{
	page_t *p = page_top();
	struct symbols_pick *pick = p ? p->ctx : NULL;
	if (!pick || p->on_destroy != symbols_destroy) return;
	const char *text = stock_symbols[(uintptr_t)lv_event_get_user_data(event)];
	void (*chosen)(const char *, void *) = pick->chosen; void *user = pick->user;
	page_pop();                                         /* back to the field (or terminal), then type into it */
	chosen(text, user);
}
static bool symbols_key(page_t *p, int code)
{
	if (code != K_STAR) return false;                   /* * turns a page (stock: dpadStar): its first symbol */
	struct symbols_pick *pick = p->ctx;
	lv_obj_t *focus = lv_group_get_focused(p->group);
	unsigned per = SYMBOL_COLUMNS * SYMBOL_ROWS, count = lv_obj_get_child_count(pick->grid);
	unsigned next = ((unsigned)lv_obj_get_index(focus) / per + 1) * per;
	lv_group_focus_obj(lv_obj_get_child(pick->grid, (int32_t)(next < count ? next : 0)));
	return true;
}
void page_symbols(bool newline, void (*chosen)(const char *text, void *user), void *user)
{
	struct symbols_pick *pick = calloc(1, sizeof *pick);
	if (!pick) { shell_toast("Memory unavailable"); return; }
	*pick = (struct symbols_pick){ chosen, user, newline };
	page_t *p = page_push("Symbols");
	if (!p) { free(pick); return; }
	p->ctx = pick; p->on_destroy = symbols_destroy; p->on_key = symbols_key; p->grid_cols = SYMBOL_COLUMNS;
	lv_obj_t *grid = pick->grid = page_grid_paged(p, SYMBOL_ROWS, SYMBOL_SIDE, &pick->dots);
	for (unsigned i = newline ? 0 : 1; i < SYMBOLS; i++) {
		lv_obj_t *tile = page_grid_tile(p, grid, SYMBOL_SIDE, "", "", NULL);
		lv_obj_clean(tile);                             /* a tile of one glyph, larger than an app's icon */
		bool space = !strcmp(stock_symbols[i], " ");       /* stock draws an icon for the space; here its word */
		lv_obj_t *label = grid_label(tile, !strcmp(stock_symbols[i], "\n") ? LV_SYMBOL_NEW_LINE : space ? "Space" : stock_symbols[i]);
		lv_obj_set_style_text_font(label, space ? &flip_font_roboto_14 : &flip_font_symbols_22, 0);
		lv_obj_center(label);
		lv_obj_add_event_cb(tile, symbol_clicked, LV_EVENT_CLICKED, (void *)(uintptr_t)i);
		lv_obj_add_event_cb(tile, symbol_focused, LV_EVENT_FOCUSED, p);
	}
	symbols_page_show(p);
	page_set_softkeys(p, "", "Select", "Back");
}

lv_obj_t *page_time_face(page_t *p, lv_obj_t **under)
{
	lv_obj_t *face = lv_obj_create(p->root);
	lv_obj_remove_style_all(face);
	lv_obj_set_size(face, lv_pct(100), LV_SIZE_CONTENT);
	lv_obj_set_flex_flow(face, LV_FLEX_FLOW_COLUMN);
	lv_obj_set_flex_align(face, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	lv_obj_set_style_pad_ver(face, 24, 0);
	lv_obj_remove_flag(face, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
	lv_obj_t *time = page_text_role(lv_label_create(face), PAGE_TEXT_CENTRED);
	*under = page_text_role(page_label(face, "", NULL), PAGE_TEXT_CENTRED | PAGE_TEXT_MUTED);
	return time;
}
void page_time_face_set(lv_obj_t *time, const char *text)
{
	lv_obj_set_style_text_font(time, strlen(text) > 8 ? &lv_font_montserrat_28 : &lv_font_montserrat_48, 0);
	lv_label_set_text(time, text);
}
void page_tabs_strip(page_t *p, const struct page_tabs *tabs, unsigned current)
{
	lv_obj_t *strip = lv_obj_create(p->root);
	lv_obj_remove_style_all(strip);
	lv_obj_set_size(strip, lv_pct(100), LV_SIZE_CONTENT);
	lv_obj_set_flex_flow(strip, LV_FLEX_FLOW_ROW);
	lv_obj_set_flex_align(strip, LV_FLEX_ALIGN_SPACE_EVENLY, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	lv_obj_set_style_pad_ver(strip, 4, 0);
	lv_obj_remove_flag(strip, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
	for (unsigned i = 0; i < tabs->count; i++) {
		lv_obj_t *name = page_label(strip, tabs->names[i], i == current ? &lv_font_montserrat_16 : &flip_font_roboto_14);
		lv_obj_set_width(name, LV_SIZE_CONTENT);
		page_text_role(name, i == current ? PAGE_TEXT_ACCENT : PAGE_TEXT_MUTED);
	}
}
bool page_tabs_key(const struct page_tabs *tabs, unsigned current, int code)
{
	if (code != K_LEFT && code != K_RIGHT) return false;
	unsigned next = code == K_LEFT ? current - 1 : current + 1;
	if ((code == K_LEFT && !current) || next >= tabs->count) return true;      /* the first or the last: stays */
	page_pop();
	tabs->open[next]();
	return true;
}
lv_obj_t *page_dots(lv_obj_t *parent)
{
	lv_obj_t *row = lv_obj_create(parent);
	lv_obj_remove_style_all(row);
	lv_obj_set_size(row, lv_pct(100), 12);
	lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
	lv_obj_set_flex_align(row, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	lv_obj_set_style_pad_column(row, 6, 0);
	lv_obj_remove_flag(row, LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE);
	return row;
}
/* A grid of ROWS whole rows of SIDE tiles with the page dots under it, on the OS's grid to the pixel (gap 6: tiles
 * at 9, 85, 161 and rows 76 apart from 46, as Speed dial's and Shortcuts'). It takes the page's top and bottom
 * margin so that the dots fit under the last row; page_grid_paged_remove gives the margin back. */
lv_obj_t *page_grid_paged(page_t *page, int rows, int side, lv_obj_t **dots)
{
	lv_obj_set_style_pad_ver(page->root, 0, 0);
	lv_obj_t *grid = page_grid(page, rows * side + (rows + 1) * 6, 6);
	*dots = page_dots(page->root);
	return grid;
}
void page_grid_paged_remove(page_t *page, lv_obj_t *grid, lv_obj_t *dots)
{
	lv_obj_delete(lv_obj_get_parent(grid));
	lv_obj_delete(dots);
	lv_obj_set_style_pad_ver(page->root, 4, 0);          /* the page's own margin (page_push) */
}
void page_dots_set(lv_obj_t *dots, unsigned count, unsigned current)
{
	lv_obj_clean(dots);
	for (unsigned i = 0; count > 1 && i < count; i++) {
		lv_obj_t *dot = lv_obj_create(dots);
		lv_obj_remove_style_all(dot);
		lv_obj_set_size(dot, 6, 6);
		lv_obj_set_style_radius(dot, LV_RADIUS_CIRCLE, 0);
		lv_obj_set_style_bg_opa(dot, LV_OPA_COVER, 0);
		lv_obj_set_style_bg_color(dot, lv_color_hex(i == current ? FLIP_ACCENT_HEX : 0x9AA3AF), 0);
	}
}
lv_obj_t *page_grid_tile(page_t *page, lv_obj_t *grid, int side, const char *symbol, const char *name, lv_obj_t **picture)
{
	if (!lv_obj_get_child_count(grid)) {
		lv_obj_update_layout(grid);
		int width = lv_obj_get_width(grid), gap = lv_obj_get_style_pad_column(grid, 0);
		if (width <= 0) width = SCR_W;
		int columns = LV_MAX(1, (width + gap) / (side + gap));
		if (page->grid_cols > 0) columns = LV_MIN(page->grid_cols, columns);
		int slack = LV_MAX(0, width - columns * side - (columns - 1) * gap);
		lv_obj_set_style_pad_left(grid, slack / 2, 0);
		lv_obj_set_style_pad_right(grid, (slack + 1) / 2, 0);
	}
	lv_obj_t *tile = lv_button_create(grid);
	lv_obj_set_size(tile, side, side);
	page_add_focusable(page, tile);
	lv_obj_set_style_shadow_width(tile, 0, 0);
	if (name) {
		lv_obj_add_style(tile, &grid_app_style, 0);
		lv_obj_set_style_pad_all(tile, 2, 0);
		lv_obj_set_flex_flow(tile, LV_FLEX_FLOW_COLUMN);
		lv_obj_set_flex_align(tile, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
		if (page_symbol_drawn(symbol)) page_drawn_icon(tile, symbol, lv_font_montserrat_28.line_height);
		else lv_obj_set_style_text_font(grid_label(tile, symbol), &lv_font_montserrat_28, 0);
		lv_obj_t *label = grid_label(tile, name);
		lv_obj_set_width(label, lv_pct(100));
		lv_obj_set_height(label, lv_font_montserrat_12.line_height);
		lv_obj_set_style_text_align(label, LV_TEXT_ALIGN_CENTER, 0);
		lv_obj_set_style_text_font(label, &lv_font_montserrat_12, 0);
		lv_label_set_long_mode(label, LV_LABEL_LONG_DOT);
		return tile;
	}

	lv_obj_set_style_pad_all(tile, 0, 0);
	lv_obj_set_style_bg_color(tile, lv_color_black(), 0);
	const lv_style_selector_t frame[] = {0, LV_STATE_FOCUSED, LV_STATE_FOCUS_KEY};
	for (unsigned i = 0; i < sizeof frame / sizeof frame[0]; i++) {
		lv_obj_set_style_radius(tile, 2, frame[i]);
		lv_obj_set_style_border_width(tile, 2, frame[i]);
		lv_obj_set_style_border_color(tile, i ? lv_color_hex(FLIP_ACCENT_HEX) : lv_color_black(), frame[i]);
	}
	lv_obj_t *placeholder = page_text_role(grid_label(tile, symbol), PAGE_TEXT_MUTED | PAGE_TEXT_ON_BLACK);
	lv_obj_center(placeholder); lv_obj_add_flag(placeholder, PAGE_PICTURE);   /* select mode: a badge, not this */
	*picture = lv_image_create(tile);
	lv_obj_add_flag(*picture, LV_OBJ_FLAG_HIDDEN);
	return tile;
}

void page_grid_picture(lv_obj_t *picture, const lv_image_dsc_t *image)
{
	lv_image_set_src(picture, image);
	lv_obj_set_size(picture, image->header.w, image->header.h);
	lv_obj_center(picture);
	/* The component creates the placeholder and picture in that order. */
	lv_obj_add_flag(lv_obj_get_child(lv_obj_get_parent(picture), 0), LV_OBJ_FLAG_HIDDEN);
	lv_obj_remove_flag(picture, LV_OBJ_FLAG_HIDDEN);
}

struct row_thumbnail {lv_image_dsc_t image;uint16_t pixels[];};
static void row_thumbnail_deleted(lv_event_t *event)
{
	struct row_thumbnail *thumb=lv_event_get_user_data(event);
	lv_image_cache_drop(&thumb->image);
	free(thumb);
}

/* A square raster (page_photo) shown at SHOWN pixels in a row's leading place (a contact's photo in a list row).
 * keep_place: with no photo, an empty place of the same size, so the names of a list where some have one align. */
lv_obj_t *page_row_photo(lv_obj_t *row,const char *path,unsigned side,unsigned shown,bool keep_place)
{
	lv_obj_t *picture=page_photo(row,path,side,false);
	if(picture)lv_obj_add_flag(picture,PAGE_PICTURE);
	if(!picture && keep_place) {
		picture=lv_obj_create(row);lv_obj_remove_style_all(picture);
		lv_obj_remove_flag(picture,LV_OBJ_FLAG_CLICKABLE|LV_OBJ_FLAG_SCROLLABLE);
		lv_obj_set_size(picture,(int)shown,(int)shown);lv_obj_move_to_index(picture,0);
		return picture;
	}
	if(!picture)return NULL;
	lv_image_set_scale(picture,256*shown/side);lv_obj_set_size(picture,(int)shown,(int)shown);
	lv_image_set_inner_align(picture,LV_IMAGE_ALIGN_CENTER);
	lv_obj_move_to_index(picture,0);
	return picture;
}
lv_obj_t *page_row_picture(lv_obj_t *row,const char *path,unsigned side,const char *symbol)
{
	lv_obj_t *icon=lv_obj_get_child(row,0),*picture=inline_picture(row,path,side,symbol,NULL);
	if(!picture)return NULL;
	lv_obj_move_to_index(picture,0);lv_obj_add_flag(picture,PAGE_PICTURE);
	if(icon)lv_obj_delete(icon);                       /* the picture stands where the icon was */
	return picture;
}
void page_row_thumbnail(lv_obj_t *row,int width,int height,uint32_t color,const uint16_t *pixels)
{
	if(width<1 || height<1 || width>128 || height>128)return;
	lv_obj_t *icon=lv_obj_get_child(row,0);
	lv_obj_t *preview=lv_obj_create(row);
	lv_obj_remove_style_all(preview);
	lv_obj_remove_flag(preview,LV_OBJ_FLAG_CLICKABLE|LV_OBJ_FLAG_SCROLLABLE);
	lv_obj_set_size(preview,width,height);
	lv_obj_set_style_bg_color(preview,lv_color_hex(color),0);
	lv_obj_set_style_bg_opa(preview,LV_OPA_COVER,0);
	lv_obj_set_style_outline_width(preview,1,0);
	lv_obj_set_style_outline_color(preview,lv_color_hex(0x596575),0);
	lv_obj_move_to_index(preview,0);
	if(icon && lv_obj_get_child_count(row)>2)lv_obj_move_to_index(icon,-1);
	lv_obj_set_height(row,height+14);
	if(pixels) {
		size_t size=(size_t)width*(size_t)height*sizeof *pixels;
		struct row_thumbnail *thumb=malloc(sizeof *thumb+size);
		if(!thumb)return;
		memcpy(thumb->pixels,pixels,size);
		thumb->image=(lv_image_dsc_t){
			.header={.magic=LV_IMAGE_HEADER_MAGIC,.cf=LV_COLOR_FORMAT_RGB565,
				.w=width,.h=height,.stride=width*2},
			.data_size=size,.data=(const uint8_t *)thumb->pixels
		};
		lv_obj_t *image=lv_image_create(preview);
		lv_obj_add_event_cb(image,row_thumbnail_deleted,LV_EVENT_DELETE,thumb);
		lv_image_set_src(image,&thumb->image);
	}
}

/* ---- icons no font glyph fits, drawn by the shell: camera, person (Menu, Shortcuts) and microphone (voice notes) ---- */
static void person_icon_draw(lv_event_t *event)
{
    lv_obj_t *icon=lv_event_get_target(event),*parent=lv_event_get_user_data(event);
    lv_color_t foreground=lv_obj_get_style_text_color(parent,LV_PART_MAIN);
    lv_area_t bounds;lv_obj_get_coords(icon,&bounds);
    int w=lv_area_get_width(&bounds),h=lv_area_get_height(&bounds);
    int head=(h*2/5)&~1,body_w=((h*3/4)+1)&~1,body_h=h>=24?10:6,top=h>=24?2:1,gap=2;
    if(head<4)head=4;
    if(body_w<head+4)body_w=head+4;
    lv_layer_t *layer=lv_event_get_layer(event);
    lv_draw_rect_dsc_t dsc;lv_draw_rect_dsc_init(&dsc);
    dsc.bg_color=foreground;dsc.bg_opa=LV_OPA_COVER;dsc.radius=LV_RADIUS_CIRCLE;
    int hx=bounds.x1+(w-head)/2,hy=bounds.y1+top;
    lv_area_t circle={hx,hy,hx+head-1,hy+head-1};
    lv_draw_rect(layer,&dsc,&circle);
    int bx=bounds.x1+(w-body_w)/2,by=hy+head+gap;
    dsc.radius=body_h/2;
    lv_area_t dome={bx,by,bx+body_w-1,by+body_h-1};
    lv_draw_rect(layer,&dsc,&dome);
    dsc.radius=h>=24?2:1;
    lv_area_t base={bx,by+body_h/2,bx+body_w-1,by+body_h-1};
    lv_draw_rect(layer,&dsc,&base);
}
/* A row's first child drawn in the row's own colours (camera, person): one object, no styles, its pixels by DRAW. */
static void drawn_icon(lv_obj_t *parent,int width,int height,lv_event_cb_t draw)
{
    lv_obj_t *icon=lv_obj_create(parent);lv_obj_remove_style_all(icon);
    lv_obj_set_size(icon,width,height);lv_obj_remove_flag(icon,LV_OBJ_FLAG_SCROLLABLE|LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(icon,draw,LV_EVENT_DRAW_MAIN,parent);
    lv_obj_move_to_index(icon,0);
}
void person_icon(lv_obj_t *parent,unsigned size) { drawn_icon(parent,(int)(size&~1u),(int)size,person_icon_draw); }
/* An icon of boxes in 28ths of its height: the first `solid` in the text colour, the others cut out of them. */
#define ROUND 255
struct icon_box { unsigned char x, y, w, h, radius; };
static void icon_boxes(lv_event_t *event,const struct icon_box *boxes,unsigned count,unsigned solid)
{
    lv_obj_t *icon=lv_event_get_target(event),*parent=lv_event_get_user_data(event);
    lv_color_t foreground=lv_obj_get_style_text_color(parent,LV_PART_MAIN),background=lv_obj_get_style_bg_color(parent,LV_PART_MAIN);
    lv_area_t bounds;lv_obj_get_coords(icon,&bounds);unsigned size=lv_obj_get_height(icon);
    for(unsigned i=0;i<count;i++) {
        lv_draw_rect_dsc_t rectangle;lv_draw_rect_dsc_init(&rectangle);
        rectangle.bg_color=i<solid?foreground:background;rectangle.bg_opa=LV_OPA_COVER;
        rectangle.radius=boxes[i].radius==ROUND?LV_RADIUS_CIRCLE:boxes[i].radius;
        lv_area_t area={bounds.x1+(int)(boxes[i].x*size/28),bounds.y1+(int)(boxes[i].y*size/28),0,0};
        area.x2=area.x1+(int)(boxes[i].w*size/28)-1;area.y2=area.y1+(int)(boxes[i].h*size/28)-1;
        lv_draw_rect(lv_event_get_layer(event),&rectangle,&area);
    }
}
static void camera_icon_draw(lv_event_t *event)
{
    static const struct icon_box boxes[]={{0,5,30,20,2},{5,1,12,6,2},{9,9,12,12,ROUND},{24,8,3,3,ROUND}};
    icon_boxes(event,boxes,4,2);
}
/* A table radio: its aerial, the case, the speaker and the dial (Radio). */
static void radio_icon_draw(lv_event_t *event)
{
    static const struct icon_box boxes[]={{0,9,30,18,3},{4,13,10,10,ROUND},{17,13,10,3,0},{17,19,4,4,ROUND},{23,19,4,4,ROUND}};
    icon_boxes(event,boxes,5,1);
    lv_obj_t *icon=lv_event_get_target(event);lv_area_t bounds;lv_obj_get_coords(icon,&bounds);int size=lv_obj_get_height(icon);
    lv_draw_line_dsc_t aerial;lv_draw_line_dsc_init(&aerial);aerial.width=size>=24?3:2;aerial.round_start=aerial.round_end=1;
    aerial.color=lv_obj_get_style_text_color(lv_event_get_user_data(event),LV_PART_MAIN);
    aerial.p1.x=bounds.x1+size*5/28;aerial.p1.y=bounds.y1+size*10/28;aerial.p2.x=bounds.x1+size*23/28;aerial.p2.y=bounds.y1+size*2/28;
    lv_draw_line(lv_event_get_layer(event),&aerial);
}
void camera_icon(lv_obj_t *parent,unsigned size) { drawn_icon(parent,(int)(size*6/5),(int)size,camera_icon_draw); }
/* A microphone in the text colour (the Recorder's icon, as stock's): capsule, cradle, stem and base, in 28ths. */
static void mic_icon_draw(lv_event_t *event)
{
    lv_obj_t *icon=lv_event_get_target(event),*parent=lv_event_get_user_data(event);
    lv_color_t foreground=lv_obj_get_style_text_color(parent,LV_PART_MAIN);
    lv_area_t bounds;lv_obj_get_coords(icon,&bounds);int size=lv_obj_get_height(icon),w=lv_obj_get_width(icon);
    lv_layer_t *layer=lv_event_get_layer(event);
    lv_draw_rect_dsc_t rectangle;lv_draw_rect_dsc_init(&rectangle);rectangle.bg_color=foreground;rectangle.bg_opa=LV_OPA_COVER;
    int cx=bounds.x1+w/2,capsule=(size*9/28)|1,stroke=size>=24?3:2;
    rectangle.radius=LV_RADIUS_CIRCLE;
    lv_area_t body={cx-capsule/2,bounds.y1,cx+capsule/2,bounds.y1+size*16/28};lv_draw_rect(layer,&rectangle,&body);
    lv_draw_arc_dsc_t arc;lv_draw_arc_dsc_init(&arc);arc.color=foreground;arc.width=stroke;arc.rounded=1;
    arc.center.x=cx;arc.center.y=bounds.y1+size*11/28;arc.radius=(uint16_t)(size*9/28);arc.start_angle=0;arc.end_angle=180;
    lv_draw_arc(layer,&arc);
    rectangle.radius=0;
    lv_area_t stem={cx-stroke/2,arc.center.y+arc.radius-1,cx-stroke/2+stroke-1,bounds.y1+size-stroke};lv_draw_rect(layer,&rectangle,&stem);
    lv_area_t base={cx-size*6/28,bounds.y1+size-stroke,cx+size*6/28,bounds.y1+size-1};lv_draw_rect(layer,&rectangle,&base);
}
void mic_icon(lv_obj_t *parent,unsigned size) { drawn_icon(parent,(int)(size*4/5),(int)size,mic_icon_draw); }
static void radio_icon(lv_obj_t *parent,unsigned size) { drawn_icon(parent,(int)(size*15/14),(int)size,radio_icon_draw); }
/* A globe: the rim, the equator and one meridian on each side */
static void globe_icon_draw(lv_event_t *event)
{
    lv_obj_t *icon=lv_event_get_target(event);lv_area_t bounds;lv_obj_get_coords(icon,&bounds);
    int size=lv_obj_get_height(icon),radius=size/2,bend=radius*4/3,middle=radius*9/20,x=bounds.x1+radius,y=bounds.y1+radius;
    lv_layer_t *layer=lv_event_get_layer(event);lv_draw_arc_dsc_t arc;lv_draw_arc_dsc_init(&arc);
    arc.color=lv_obj_get_style_text_color(lv_event_get_user_data(event),LV_PART_MAIN);arc.width=size>=24?3:2;
    arc.center.x=x;arc.center.y=y;arc.radius=(uint16_t)radius;arc.start_angle=0;arc.end_angle=360;lv_draw_arc(layer,&arc);
    arc.width=size>=24?2:1;arc.radius=(uint16_t)bend;
    for(int side=-1;side<=1;side+=2) {
        arc.center.x=x+side*(middle-bend);arc.start_angle=side>0?312:132;arc.end_angle=side>0?48:228;lv_draw_arc(layer,&arc);
    }
    lv_draw_line_dsc_t line;lv_draw_line_dsc_init(&line);line.color=arc.color;line.width=arc.width;
    line.p1.x=bounds.x1;line.p2.x=bounds.x1+size-1;line.p1.y=line.p2.y=y;lv_draw_line(layer,&line);
}
static void globe_icon(lv_obj_t *parent,unsigned size) { drawn_icon(parent,(int)size,(int)size,globe_icon_draw); }
/* Voicemail: the two reels of a tape and the line under them, as the status bar's */
static void voicemail_icon_draw(lv_event_t *event)
{
    lv_obj_t *icon=lv_event_get_target(event);lv_area_t bounds;lv_obj_get_coords(icon,&bounds);
    int size=lv_obj_get_height(icon),width=lv_obj_get_width(icon),radius=size*9/28;
    lv_layer_t *layer=lv_event_get_layer(event);lv_draw_arc_dsc_t arc;lv_draw_arc_dsc_init(&arc);
    arc.color=lv_obj_get_style_text_color(lv_event_get_user_data(event),LV_PART_MAIN);arc.width=size>=24?3:2;
    arc.radius=(uint16_t)radius;arc.start_angle=0;arc.end_angle=360;arc.center.y=bounds.y1+size/2;
    arc.center.x=bounds.x1+radius;lv_draw_arc(layer,&arc);arc.center.x=bounds.x1+width-1-radius;lv_draw_arc(layer,&arc);
    lv_draw_rect_dsc_t line;lv_draw_rect_dsc_init(&line);line.bg_color=arc.color;line.bg_opa=LV_OPA_COVER;
    lv_area_t under={bounds.x1+radius,arc.center.y+radius-arc.width,bounds.x1+width-1-radius,arc.center.y+radius-1};
    lv_draw_rect(layer,&line,&under);
}
static void voicemail_icon(lv_obj_t *parent,unsigned size) { drawn_icon(parent,(int)(size*9/7),(int)size,voicemail_icon_draw); }
static const struct { const char *symbol; void (*icon)(lv_obj_t *,unsigned); unsigned row; } DRAWN[] = {   /* row: its height in a list row */
    {FLIP_SYMBOL_CAMERA,camera_icon,18},{FLIP_SYMBOL_PERSON,person_icon,16},{FLIP_SYMBOL_MIC,mic_icon,16},{FLIP_SYMBOL_RADIO,radio_icon,18},{FLIP_SYMBOL_GLOBE,globe_icon,18},{FLIP_SYMBOL_VOICEMAIL,voicemail_icon,18}};
bool page_symbol_drawn(const char *symbol) { return symbol && symbol[0]=='\001'; }
void page_drawn_icon(lv_obj_t *parent,const char *symbol,unsigned size)
{
    for(unsigned i=0;i<sizeof DRAWN/sizeof *DRAWN;i++)if(!strcmp(symbol,DRAWN[i].symbol))DRAWN[i].icon(parent,size?size:DRAWN[i].row);
}

void microphone_icon(lv_obj_t *parent)
{
    lv_obj_t *icon = lv_obj_create(parent); lv_obj_remove_style_all(icon);
    lv_obj_set_size(icon, 64, 72); lv_obj_remove_flag(icon, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_t *body = lv_obj_create(icon); lv_obj_remove_style_all(body);
    lv_obj_set_size(body, 18, 34); lv_obj_set_pos(body, 23, 0);
    lv_obj_set_style_radius(body, 9, 0); lv_obj_set_style_bg_opa(body, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(body, lv_color_hex(FLIP_ACCENT_HEX), 0);
    lv_obj_t *arc = lv_arc_create(icon); lv_obj_set_size(arc, 36, 42); lv_obj_set_pos(arc, 14, 12);
    lv_arc_set_bg_angles(arc, 0, 180); lv_arc_set_value(arc, 0);
    lv_obj_remove_style(arc, NULL, LV_PART_KNOB); lv_obj_remove_flag(arc, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_set_style_arc_width(arc, 3, LV_PART_MAIN); lv_obj_set_style_arc_color(arc, lv_color_hex(FLIP_ACCENT_HEX), LV_PART_MAIN);
    lv_obj_set_style_arc_opa(arc, LV_OPA_TRANSP, LV_PART_INDICATOR);
    for (unsigned i = 0; i < 2; i++) {
        lv_obj_t *line = lv_obj_create(icon); lv_obj_remove_style_all(line);
        lv_obj_set_size(line, i ? 24 : 3, i ? 3 : 12); lv_obj_set_pos(line, i ? 20 : 31, i ? 64 : 52);
        lv_obj_set_style_bg_color(line, lv_color_hex(FLIP_ACCENT_HEX), 0); lv_obj_set_style_bg_opa(line, LV_OPA_COVER, 0);
    }
}

/* ---- a short sound that never interrupts anything (low battery, a new message) ------------------------- */
/* The audio service's `notify`: skipped, never queued, during a call or while anything plays or records (stock
 * NotificationManagerService plays mixed or not at all). Nothing while the quiet-test marker exists. */
static void sound_notify_done(int status, const char *output, void *user) { (void)output; (void)user;
	if (status && status != 2 && status != 130) fprintf(stderr, "flip-ui: notification sound unavailable\n"); }
bool sound_notify(const char *path)
{
	if (!access("/run/flip-quiet-test", F_OK) || access(path, R_OK)) return false;
	const char *args[] = {"flip-audio-native", "notify", path, NULL};
	job_run_argv(args, sound_notify_done, NULL, false);
	return true;
}

/* ---- sound list: Ringtone and Message tone (Settings), alarm Sound (Clock) ---------------------------- */
#define SOUND_PICKER_MAX 64
struct sound_picker { unsigned count; char name[SOUND_PICKER_MAX][48], path[SOUND_PICKER_MAX][160];
		      bool (*chosen)(unsigned, void *); void (*added)(int, void *); const char *select; void *user; };
static page_t *sound_asked;             /* the list whose row was last chosen, while it is open */
static unsigned sound_focus(page_t *page)
{
	lv_obj_t *focused = lv_group_get_focused(page->group);
	struct sound_picker *s = page->ctx;
	for (unsigned i = 0; i < s->count; i++) if (lv_group_get_obj_by_index(page->group, i) == focused) return i;
	return s->added ? s->count : 0;          /* its last row: Add sound */
}
static void sound_keys(page_t *page)
{
	struct sound_picker *s = page->ctx;
	const char *left = apps_sound_preview_active(page) ? "Stop" : sound_focus(page) < s->count && s->path[sound_focus(page)][0] ? "Play" : "";
	page_set_softkeys(page, left, s->added && sound_focus(page) == s->count ? "Add" : s->select, "Back");
}
static void sound_focused(lv_event_t *event)
{
	page_t *page = lv_event_get_user_data(event);
	apps_sound_preview_cancel(page);
	sound_keys(page);
}
static bool sound_key(page_t *page, int key)
{
	if (key != K_SOFT_LEFT) return false;
	struct sound_picker *s = page->ctx;
	if (apps_sound_preview_active(page)) apps_sound_preview_cancel(page);
	else if (sound_focus(page) < s->count && s->path[sound_focus(page)][0]) apps_sound_preview_play(page, s->path[sound_focus(page)], sound_keys);
	return true;
}
static void sound_selected(lv_event_t *event)
{
	unsigned index = (unsigned)(uintptr_t)lv_event_get_user_data(event);
	page_t *page = page_top();
	struct sound_picker *s = page ? page->ctx : NULL;
	if (!s) return;
	sound_asked = page;
	if (index >= s->count) { tone_add(s->added, s->user); return; }
	if (!s->chosen || s->chosen(index, s->user)) page_pop();
}
static void sound_destroy(page_t *page) { if (sound_asked == page) sound_asked = NULL; apps_sound_preview_cancel(page); free(page->ctx); }
static void sound_row(page_t *page, lv_obj_t *list, const char *icon, const char *text, unsigned index)
{
	lv_obj_t *item = list_item(page, list, icon, text, sound_selected, (void *)(uintptr_t)index);
	lv_obj_add_event_cb(item, sound_focused, LV_EVENT_FOCUSED, page);
}
void page_sound_more(const char *select, void (*added)(int number, void *user))
{
	page_t *page = page_top();
	if (!page || page->on_destroy != sound_destroy) return;
	struct sound_picker *s = page->ctx;
	s->select = select; s->added = added;
	sound_row(page, lv_obj_get_child(page->root, 0), LV_SYMBOL_PLUS, "Add sound", s->count);
	sound_keys(page);
}
bool page_sound_close(void)
{
	if (!sound_asked || page_top() != sound_asked) return false;
	page_pop();
	return true;
}
void page_sound_picker(const char *title, const struct page_sound *sounds, unsigned count, unsigned selected,
		       bool (*chosen)(unsigned index, void *user), void *user)
{
	struct sound_picker *s = calloc(1, sizeof *s);
	if (!s) { shell_toast("Memory unavailable"); return; }
	page_t *page = page_push(title);
	if (!page) { free(s); return; }
	s->count = count < SOUND_PICKER_MAX ? count : SOUND_PICKER_MAX; s->chosen = chosen; s->user = user; s->select = "Select";
	page->ctx = s; page->on_key = sound_key; page->on_hide = apps_sound_preview_cancel; page->on_destroy = sound_destroy;
	lv_obj_t *list = page_list(page);
	for (unsigned i = 0; i < s->count; i++) {
		snprintf(s->name[i], sizeof s->name[i], "%s", sounds[i].name);
		snprintf(s->path[i], sizeof s->path[i], "%s", sounds[i].path ? sounds[i].path : "");
		sound_row(page, list, i == selected ? LV_SYMBOL_OK : "", s->name[i], i);
	}
	lv_obj_t *focus = lv_group_get_obj_by_index(page->group, selected < s->count ? selected : 0);
	if (focus) {        /* the current sound in view at once, however far down (laid out first: nothing to scroll by before) */
		lv_obj_update_layout(page->root);
		lv_group_focus_obj(focus);
		lv_obj_scroll_to_view_recursive(focus, LV_ANIM_OFF);
	}
	sound_keys(page);
}

/* ---- columns of choices: Set time (Clock, Date & time), Set date (Date & time); later a timer's duration ---- */
#define COLUMNS_MAX 4
struct columns { lv_obj_t *roller[COLUMNS_MAX]; bool numeric[COLUMNS_MAX]; unsigned count, focus; page_fn chosen, changed;
		 char typed[5]; long long typed_at; };
static struct columns *columns_of(page_t *p)
{
	lv_obj_t *row = lv_obj_get_child(p->root, 0);
	return row ? lv_obj_get_user_data(row) : NULL;
}
static void columns_deleted(lv_event_t *event) { free(lv_event_get_user_data(event)); }
static void columns_focus(struct columns *c, unsigned column)
{
	c->focus = column; c->typed[0] = 0;
	lv_group_focus_obj(c->roller[column]);
}
/* The option of a numeric column whose number is that of `typed`, or -1. longer: some option begins with these
 * digits and has more of them (another digit could still come: "2" of a year, "0" of "07"). */
static int column_find(lv_obj_t *roller, const char *typed, bool *longer)
{
	const char *text = lv_roller_get_options(roller); int found = -1, index = 0;
	long value = atol(typed); size_t length = strlen(typed);
	*longer = false;
	for (const char *p = text; *p; index++) {
		char *end; long option = strtol(p, &end, 10);
		if (end != p && option == value) found = index;
		if (end != p && (size_t)(end - p) > length && !strncmp(p, typed, length)) *longer = true;
		const char *next = strchr(p, '\n'); if (!next) break; p = next + 1;
	}
	return found;
}
static bool columns_key(page_t *p, int code)
{
	struct columns *c = columns_of(p);
	if (!c) return false;
	lv_obj_t *roller = c->roller[c->focus];
	unsigned options = lv_roller_get_option_count(roller), selected = lv_roller_get_selected(roller);
	if (code == K_UP || code == K_DOWN) {
		unsigned next = code == K_DOWN ? (selected + 1) % options : (selected + options - 1) % options;
		lv_roller_set_selected(roller, next, LV_ANIM_OFF);
		c->typed[0] = 0;
		if (c->changed) c->changed(p);
		return true;
	}
	if (code == K_LEFT || code == K_RIGHT) {
		if (code == K_LEFT && c->focus > 0) columns_focus(c, c->focus - 1);
		if (code == K_RIGHT && c->focus + 1 < c->count) columns_focus(c, c->focus + 1);
		return true;
	}
	if (code == K_OK) { if (c->chosen) c->chosen(p); return true; }
	if (code >= K_1 && code <= K_0) {
		if (!c->numeric[c->focus]) return true;
		long long now = plat_now_ms();
		size_t length = c->typed[0] && now - c->typed_at < 1500 ? strlen(c->typed) : 0;
		if (length + 1 >= sizeof c->typed) length = 0;
		c->typed[length] = code == K_0 ? '0' : (char)('1' + code - K_1); c->typed[length + 1] = 0; c->typed_at = now;
		bool longer;
		int found = column_find(roller, c->typed, &longer);
		if (found < 0 && !longer && length) {                     /* "7" then "9" in minutes: start again from the 9 */
			c->typed[0] = c->typed[length]; c->typed[1] = 0;
			found = column_find(roller, c->typed, &longer);
		}
		if (found >= 0) lv_roller_set_selected(roller, (uint32_t)found, LV_ANIM_OFF);
		if (found >= 0 && c->changed) c->changed(p);
		if (found >= 0 && !longer && c->focus + 1 < c->count) columns_focus(c, c->focus + 1);
		else if (!longer) c->typed[0] = 0;
		return true;
	}
	return code != K_SOFT_LEFT && code != K_SOFT_RIGHT && code != K_BACK;
}
void page_columns(page_t *p, const struct page_column *columns, unsigned count, const char *separator, page_fn chosen)
{
	struct columns *c = calloc(1, sizeof *c);
	if (!c) { shell_toast("Memory unavailable"); return; }
	ensure_component_styles();
	c->count = count < COLUMNS_MAX ? count : COLUMNS_MAX; c->chosen = chosen;
	lv_obj_set_flex_align(p->root, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	lv_obj_t *row = lv_obj_create(p->root);
	lv_obj_remove_style_all(row);
	lv_obj_set_size(row, LV_SIZE_CONTENT, LV_SIZE_CONTENT);
	lv_obj_set_flex_flow(row, LV_FLEX_FLOW_ROW);
	lv_obj_set_flex_align(row, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	lv_obj_set_style_pad_column(row, 6, 0);
	lv_obj_move_to_index(row, 0);
	lv_obj_set_user_data(row, c);
	lv_obj_add_event_cb(row, columns_deleted, LV_EVENT_DELETE, c);
	for (unsigned i = 0; i < c->count; i++) {
		if (i && separator && columns[i].numeric && columns[i - 1].numeric) {
			lv_obj_t *mark = lv_label_create(row);
			lv_label_set_text(mark, separator);
			lv_obj_set_style_text_font(mark, &lv_font_montserrat_28, 0);
		}
		lv_obj_t *roller = lv_roller_create(row);
		lv_roller_set_options(roller, columns[i].options, LV_ROLLER_MODE_NORMAL);
		lv_roller_set_visible_row_count(roller, 3);
		lv_obj_set_style_text_font(roller, &lv_font_montserrat_28, 0);
		lv_obj_set_style_text_font(roller, &lv_font_montserrat_28, LV_PART_SELECTED);
		lv_obj_set_style_anim_duration(roller, 0, 0);
		lv_obj_set_style_pad_hor(roller, 4, 0);                      /* a month, a day and a year fit the screen */
		/* neighbours muted, the chosen value in the row's colour; in the focused column it is the accent */
		lv_obj_set_style_bg_opa(roller, LV_OPA_TRANSP, 0);
		lv_obj_set_style_border_width(roller, 0, 0);
		lv_obj_add_style(roller, &role_text[ROLE_MUTED], 0);
		lv_obj_add_style(roller, &setting_row_style, LV_PART_SELECTED);
		lv_obj_set_style_bg_opa(roller, LV_OPA_TRANSP, LV_PART_SELECTED);
		lv_obj_set_style_bg_opa(roller, LV_OPA_COVER, LV_PART_SELECTED | LV_STATE_FOCUSED);
		lv_obj_set_style_bg_color(roller, lv_color_hex(FLIP_ACCENT_HEX), LV_PART_SELECTED | LV_STATE_FOCUSED);
		lv_obj_set_style_text_color(roller, lv_color_hex(0x0b0e12), LV_PART_SELECTED | LV_STATE_FOCUSED);
		lv_roller_set_selected(roller, columns[i].selected, LV_ANIM_OFF);
		page_add_focusable(p, roller);
		c->roller[i] = roller; c->numeric[i] = columns[i].numeric;
	}
	p->on_key = columns_key;
	if (c->count) columns_focus(c, 0);
}
unsigned page_columns_selected(page_t *p, unsigned column)
{
	struct columns *c = columns_of(p);
	return c && column < c->count ? lv_roller_get_selected(c->roller[column]) : 0;
}
void page_columns_changed(page_t *p, page_fn changed)
{
	struct columns *c = columns_of(p);
	if (c) c->changed = changed;
}
void page_columns_options(page_t *p, unsigned column, const char *options)
{
	struct columns *c = columns_of(p);
	if (!c || column >= c->count || !strcmp(lv_roller_get_options(c->roller[column]), options)) return;
	unsigned selected = lv_roller_get_selected(c->roller[column]);
	lv_roller_set_options(c->roller[column], options, LV_ROLLER_MODE_NORMAL);
	unsigned count = lv_roller_get_option_count(c->roller[column]);
	lv_roller_set_selected(c->roller[column], selected < count ? selected : count - 1, LV_ANIM_OFF);
}

/* ---- an app's first screen */
bool page_home_open(page_t **home,const char *title,page_fn closed)
{
	if (*home) {page_reveal(*home);return false;}
	page_t *p=page_push(title);if (!p) return false;
	*home=p;p->on_destroy=closed;page_list(p);return true;
}

/* ---- one line typed on its own page (Rename, New playlist, a search, an address) */
struct text_entry { lv_obj_t *field; bool file_name; void (*done)(void *, const char *); void *user; void (*release)(void *); };
static void entry_destroy(page_t *p) {struct text_entry *e=p->ctx;if(e->release)e->release(e->user);free(e);}
static void entry_typed(lv_event_t *event)
{
	page_t *p=page_top();struct text_entry *e=lv_event_get_user_data(event);
	if(!p || p->ctx!=e)return;
	const char *typed=lv_textarea_get_text(e->field);
	while (*typed==' ') typed++;
	size_t n=strlen(typed);while (n && typed[n-1]==' ') n--;
	if (e->file_name && (!n || n>200 || typed[0]=='.' || memchr(typed,'/',n))) {shell_toast("Invalid name");return;}
	char *text=n ? strndup(typed,n) : NULL;            /* done() may close the page, and its field with it */
	if (text) e->done(e->user,text);
	free(text);
}
static void entry_open(const struct page_entry *entry,bool file_name,void (*done)(void *,const char *),void *user,void (*release)(void *))
{
	struct text_entry *e=calloc(1,sizeof *e);page_t *p=e ? page_push(entry->title) : NULL;
	if (!p) {free(e);if(release)release(user);return;}
	*e=(struct text_entry){NULL,file_name,done,user,release};
	p->ctx=e;p->on_destroy=entry_destroy;p->sk_left="";p->sk_mid=entry->verb;p->sk_right="Back";
	e->field=page_textarea(p,p->root,entry->placeholder,entry->numeric,entry->secret,true);lv_textarea_set_max_length(e->field,entry->max ? entry->max : 100);
	if (entry->address) lv_obj_add_flag(e->field,LV_OBJ_FLAG_USER_3);          /* starts with small letters (shell glue) */
	lv_textarea_set_text(e->field,entry->initial ? entry->initial : "");
	lv_obj_add_event_cb(e->field,entry_typed,LV_EVENT_READY,e);
	page_refresh_softkeys();
}
void page_text_entry(const struct page_entry *entry,void (*done)(void *user,const char *text),void *user,void (*release)(void *user))
{
	entry_open(entry,false,done,user,release);
}
void page_address_entry(const char *title,const char *placeholder,const char *verb,const char *initial,unsigned max,void (*done)(void *user,const char *text))
{
	entry_open(&(struct page_entry){.title=title,.placeholder=placeholder,.verb=verb,.initial=initial,.max=max,.address=true},false,done,NULL,NULL);
}
void page_name_entry(const char *title,const char *initial,void (*save)(void *user,const char *name),void *user,void (*release)(void *user))
{
	entry_open(&(struct page_entry){.title=title,.placeholder="Name",.verb="Save",.initial=initial},true,save,user,release);
}

/* ---- the volume panel (stock JoySystemUI VolumeDialogImpl with smart_volume_dialog_row): a card in the middle of
 * the screen, over whatever is there, that takes no keys. The volume's name; the speaker, a column of the scale's
 * segments filled from the bottom (SondVolumeAbsSeekBar: 22 x 93, 2 px between segments) and the level as a number;
 * or, for a ringer mode, its mark and word alone (sound_vibrate_only_view, sound_silent_view). Gone 3 s after the
 * last change (DIALOG_TIMEOUT_MILLIS). */
static lv_obj_t *volume_card, *volume_main, *volume_title, *volume_level, *volume_bar, *volume_mode, *volume_mark, *volume_word;
static lv_timer_t *volume_timer;
static void level_bar_draw(lv_event_t *event)
{
 lv_obj_t *bar=lv_event_get_target(event);uintptr_t scale=(uintptr_t)lv_event_get_user_data(event);
 int level=(int)(scale&0xff),levels=(int)(scale>>8);if(levels<1)return;
 lv_area_t box;lv_obj_get_coords(bar,&box);
 bool wide=lv_area_get_width(&box)>lv_area_get_height(&box);
 int32_t gap=2,length=wide?(lv_area_get_width(&box)+gap)/levels-gap:(lv_area_get_height(&box)-gap*(levels+1))/levels;
 lv_draw_rect_dsc_t cell;lv_draw_rect_dsc_init(&cell);cell.bg_color=lv_obj_get_style_text_color(bar,0);
 for(int i=0;i<levels;i++) {
  int32_t from=(wide?0:gap)+i*(length+gap);
  cell.bg_opa=i<level?LV_OPA_COVER:LV_OPA_20;
  lv_area_t area={box.x1+gap,box.y2-from-length+1,box.x2-gap,box.y2-from};
  if(wide)area=(lv_area_t){box.x1+from,box.y1,box.x1+from+length-1,box.y2};
  lv_draw_rect(lv_event_get_layer(event),&cell,&area);
 }
}
void page_level_bar(lv_obj_t *bar,int level,int levels)
{
 lv_obj_remove_event_cb(bar,level_bar_draw);
 lv_obj_add_event_cb(bar,level_bar_draw,LV_EVENT_DRAW_MAIN,(void *)(uintptr_t)((levels<<8)|(level&0xff)));
 lv_obj_invalidate(bar);
}
static void volume_panel_gone(lv_timer_t *timer) {(void)timer;volume_timer=NULL;lv_obj_add_flag(volume_card,LV_OBJ_FLAG_HIDDEN);}
static lv_obj_t *volume_part(lv_obj_t *parent,const char *text,const lv_font_t *font,lv_align_t align,int32_t x,int32_t y)
{
 lv_obj_t *part=text?lv_label_create(parent):lv_obj_create(parent);
 if(text){lv_label_set_text(part,text);lv_obj_set_style_text_font(part,font,0);}
 else{lv_obj_remove_style_all(part);lv_obj_set_size(part,lv_pct(100),lv_pct(100));}
 if(align!=LV_ALIGN_DEFAULT)lv_obj_align(part,align,x,y);
 return part;
}
static void volume_panel_build(void)
{
 volume_card=lv_obj_create(lv_layer_top());lv_obj_set_size(volume_card,190,180);lv_obj_center(volume_card);
 lv_obj_remove_flag(volume_card,LV_OBJ_FLAG_SCROLLABLE);
 volume_main=volume_part(volume_card,NULL,NULL,LV_ALIGN_DEFAULT,0,0);
 volume_title=volume_part(volume_main,"",&lv_font_montserrat_20,LV_ALIGN_TOP_MID,0,0);
 volume_part(volume_main,LV_SYMBOL_VOLUME_MAX,&lv_font_montserrat_28,LV_ALIGN_CENTER,-56,14);
 volume_part(volume_main,LV_SYMBOL_UP,&lv_font_montserrat_12,LV_ALIGN_CENTER,0,-42);
 volume_bar=page_text_role(volume_part(volume_main,NULL,NULL,LV_ALIGN_CENTER,0,14),PAGE_TEXT_ACCENT);lv_obj_set_size(volume_bar,22,93);
 volume_part(volume_main,LV_SYMBOL_DOWN,&lv_font_montserrat_12,LV_ALIGN_CENTER,0,70);
 volume_level=volume_part(volume_main,"",&lv_font_montserrat_20,LV_ALIGN_CENTER,56,14);
 volume_mode=volume_part(volume_card,NULL,NULL,LV_ALIGN_DEFAULT,0,0);
 lv_obj_set_flex_flow(volume_mode,LV_FLEX_FLOW_COLUMN);
 lv_obj_set_flex_align(volume_mode,LV_FLEX_ALIGN_CENTER,LV_FLEX_ALIGN_CENTER,LV_FLEX_ALIGN_CENTER);
 volume_mark=volume_part(volume_mode,NULL,NULL,LV_ALIGN_DEFAULT,0,0);lv_obj_set_size(volume_mark,50,50);
 volume_word=volume_part(volume_mode,"",&lv_font_montserrat_20,LV_ALIGN_DEFAULT,0,0);
}
void page_volume_panel(const char *title,int level,int levels,const lv_image_dsc_t *mode_mark,const char *mode)
{
 if(!volume_card)volume_panel_build();
 lv_label_set_text(volume_title,title);lv_label_set_text_fmt(volume_level,"%d",level);
 page_level_bar(volume_bar,level,levels);
 lv_obj_remove_event_cb(volume_mark,row_image_draw);
 if(mode_mark)lv_obj_add_event_cb(volume_mark,row_image_draw,LV_EVENT_DRAW_MAIN,(void *)mode_mark);
 lv_label_set_text(volume_word,mode?mode:"");
 lv_obj_update_flag(volume_main,LV_OBJ_FLAG_HIDDEN,mode!=NULL);lv_obj_update_flag(volume_mode,LV_OBJ_FLAG_HIDDEN,mode==NULL);
 lv_obj_remove_flag(volume_card,LV_OBJ_FLAG_HIDDEN);lv_obj_move_foreground(volume_card);lv_obj_invalidate(volume_card);
 timer_once(&volume_timer,3000,volume_panel_gone,NULL);
}
bool page_volume_panel_shown(void) {return volume_card && !lv_obj_has_flag(volume_card,LV_OBJ_FLAG_HIDDEN);}
const lv_obj_t *page_volume_panel_object(void) {return volume_card;}

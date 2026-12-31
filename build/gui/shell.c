/* flip-ui shell: page stack, status/title/soft-key bars, key dispatch, multi-tap. */
#include "flipui.h"
#include "src/themes/lv_theme_private.h"   /* a child theme (scrollbars only while scrolling) */
#include "t9.h"
#include "multitap.h"
#include "../tools/flip-jack.h"
#include "wifi_quality.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <signal.h>
#include <unistd.h>

#define TITLE_H 22
#define HOLD_DELAY_MS 350
#define HOLD_STEP_MS 140

static lv_obj_t *scr, *status_bar, *st_time, *st_right, *title_bar, *title_lbl, *input_badge;
enum { TITLE_BAR_HEX = 0x161b23, TITLE_WARNING_HEX = 0xb42318 };    /* the title bar; under an emergency alert's title */
static lv_obj_t *content, *soft_bar, *sk_l, *sk_m, *sk_r, *toast_lbl, *busy_box, *busy_lbl, *busy_spinner;
static lv_obj_t *sk_l_icon, *sk_r_icon, *bell_count;
static lv_obj_t *cell_text, *cell_signal, *cell_cross, *cell_voice, *wifi_icon, *bluetooth_icon, *media_icon, *airplane_icon, *headset_icon, *hotspot_icon, *ringer_icon, *voicemail_icon;
static lv_indev_t *indev;
static long long toast_until;
static unsigned toast_page, page_serials;   /* the page a toast belongs to; the last page identity given out */
static bool toast_outcome, toast_seen;
static long long toast_said;
/* Keep the newest outcome for a short interruption. The underlying app
 * retains the durable result after the feedback window expires. */
#ifndef TOAST_KEEP_MS
#define TOAST_KEEP_MS 30000
#endif
static char toast_kept[96];
static long long toast_kept_until;
static long long last_input;
static bool busy;
static void busy_refresh(page_t *page);
static void stop_key_hold(void);
/* Whether a notice may come in now; a held key's page is no longer what is in front then. */
bool shell_notice_ready(void)
{
 if(plat_lid_closed() || busy || lock_hides_notifications())return false;
 stop_key_hold();return true;
}
/* Stock PowerManagerService: while the flip is covered the screen timeout is DEFAULT_SUB_SCREEN_OFF_TIMEOUT,
 * 10 s on this device (30 s / 6 s only on the Gflip6_GC / Gflip6_TMO builds). A notice, a call, a key or closing
 * the lid lights the outer display for that long; a call keeps it lit while it rings or lasts. */
#define OUTER_TIMEOUT_MS 10000
static bool outer_notice;             /* what lit it last: something new, or a key or the lid */
bool shell_outer_notice(void) {return outer_notice;}
static void outer_wake(bool notice)
{
 last_input=plat_now_ms();outer_notice=notice;
 outer_draw();
 if(!plat_outer_on())plat_outer(true);
}
/* When the outer display is due to go dark (monotonic ms), or -1: none while open, dark or during a call. */
long long shell_outer_deadline(void)
{
 if(!plat_lid_closed() || !plat_outer_on() || apps_call_in_progress() || camera_outer_open())return -1;
 return last_input+OUTER_TIMEOUT_MS;
}
void shell_wake_for_notice(void)
{
 if(plat_lid_closed()){outer_wake(true);return;}
 last_input=plat_now_ms();
 if(!plat_screen_on())plat_backlight(true);
}
void shell_outer_wake(void) {if(plat_lid_closed())outer_wake(false);}
static bool wifi_up, media_mark;
static unsigned switch_bits;                   /* EV_SW bits as reported */
static int jack;                               /* flip-jack.h: 0, FLIP_JACK_HEADSET, FLIP_JACK_HEADPHONE */
static bool dark_mode;
static bool time_24h;
static void toast_hide(void) { lv_obj_add_flag(toast_lbl, LV_OBJ_FLAG_HIDDEN); toast_until = 0; }
static void toast_drawn(lv_event_t *event) { (void)event; toast_seen = true; }
static void toast_put(const char *msg, bool outcome, page_t *top, long long said)
{
	lv_label_set_text(toast_lbl, msg);
	lv_obj_remove_flag(toast_lbl, LV_OBJ_FLAG_HIDDEN);
	lv_obj_move_foreground(toast_lbl);
	toast_until = plat_now_ms() + 2500;
	toast_page = top ? top->serial : 0; toast_outcome = outcome; toast_seen = false; toast_said = said;
}
static void toast_keep(const char *msg, long long said)
{
	snprintf(toast_kept, sizeof toast_kept, "%s", msg);
	toast_kept_until = said + TOAST_KEEP_MS;
}
/* A call or alert comes to the front: whatever toast is up goes; an outcome is kept for the next ordinary page. */
static void toast_cover(void)
{
	if (!toast_until) return;
	if (toast_outcome) toast_keep(lv_label_get_text(toast_lbl), toast_said);
	toast_hide();
}
/* The page in front is (again) top: an urgent page hides every toast but its own; an ordinary page says a kept
 * outcome, ends a page's toast once it has been on the screen, and takes over one said in the same event (said
 * while leaving). */
static void toast_follow(page_t *top)
{
	if (top->urgent) { if (toast_page != top->serial) toast_cover(); return; }
	if (toast_kept[0]) {
		if (plat_now_ms() <= toast_kept_until) toast_put(toast_kept, true, top, toast_kept_until - TOAST_KEEP_MS);
		toast_kept[0] = 0;
		return;
	}
	if (!toast_until || toast_page == top->serial) return;
	if (!toast_outcome && toast_seen) toast_hide();
	else if (!toast_outcome) toast_page = top->serial;
}
bool shell_dark_mode(void) { return dark_mode; }
bool shell_24_hour_time(void) { return time_24h; }
void shell_format_time(char *out, unsigned size, const struct tm *tm, bool meridiem)
{
	strftime(out, size, time_24h ? "%H:%M" : meridiem ? "%I:%M %p" : "%I:%M", tm);
	if (!time_24h && out[0] == '0') memmove(out, out + 1, strlen(out));
}
void shell_set_24_hour_time(bool enabled)
{
	if(!plat_write_file("/etc/flip/time_format",enabled?"24\n":"12\n"))return;
	time_24h = enabled;
	apps_tick(); outer_draw(); shell_tick();
}

enum { NORMAL_PAGE_LIMIT = 16, PAGE_LIMIT = NORMAL_PAGE_LIMIT + 2 };
static page_t *stack[PAGE_LIMIT];
static int depth;
static bool returning_home;
static void cancel_end_hold(void);
/* A key that does one thing when pressed and another when held. */
struct hold_key { lv_timer_t *timer; int code; bool acted; long long pressed_at; void (*act)(int code, bool held); };
static void hook_acted(int code, bool held) { (void)code; apps_hook_key(held); }
static struct hold_key hook = {.act = hook_acted}, side = {.act = apps_closed_volume};
static void hold_cancel(struct hold_key *k);
static void closed_key(int code, int value);
static void input_finish(void);
static void input_forget(void);
static void input_focus(lv_obj_t *ta);
static void update_input_badge(void);
static void input_preferences_init(void);

/* ---------------------------------------------------- keypad indev queue */
static struct { uint32_t key; bool pressed; } kq[64];
static int kq_head, kq_tail;
static bool reading_keys;
static void kq_push(uint32_t key)
{
	for (int s = 1; s >= 0; s--) {                  /* press, then release */
		int n = (kq_tail + 1) % 64;
		if (n == kq_head) return;
		kq[kq_tail].key = key; kq[kq_tail].pressed = s;
		kq_tail = n;
	}
	/* Event mode has no idle polling. Deliver both press and release before
	 * another physical key can act on the newly focused page. */
	if (indev && !reading_keys) {
		reading_keys = true;
		while (kq_head != kq_tail) lv_indev_read(indev);
		reading_keys = false;
	}
}
static void indev_read(lv_indev_t *i, lv_indev_data_t *d)
{
	static uint32_t last;
	if (kq_head == kq_tail) { d->key = last; d->state = LV_INDEV_STATE_RELEASED; return; }
	d->key = last = kq[kq_head].key;
	d->state = kq[kq_head].pressed ? LV_INDEV_STATE_PRESSED : LV_INDEV_STATE_RELEASED;
	kq_head = (kq_head + 1) % 64;
	d->continue_reading = kq_head != kq_tail;
}

/* Keys pressed while the top page loads its data are kept and replayed once it is ready (type-ahead), except a
 * key that would edit or submit a text field: that field's content is not on screen yet, so the key is refused
 * where it is pressed, or where its replay reaches a field, and is never merged into text nobody saw. */
#define KEY_PRESSED_LOADING 0x10000
static int deferred_keys[64];
static unsigned deferred_count;
static bool delivering_deferred, replaying_loading_key;
static lv_timer_t *deferred_timer;
static void deferred_tick(lv_timer_t *timer)
{
	page_t *p = page_top();
	if (!deferred_count || !p || p->input_pending) { lv_timer_pause(timer); return; }
	int key = deferred_keys[0] & ~KEY_PRESSED_LOADING;
	replaying_loading_key = deferred_keys[0] & KEY_PRESSED_LOADING;
	memmove(deferred_keys, deferred_keys+1, --deferred_count * sizeof deferred_keys[0]);
	delivering_deferred = true;
	shell_key(key, 1); shell_key(key, 0);
	delivering_deferred = replaying_loading_key = false;
	if (!deferred_count) lv_timer_pause(timer);
}
void shell_clear_pending_keys(void)
{
	stop_key_hold();
	deferred_count = 0; kq_head = kq_tail = 0;
	if (deferred_timer) lv_timer_pause(deferred_timer);
}
void page_set_pending(page_t *p, bool pending)
{
	bool changed = p->input_pending != pending;
	p->input_pending = pending;
	if (pending && p == page_top()) stop_key_hold();
	if (changed && p == page_top()) page_refresh_softkeys();
	if (p != page_top() || !deferred_timer) return;
	if (pending || !deferred_count) lv_timer_pause(deferred_timer);
	else lv_timer_resume(deferred_timer);
}
static void defer_key(page_t *p, int key)
{
	if (deferred_count < sizeof deferred_keys / sizeof deferred_keys[0]) deferred_keys[deferred_count++] = key | (p->input_pending ? KEY_PRESSED_LOADING : 0);
	if (!deferred_timer) deferred_timer = lv_timer_create(deferred_tick, 16, NULL);
	if (p->input_pending) lv_timer_pause(deferred_timer);
	else lv_timer_resume(deferred_timer);
}

/* ------------------------------------------------------------ styling */
static lv_style_t st_focus, st_bar, st_motion, st_border_reserve, st_row_divider, st_slider_knob, st_placeholder;
static void shell_theme_styles(bool report)
{
	lv_style_set_bg_color(&st_focus, lv_color_hex(dark_mode ? 0x26354f : 0x1b212b));
	lv_style_set_border_color(&st_row_divider, lv_color_hex(dark_mode ? 0x303744 : 0xdce1e8));
	lv_style_set_outline_color(&st_slider_knob, lv_color_hex(dark_mode ? FLIP_ACCENT_HEX : FLIP_ACCENT_LIGHT_HEX));
	lv_style_set_text_color(&st_placeholder, lv_color_hex(dark_mode ? 0xaeb6c2 : 0x647083));
	if (report) {
		lv_obj_report_style_change(&st_focus);
		lv_obj_report_style_change(&st_row_divider);
		lv_obj_report_style_change(&st_slider_knob);
		lv_obj_report_style_change(&st_placeholder);
	}
}
static void screen_theme(const page_t *p)
{
	bool show_title = !p || (p->title[0] != '\0' && !p->fullscreen && !p->untitled);
	lv_obj_set_style_bg_color(scr, lv_color_hex(!show_title ? 0x1d2430 : dark_mode ? 0x0e1116 : 0xffffff), 0);
	lv_obj_set_style_text_color(scr, lv_color_hex(!show_title || dark_mode ? 0xffffff : 0x111827), 0);
}
static void styles_init(void)
{
	lv_style_init(&st_motion);
	lv_style_set_anim_duration(&st_motion, 140);
	lv_style_init(&st_border_reserve);
	lv_style_set_border_width(&st_border_reserve,1);
	lv_style_set_border_opa(&st_border_reserve,LV_OPA_TRANSP);
	lv_style_set_border_color(&st_border_reserve,lv_color_hex(FLIP_ACCENT_HEX));
	lv_style_init(&st_focus);
	lv_style_set_border_width(&st_focus, 1);
	lv_style_set_border_opa(&st_focus,LV_OPA_COVER);
	lv_style_set_border_color(&st_focus, lv_color_hex(FLIP_ACCENT_HEX));
	lv_style_set_radius(&st_focus, 10);
	lv_style_set_bg_opa(&st_focus, LV_OPA_COVER);
	lv_style_set_text_color(&st_focus, lv_color_white());
	lv_style_set_outline_width(&st_focus, 0);
	lv_style_init(&st_row_divider);
	lv_style_set_border_width(&st_row_divider, 1);
	lv_style_set_border_side(&st_row_divider, LV_BORDER_SIDE_BOTTOM);
	lv_style_init(&st_slider_knob);
	lv_style_set_outline_width(&st_slider_knob, 3);
	lv_style_set_outline_pad(&st_slider_knob, 0);
	lv_style_set_bg_color(&st_slider_knob, lv_color_white());
	lv_style_set_bg_opa(&st_slider_knob, LV_OPA_COVER);
	lv_style_init(&st_placeholder);
	shell_theme_styles(false);
	lv_style_init(&st_bar);
	lv_style_set_bg_color(&st_bar, lv_color_hex(0x0b0e12));
	lv_style_set_bg_opa(&st_bar, LV_OPA_COVER);
	lv_style_set_radius(&st_bar, 0);
	lv_style_set_border_width(&st_bar, 0);
	lv_style_set_pad_all(&st_bar, 0);
	lv_style_set_text_color(&st_bar, lv_color_white());
}

static lv_obj_t *bar(lv_obj_t *parent, int y, int h)
{
	lv_obj_t *b = lv_obj_create(parent);
	lv_obj_remove_style_all(b);
	lv_obj_add_style(b, &st_bar, 0);
	lv_obj_set_pos(b, 0, y);
	lv_obj_set_size(b, SCR_W, h);
	lv_obj_remove_flag(b, LV_OBJ_FLAG_SCROLLABLE);
	return b;
}

static lv_obj_t *bar_label(lv_obj_t *b, lv_align_t al, int x, const lv_font_t *f)
{
	lv_obj_t *l = lv_label_create(b);
	lv_obj_set_style_text_font(l, f, 0);
	lv_obj_align(l, al, x, 0);
	lv_label_set_text(l, "");
	return l;
}
static void scrollbar_on_scroll(lv_theme_t *theme, lv_obj_t *obj)
{
	(void)theme;
	lv_obj_set_scrollbar_mode(obj, LV_SCROLLBAR_MODE_ACTIVE);
}

void shell_init(void)
{
	input_preferences_init();
	char selected[16] = "light";
	FILE *f = fopen("/etc/flip/theme", "r");
	if (f) { if (fscanf(f, "%15s", selected) != 1) strcpy(selected, "light"); fclose(f); }
	const char *override = getenv("FLIPUI_THEME");
	dark_mode = !strcmp(override ? override : selected, "dark");
	f = fopen("/etc/flip/time_format", "r");
	int format = 12;
	if (f) { if (fscanf(f, "%d", &format) != 1) format = 12; fclose(f); }
	time_24h = format == 24;
	lv_display_t *d = plat_main_display();
	lv_theme_t *th = lv_theme_default_init(d, lv_color_hex(FLIP_ACCENT_LIGHT_HEX),
					       lv_color_hex(0x00695c), dark_mode, &flip_font_roboto_14);
	/* Scrollbars only while scrolling, everywhere (stock Android: a list's scrollbar fades in on a scroll and out at
	 * rest). One child theme on the default one, so every object gets it. */
	static lv_theme_t flip_theme;
	flip_theme = *th;
	lv_theme_set_parent(&flip_theme, th);
	lv_theme_set_apply_cb(&flip_theme, scrollbar_on_scroll);
	lv_display_set_theme(d, &flip_theme);
	styles_init();
	scr = lv_display_get_screen_active(d);
	screen_theme(NULL);
	lv_obj_remove_flag(scr, LV_OBJ_FLAG_SCROLLABLE);

	status_bar = bar(scr, 0, STATUS_H);
	st_time = bar_label(status_bar, LV_ALIGN_LEFT_MID, 4, &lv_font_montserrat_12);
	st_right = bar_label(status_bar, LV_ALIGN_RIGHT_MID, -4, &lv_font_montserrat_12);
	cell_text = bar_label(status_bar, LV_ALIGN_LEFT_MID, 40, &lv_font_montserrat_12);
	media_icon = bar_label(status_bar, LV_ALIGN_LEFT_MID, 0, &lv_font_montserrat_12);
	lv_label_set_text(media_icon, LV_SYMBOL_AUDIO);
	bluetooth_icon = bar_label(status_bar, LV_ALIGN_LEFT_MID, 0, &lv_font_montserrat_12);
	lv_label_set_text(bluetooth_icon, LV_SYMBOL_BLUETOOTH);
	wifi_icon = lv_image_create(status_bar);                    /* status_icons.c, with the next two */
	cell_signal = lv_image_create(status_bar);
	cell_voice = lv_image_create(status_bar);
	cell_cross = bar_label(cell_signal, LV_ALIGN_BOTTOM_RIGHT, 1, &lv_font_montserrat_12);
	lv_obj_align(cell_cross, LV_ALIGN_BOTTOM_RIGHT, 1, 1);
	lv_label_set_text(cell_cross, "x");
	airplane_icon = lv_image_create(status_bar);
	lv_image_set_src(airplane_icon, &stock_airplane_icon);
	lv_obj_add_flag(airplane_icon, LV_OBJ_FLAG_HIDDEN);
	headset_icon = lv_image_create(status_bar);
	lv_obj_add_flag(headset_icon, LV_OBJ_FLAG_HIDDEN);
	hotspot_icon = lv_image_create(status_bar);                  /* stock stat_sys_hotspot while tethering */
	lv_image_set_src(hotspot_icon, &stock_hotspot_icon);
	lv_obj_add_flag(hotspot_icon, LV_OBJ_FLAG_HIDDEN);
	ringer_icon = lv_image_create(status_bar);                   /* stock stat_sys_ringer_vibrate / _silent */
	lv_obj_add_flag(ringer_icon, LV_OBJ_FLAG_HIDDEN);
	voicemail_icon = lv_image_create(status_bar);                /* stock stat_notify_voicemail while one waits */
	lv_image_set_src(voicemail_icon, &stock_voicemail_icon);
	lv_obj_add_flag(voicemail_icon, LV_OBJ_FLAG_HIDDEN);
	switch_bits = plat_switches();                 /* the jack as it is at start (EVIOCGSW) */
	jack = flip_jack_device(switch_bits);

	title_bar = bar(scr, STATUS_H, TITLE_H);
	lv_obj_set_style_bg_color(title_bar, lv_color_hex(TITLE_BAR_HEX), 0);
	lv_obj_set_style_text_color(title_bar, lv_color_white(), 0);
	title_lbl = bar_label(title_bar, LV_ALIGN_CENTER, 0, &lv_font_montserrat_14);
	lv_label_set_long_mode(title_lbl, LV_LABEL_LONG_DOT);
	lv_obj_set_style_text_align(title_lbl, LV_TEXT_ALIGN_CENTER, 0);
	input_badge = bar_label(title_bar, LV_ALIGN_RIGHT_MID, -5, &lv_font_montserrat_12);
	lv_obj_set_style_bg_color(input_badge, lv_color_hex(0x2a3240), 0);
	lv_obj_set_style_bg_opa(input_badge, LV_OPA_COVER, 0);
	lv_obj_set_style_text_color(input_badge, lv_color_hex(FLIP_ACCENT_HEX), 0);
	lv_obj_set_style_radius(input_badge, 4, 0);
	lv_obj_set_style_pad_hor(input_badge, 4, 0);
	lv_obj_set_style_pad_ver(input_badge, 2, 0);
	lv_obj_add_flag(input_badge, LV_OBJ_FLAG_HIDDEN);

	content = lv_obj_create(scr);
	lv_obj_remove_style_all(content);
	lv_obj_remove_flag(content, LV_OBJ_FLAG_SCROLLABLE);
	lv_obj_set_pos(content, 0, STATUS_H + TITLE_H);
	lv_obj_set_size(content, SCR_W, SCR_H - STATUS_H - TITLE_H - SOFT_H);

	soft_bar = bar(scr, SCR_H - SOFT_H, SOFT_H);
	sk_l = bar_label(soft_bar, LV_ALIGN_LEFT_MID, 6, &flip_font_roboto_14);
	sk_m = bar_label(soft_bar, LV_ALIGN_CENTER, 0, &flip_font_roboto_14);
	sk_r = bar_label(soft_bar, LV_ALIGN_RIGHT_MID, -6, &flip_font_roboto_14);
	lv_obj_set_style_text_color(sk_l, lv_color_white(), 0);
	lv_obj_set_style_text_color(sk_m, lv_color_white(), 0);
	lv_obj_set_style_text_color(sk_r, lv_color_white(), 0);
	/* Stock MenuBar uses 14 px Roboto in a 30 px bar. Bound each label so a
	 * longer action can never collide with the adjacent physical key. */
	lv_obj_set_width(sk_l, 86); lv_obj_set_width(sk_m, 56); lv_obj_set_width(sk_r, 86);
	lv_obj_set_style_text_align(sk_l, LV_TEXT_ALIGN_LEFT, 0);
	lv_obj_set_style_text_align(sk_m, LV_TEXT_ALIGN_CENTER, 0);
	lv_obj_set_style_text_align(sk_r, LV_TEXT_ALIGN_RIGHT, 0);
	lv_label_set_long_mode(sk_l, LV_LABEL_LONG_DOT);
	lv_label_set_long_mode(sk_m, LV_LABEL_LONG_DOT);
	lv_label_set_long_mode(sk_r, LV_LABEL_LONG_DOT);
	sk_l_icon = lv_label_create(soft_bar);
	lv_label_set_text(sk_l_icon, LV_SYMBOL_BELL);
	lv_obj_set_style_text_color(sk_l_icon, lv_color_white(), 0);
	lv_obj_set_style_text_font(sk_l_icon, &lv_font_montserrat_16, 0);
	lv_obj_align(sk_l_icon, LV_ALIGN_LEFT_MID, 14, 0);
	/* how many notifications, at the bell's top right; hidden with the bell */
	lv_obj_add_flag(sk_l_icon, LV_OBJ_FLAG_OVERFLOW_VISIBLE);
	bell_count = lv_label_create(sk_l_icon);
	lv_obj_set_style_text_font(bell_count, &lv_font_montserrat_12, 0);
	lv_obj_set_style_text_color(bell_count, lv_color_white(), 0);
	lv_obj_set_style_text_align(bell_count, LV_TEXT_ALIGN_CENTER, 0);
	lv_obj_set_style_bg_color(bell_count, lv_color_hex(0xc62828), 0); lv_obj_set_style_bg_opa(bell_count, LV_OPA_COVER, 0);
	lv_obj_set_style_radius(bell_count, LV_RADIUS_CIRCLE, 0); lv_obj_set_style_pad_hor(bell_count, 4, 0);
	lv_obj_set_style_min_width(bell_count, lv_font_montserrat_12.line_height, 0);
	lv_obj_align(bell_count, LV_ALIGN_TOP_LEFT, 9, -5);
	sk_r_icon = lv_image_create(soft_bar);
	lv_image_set_src(sk_r_icon, &stock_shortcut_icon);
	lv_obj_set_style_image_recolor(sk_r_icon, lv_color_white(), 0);
	lv_obj_set_style_image_recolor_opa(sk_r_icon, LV_OPA_COVER, 0);
	lv_obj_align(sk_r_icon, LV_ALIGN_RIGHT_MID, -10, 0);
	lv_obj_add_flag(sk_l_icon, LV_OBJ_FLAG_HIDDEN);
	lv_obj_add_flag(sk_r_icon, LV_OBJ_FLAG_HIDDEN);

	toast_lbl = lv_label_create(lv_layer_top());
	lv_obj_set_style_text_color(toast_lbl,lv_color_white(),0);
	lv_obj_set_style_bg_color(toast_lbl, lv_color_hex(0x30363d), 0);
	lv_obj_set_style_bg_opa(toast_lbl, LV_OPA_90, 0);
	lv_obj_set_style_pad_all(toast_lbl, 6, 0);
	lv_obj_set_style_radius(toast_lbl, 6, 0);
	lv_obj_set_width(toast_lbl, SCR_W - 20);
	lv_label_set_long_mode(toast_lbl, LV_LABEL_LONG_WRAP);
	lv_obj_align(toast_lbl, LV_ALIGN_BOTTOM_MID, 0, -SOFT_H - 6);
	lv_obj_add_flag(toast_lbl, LV_OBJ_FLAG_HIDDEN);
	lv_obj_add_event_cb(toast_lbl, toast_drawn, LV_EVENT_DRAW_MAIN_END, NULL);

	busy_box = lv_obj_create(lv_layer_top());
	lv_obj_set_size(busy_box, SCR_W - 40, 110);
	lv_obj_center(busy_box);
	lv_obj_set_flex_flow(busy_box, LV_FLEX_FLOW_COLUMN);
	lv_obj_set_flex_align(busy_box, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
	busy_lbl = lv_label_create(busy_box);
	lv_obj_add_flag(busy_box, LV_OBJ_FLAG_HIDDEN);

	indev = lv_indev_create();
	lv_indev_set_type(indev, LV_INDEV_TYPE_KEYPAD);
	lv_indev_set_read_cb(indev, indev_read);
	lv_indev_set_mode(indev, LV_INDEV_MODE_EVENT);
	lv_indev_set_display(indev, d);
	shell_tick();
}

void shell_set_dark_mode(bool dark)
{
	if(!plat_write_file("/etc/flip/theme",dark?"dark\n":"light\n"))return;
	dark_mode = dark;
	shell_theme_styles(true);
	page_components_theme();
	for (int i = 0; i < depth; i++) page_focus_surface(lv_group_get_focused(stack[i]->group)); /* fills that turn (a bubble) */
	lv_theme_default_init(plat_main_display(), lv_color_hex(FLIP_ACCENT_LIGHT_HEX),
		lv_color_hex(0x00695c), dark_mode, &flip_font_roboto_14);
	screen_theme(page_top());
	apps_theme_changed();
	lv_obj_invalidate(scr);
}

/* --------------------------------------------------------------- pages */
page_t *page_top(void) { return depth ? stack[depth - 1] : NULL; }
int page_depth(void) { return depth; }

/* The title as its bar shows it. A warning page (an emergency alert): the alert red of the shared roles' light
 * appearance under white text, which reads in both appearances, and the warning mark before the words, as stock's
 * alert dialog carries one. */
static void title_show(const page_t *p)
{
	char text[sizeof p->title + 8];
	snprintf(text, sizeof text, "%s%s", p->warning ? LV_SYMBOL_WARNING "  " : "", p->title);
	if (strcmp(lv_label_get_text(title_lbl), text)) lv_label_set_text(title_lbl, text);
	lv_color_t fill = lv_color_hex(p->warning ? TITLE_WARNING_HEX : TITLE_BAR_HEX);      /* written only when it changes: */
	if (!lv_color_eq(lv_obj_get_style_bg_color(title_bar, 0), fill)) lv_obj_set_style_bg_color(title_bar, fill, 0);   /* a style write redraws the bar */
}
void page_set_input_badge(page_t *p, const char *text)
{
	snprintf(p->input_badge, sizeof p->input_badge, "%s", text ? text : "");
	if (p == page_top()) update_input_badge();
}
void page_set_title(page_t *p, const char *title)
{
	snprintf(p->title, sizeof p->title, "%s", title);
	if (p == page_top()) title_show(p);
}
void page_title_warning(page_t *p)
{
	p->warning = true;
	if (p == page_top()) title_show(p);
}
static void page_apply(page_t *p)
{
	bool show_title = p->title[0] != '\0' && !p->fullscreen && !p->untitled;
	screen_theme(p);
	if (show_title) lv_obj_remove_flag(title_bar, LV_OBJ_FLAG_HIDDEN);
	else lv_obj_add_flag(title_bar, LV_OBJ_FLAG_HIDDEN);
	if(p->fullscreen)lv_obj_add_flag(status_bar,LV_OBJ_FLAG_HIDDEN);
	else lv_obj_remove_flag(status_bar,LV_OBJ_FLAG_HIDDEN);
	int top = p->fullscreen ? 0 : STATUS_H + (show_title ? TITLE_H : 0);
	lv_obj_set_pos(content, 0, top);
	lv_obj_set_height(content, p->fullscreen ? SCR_H : SCR_H - top - SOFT_H);
	lv_obj_set_style_bg_opa(soft_bar,p->fullscreen ? LV_OPA_70 : LV_OPA_COVER,0);
	lv_obj_move_foreground(soft_bar);
	title_show(p);
	page_refresh_softkeys();
	lv_indev_set_group(indev, p->group);
	lv_obj_remove_flag(p->root, LV_OBJ_FLAG_HIDDEN);
	page_set_pending(p, p->input_pending);
	toast_follow(p);
}

void page_set_fullscreen(page_t *p,bool fullscreen)
{
	p->fullscreen=fullscreen;
	if(p==page_top())page_apply(p);
}

void page_set_untitled(page_t *p) { p->untitled = true; if (p == page_top()) page_apply(p); }

static page_t *page_allocate(void)
{
	page_t *p = calloc(1, sizeof *p);
	if (!p) return NULL;
	p->group = lv_group_create();
	if (p->group) p->root = lv_obj_create(content);
	if (p->root) return p;
	if (p->group) lv_group_delete(p->group);
	free(p);
	return NULL;
}

static page_t *page_push_kind(const char *title, bool urgent)
{
	/* Calls and alerts retain two slots when the ordinary stack is full. */
	int limit = urgent ? PAGE_LIMIT : NORMAL_PAGE_LIMIT;
	page_t *p = depth < limit ? page_allocate() : NULL;
	if (!p) { shell_toast("Unavailable"); return NULL; }
	shell_notice_hide();
	stop_key_hold();
	input_finish(); input_forget();
	if (!++page_serials) ++page_serials;      /* 0 means "no page" */
	p->serial = page_serials;
	p->urgent = urgent;
	snprintf(p->title, sizeof p->title, "%s", title);
	lv_obj_remove_style_all(p->root);
	lv_obj_set_size(p->root, lv_pct(100), lv_pct(100));
	lv_obj_set_flex_flow(p->root, LV_FLEX_FLOW_COLUMN);
	lv_obj_set_style_pad_all(p->root, 4, 0);
	lv_obj_set_style_pad_row(p->root, 4, 0);
	lv_obj_add_flag(p->root, LV_OBJ_FLAG_SCROLLABLE);
	lv_obj_set_scroll_dir(p->root,LV_DIR_VER);
	lv_group_set_wrap(p->group, false);
	p->sk_left = ""; p->sk_mid = "Select"; p->sk_right = "Back";
	if (depth) {if(stack[depth-1]->on_hide)stack[depth-1]->on_hide(stack[depth-1]);lv_obj_add_flag(stack[depth - 1]->root, LV_OBJ_FLAG_HIDDEN);}
	stack[depth++] = p;
	page_apply(p);
	return p;
}
page_t *page_push(const char *title) { return page_push_kind(title, false); }
page_t *page_push_urgent(const char *title) { return page_push_kind(title, true); }

void page_reveal(page_t *target)
{
	shell_notice_hide();
	int index;
	for (index = 0; index < depth && stack[index] != target; index++) {}
	if (index == depth) return;
	bool previous = returning_home;
	returning_home = true;
	while (depth > index + 1) page_pop();
	returning_home = previous;
}

void page_pop(void)
{
	shell_notice_hide();
	if (depth <= 1) return;
	stop_key_hold();
	input_finish(); input_forget();
	page_t *p = stack[--depth];
	if (p->on_destroy) p->on_destroy(p);
	lv_group_delete(p->group);
	lv_obj_delete(p->root);
	free(p);
	page_t *t = stack[depth - 1];
	page_apply(t);
	if (!returning_home && t->on_show) t->on_show(t);
}

void shell_shutdown(void)
{
	music_shutdown();
	cancel_end_hold();
	hold_cancel(&hook); hold_cancel(&side);
	shell_notice_hide();
	shell_clear_pending_keys();
	returning_home = true;
	input_finish();
	while (depth > 1) page_pop();
}

void page_set_softkeys(page_t *p, const char *l, const char *m, const char *r)
{
	p->sk_left = l; p->sk_mid = m; p->sk_right = r;
	if (p == page_top()) page_refresh_softkeys();
}

static void fit_page_lists(page_t *page)
{
	static bool fitting;if(fitting)return;fitting=true;
	lv_obj_update_layout(page->root);
	unsigned count=lv_obj_get_child_count(page->root),visible=0;int other=0;
	lv_obj_t *list=NULL;
	for(unsigned i=0;i<count;i++) {
		lv_obj_t *child=lv_obj_get_child(page->root,i);
		if(lv_obj_has_flag(child,LV_OBJ_FLAG_HIDDEN) || lv_obj_has_flag(child,LV_OBJ_FLAG_IGNORE_LAYOUT))continue;
		visible++;
		if(lv_obj_check_type(child,&lv_list_class))list=child;else other+=lv_obj_get_height(child);
	}
	if(list) {
		int available=lv_obj_get_content_height(page->root)-other-(visible?visible-1:0)*lv_obj_get_style_pad_row(page->root,0);
		int fit=0,total=0,gap=lv_obj_get_style_pad_row(list,0);bool tall=false;
		for(unsigned i=0;i<lv_obj_get_child_count(list);i++) {
			lv_obj_t *row=lv_obj_get_child(list,i);if(lv_obj_has_flag(row,LV_OBJ_FLAG_HIDDEN) || lv_obj_has_flag(row,LV_OBJ_FLAG_IGNORE_LAYOUT))continue;
			/* A row taller than the page (a long emergency alert's text) can never be shown whole: the list takes the
			 * page and the row is read by scrolling. Fitted to whole rows it would be left out altogether:
			 * an alert longer than the page would show no text, or one line of it at a time. */
			if(lv_obj_get_height(row)>available)tall=true;
			total+=(total?gap:0)+lv_obj_get_height(row);if(total<=available)fit=total;
		}
		if(lv_obj_has_flag(list,LV_OBJ_FLAG_USER_1) || (tall && available>0)) lv_obj_set_flex_grow(list,1);
		else if(fit>0 && available>0) {
			lv_obj_set_flex_grow(list,0);
			bool resized=lv_obj_get_height(list)!=fit;
			if(resized)lv_obj_set_height(list,fit);
			lv_obj_update_layout(list);int scroll=lv_obj_get_scroll_y(list),maximum=total-fit;
			if(resized || !maximum || scroll<0 || scroll>maximum)
				lv_obj_scroll_to_y(list,scroll<0 || !maximum?0:scroll>maximum?maximum:scroll,LV_ANIM_OFF);
			if(lv_obj_get_scroll_x(list))lv_obj_scroll_to_x(list,0,LV_ANIM_OFF);
		}
	}
	fitting=false;
}
/* A row's keys are filed with the row as two event entries under an event number that is never sent: nothing to
 * allocate or free, and they go when the row goes. */
static uint32_t row_event;
static void row_keys_entry(lv_event_t *event) {(void)event;}
static void row_user_entry(lv_event_t *event) {(void)event;}
void page_row_keys(lv_obj_t *row, const struct page_row_keys *keys, void *user)
{
	if(!row_event)row_event=lv_event_register_id();
	lv_obj_add_event_cb(row,row_keys_entry,row_event,(void *)keys);lv_obj_add_event_cb(row,row_user_entry,row_event,user);
}
static const struct page_row_keys *row_keys(page_t *p, void **user)
{
	lv_obj_t *row=lv_group_get_focused(p->group);const struct page_row_keys *keys=NULL;
	if(!row || (p->searchable && p->search[0] && !p->search_has_matches))return NULL;
	for(uint32_t i=0;i<lv_obj_get_event_count(row);i++) {
		lv_event_dsc_t *entry=lv_obj_get_event_dsc(row,i);
		if(lv_event_dsc_get_cb(entry)==row_keys_entry)keys=lv_event_dsc_get_user_data(entry);
		else if(lv_event_dsc_get_cb(entry)==row_user_entry)*user=lv_event_dsc_get_user_data(entry);
	}
	return keys;
}
/* The label and the key come from this one test: the row's Options hold the left key unless the page has its own. */
static bool row_options(page_t *p, const struct page_row_keys *row)
{
	return row && row->options && !p->on_left && !(p->sk_left && p->sk_left[0]);
}
static bool field_menu(page_t *p);
/* A page that loads with nothing to show yet (no text, field or picture) shows that it is loading: no left or centre
 * action (they act on what has not arrived; a press waits for it, as type-ahead), unless its left action needs none
 * of the data, and after 500 ms the shared loading dash in the middle of the page (as Android's
 * ContentLoadingProgressBar: a load shorter than that shows nothing). A page that still shows its last rows keeps
 * them and its keys while it reloads. */
static lv_obj_t *loading_dash;
static lv_timer_t *loading_timer;
static bool shows_something(const lv_obj_t *obj)
{
	for (uint32_t i = 0; i < lv_obj_get_child_count(obj); i++) {
		const lv_obj_t *child = lv_obj_get_child(obj, (int32_t)i);
		if (lv_obj_has_flag(child, LV_OBJ_FLAG_HIDDEN)) continue;
		if ((lv_obj_check_type(child, &lv_label_class) && lv_label_get_text(child)[0]) || lv_obj_check_type(child, &lv_textarea_class) ||
		    lv_obj_check_type(child, &lv_image_class) || shows_something(child)) return true;
	}
	return false;
}
static bool page_loading_empty(const page_t *p)
{
	return p && p->input_pending && !shows_something(p->root);
}
static void loading_due(lv_timer_t *timer)
{
	(void)timer; loading_timer = NULL;
	page_t *p = page_top();
	if (loading_dash || !page_loading_empty(p) || busy) return;
	loading_dash = page_loading(content);
	lv_obj_add_flag(loading_dash, LV_OBJ_FLAG_FLOATING); lv_obj_center(loading_dash); lv_obj_move_foreground(loading_dash);
}
static void loading_refresh(page_t *p)
{
	if (page_loading_empty(p) && !busy) {
		if (!loading_dash && !loading_timer) { loading_timer = lv_timer_create(loading_due, 500, NULL); lv_timer_set_repeat_count(loading_timer, 1); }
		return;
	}
	if (loading_timer) { lv_timer_delete(loading_timer); loading_timer = NULL; }
	if (loading_dash) { lv_obj_delete(loading_dash); loading_dash = NULL; }
}

/* The row that has the focus is, or will be once the scroll now running ends, wholly out of view (Down at the
 * last such row scrolls on to what lies under it: direction_step). Nothing acts on a row that is not on the
 * screen, and the centre key says nothing for it. */
static bool focus_out_of_view(page_t *p)
{
 lv_obj_t *focused=lv_group_get_focused(p->group),*scroll=p->list?p->list:p->root;
 if(!focused || !scroll || lv_obj_get_parent(focused)!=scroll)return false;
 lv_area_t row,view;lv_obj_get_coords(focused,&row);lv_obj_get_coords(scroll,&view);
 lv_point_t end;lv_obj_get_scroll_end(scroll,&end);
 int32_t shift=end.y-lv_obj_get_scroll_y(scroll);
 return row.y2-shift<view.y1 || row.y1-shift>view.y2;
}
void page_refresh_softkeys(void)
{
	update_input_badge();
	page_t *p = page_top();
	busy_refresh(p);
	loading_refresh(p);
	if (!p) return;
	bool loading = page_loading_empty(p);
	title_show(p);
	fit_page_lists(p);
	bool home = !p->title[0];
	if (home) {
		unsigned count = apps_notifications_count();
		if (count > 99) lv_label_set_text(bell_count, "99+"); else lv_label_set_text_fmt(bell_count, "%u", count);
		if (count) lv_obj_remove_flag(bell_count, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(bell_count, LV_OBJ_FLAG_HIDDEN);
		lv_obj_add_flag(sk_l, LV_OBJ_FLAG_HIDDEN); lv_obj_add_flag(sk_r, LV_OBJ_FLAG_HIDDEN);
		lv_obj_remove_flag(sk_l_icon, LV_OBJ_FLAG_HIDDEN); lv_obj_remove_flag(sk_r_icon, LV_OBJ_FLAG_HIDDEN);
	} else {
		lv_obj_remove_flag(sk_l, LV_OBJ_FLAG_HIDDEN); lv_obj_remove_flag(sk_r, LV_OBJ_FLAG_HIDDEN);
		lv_obj_add_flag(sk_l_icon, LV_OBJ_FLAG_HIDDEN); lv_obj_add_flag(sk_r_icon, LV_OBJ_FLAG_HIDDEN);
	}
	void *user=NULL;const struct page_row_keys *row=row_keys(p,&user);
	lv_label_set_text(sk_l, row_options(p,row) || field_menu(p) ? "Options" : p->sk_left && (!loading || p->left_ready) ? p->sk_left : "");
	lv_obj_t *f = lv_group_get_focused(p->group);
	const char *middle=row && row->centre ? row->centre(user) : p->sk_mid ? p->sk_mid:"";
	if(!*middle && f && lv_obj_check_type(f,&lv_dropdown_class))middle=lv_dropdown_is_open(f)?"Select":"Change";
	if((p->searchable && p->search[0] && !p->search_has_matches) || loading || focus_out_of_view(p))middle="";
	lv_label_set_text(sk_m,middle);
	/* Erase only while there is something to erase; an empty field leaves the page's own right key (Back). */
	bool erasable = f && lv_obj_check_type(f, &lv_textarea_class) && lv_textarea_get_text(f)[0];
	lv_label_set_text(sk_r, (erasable || (p->searchable && p->search[0])) ? "Erase" : p->sk_right ? p->sk_right : "");
 if(busy || shell_notice_visible()){
  lv_obj_remove_flag(sk_l,LV_OBJ_FLAG_HIDDEN);lv_obj_remove_flag(sk_r,LV_OBJ_FLAG_HIDDEN);
  lv_obj_add_flag(sk_l_icon,LV_OBJ_FLAG_HIDDEN);lv_obj_add_flag(sk_r_icon,LV_OBJ_FLAG_HIDDEN);
  lv_label_set_text(sk_l,"");lv_label_set_text(sk_m,busy?"":"Open");lv_label_set_text(sk_r,busy?(p->busy_cancel?"Cancel":""):"Dismiss");
 }

}

static void control_focused(lv_event_t *event)
{
	page_focus_surface(lv_event_get_target(event));
	if (lv_event_get_code(event) == LV_EVENT_FOCUSED) page_refresh_softkeys();
}
static void dropdown_clamp(void *object)
{
	lv_obj_t *dropdown=object;
	if(!lv_obj_is_valid(dropdown) || !lv_obj_check_type(dropdown,&lv_dropdown_class) || !lv_dropdown_is_open(dropdown))return;
	lv_obj_t *list=lv_dropdown_get_list(dropdown);int top=STATUS_H+TITLE_H,bottom=SCR_H-SOFT_H;
	lv_obj_set_style_max_height(list,bottom-top,0);lv_obj_update_layout(list);lv_area_t bounds;lv_obj_get_coords(list,&bounds);
	if(bounds.y2>=bottom)lv_obj_set_y(list,bottom-lv_obj_get_height(list));
	else if(bounds.y1<top)lv_obj_set_y(list,top);
}
static void dropdown_event(lv_event_t *event)
{
	if(lv_event_get_code(event)==LV_EVENT_READY)lv_async_call(dropdown_clamp,lv_event_get_target(event));
	page_refresh_softkeys();
}
lv_obj_t *page_add_focusable(page_t *p, lv_obj_t *o)
{
	/* Keep the content box identical before/after focus. Otherwise adding
	 * the focus border makes text/icons jump by one pixel on every key. */
	if(!lv_obj_get_style_border_width(o,LV_PART_MAIN))lv_obj_add_style(o,&st_border_reserve,0);
	lv_obj_add_event_cb(o,control_focused,LV_EVENT_FOCUSED,NULL);
	lv_obj_add_event_cb(o,control_focused,LV_EVENT_DEFOCUSED,NULL);
	if(lv_obj_check_type(o,&lv_dropdown_class)) {
		lv_obj_add_event_cb(o,dropdown_event,LV_EVENT_READY,NULL);lv_obj_add_event_cb(o,dropdown_event,LV_EVENT_CANCEL,NULL);
	}
	lv_obj_add_style(o, &st_focus, LV_STATE_FOCUSED);
	lv_obj_add_style(o, &st_focus, LV_STATE_FOCUS_KEY);
	lv_group_add_obj(p->group, o);                  /* the first control is focused here, on its focus fill */
	lv_obj_add_flag(o, LV_OBJ_FLAG_SCROLL_ON_FOCUS);
	lv_obj_add_style(o, &st_motion, 0);             /* after: that first focus does not animate */
	if(lv_obj_check_type(o,&lv_slider_class))
		lv_obj_add_style(o,&st_slider_knob,LV_PART_KNOB|LV_STATE_FOCUSED);
	return o;
}

lv_obj_t *page_list(page_t *p)
{
	lv_obj_t *l = lv_list_create(p->root);p->list=l;
	lv_obj_set_width(l, lv_pct(100));
	lv_obj_set_flex_grow(l, 1);
	lv_obj_set_style_pad_all(l, 0, 0);
	lv_obj_set_style_radius(l,0,0);lv_obj_set_style_shadow_width(l,0,0);
	lv_obj_set_style_border_width(l, 0, 0);
	lv_obj_set_style_bg_opa(l, LV_OPA_TRANSP, 0);
	lv_obj_set_style_pad_row(l,0,0);
	lv_obj_set_scroll_dir(l,LV_DIR_VER);
	return l;
}

void page_row_style(lv_obj_t *row, bool two_lines)
{
	lv_obj_set_width(row,lv_pct(100));
	lv_obj_set_height(row,two_lines ? 56:44);
	lv_obj_set_style_radius(row,0,0);
	lv_obj_set_style_radius(row,0,LV_STATE_FOCUSED);
	lv_obj_set_style_radius(row,0,LV_STATE_FOCUS_KEY);
	lv_obj_set_style_shadow_width(row,0,0);
	lv_obj_set_style_shadow_width(row,0,LV_STATE_FOCUSED);
	lv_obj_set_style_shadow_width(row,0,LV_STATE_FOCUS_KEY);
	/* The toolkit theme widens a focused or pressed list button by its default padding on each side; a row
	 * that does not span the list (a message bubble) is then drawn outside its box and cut by the list. */
	lv_obj_set_style_transform_width(row,0,LV_STATE_FOCUS_KEY);
	lv_obj_set_style_transform_width(row,0,LV_STATE_PRESSED);
	lv_obj_set_style_bg_opa(row,LV_OPA_TRANSP,0);
	lv_obj_add_style(row,&st_row_divider,0);
	lv_obj_set_style_pad_hor(row,8,0);lv_obj_set_style_pad_ver(row,7,0);
	lv_obj_set_style_pad_column(row,8,0);
	lv_obj_set_flex_flow(row,LV_FLEX_FLOW_ROW);
	lv_obj_set_flex_align(row,LV_FLEX_ALIGN_START,LV_FLEX_ALIGN_CENTER,LV_FLEX_ALIGN_CENTER);
}

lv_obj_t *list_item(page_t *p, lv_obj_t *list, const char *icon, const char *text,
		    lv_event_cb_t cb, void *user)
{
	bool drawn=page_symbol_drawn(icon);
	/* "" keeps the icon column empty (a list of choices that marks only the chosen one): an icon drawn with no
	 * opacity, so the row lays out exactly as a marked one. "" itself never reaches the toolkit as an image: an
	 * empty string reads as an image descriptor, past its end (ASan sweep). */
	bool blank=icon && !icon[0];
	lv_obj_t *b = lv_list_add_button(list, drawn?NULL:blank?LV_SYMBOL_OK:icon, text);
	if(drawn)page_drawn_icon(b,icon,0);
	else if(blank)lv_obj_set_style_opa(lv_obj_get_child(b,0),LV_OPA_TRANSP,0);
	page_row_style(b,strchr(text,'\n')!=NULL);
	if(icon) {
		lv_obj_t *glyph=lv_obj_get_child(b,0);
		lv_obj_set_width(glyph,22);
		if(!drawn)lv_obj_set_style_text_align(glyph,LV_TEXT_ALIGN_CENTER,0);
	}
	lv_obj_t *lbl = lv_obj_get_child(b, -1);
	if (lbl && lv_obj_check_type(lbl, &lv_label_class)) {
        lv_label_set_long_mode(lbl, LV_LABEL_LONG_DOT);
        lv_obj_set_width(lbl,0);lv_obj_set_flex_grow(lbl,1);
        /* A fixed height, one line or two, so a long title ends in "..." instead of wrapping (an unsaved number
         * broke mid-digit onto a second line in Call history). */
        const lv_font_t *font=lv_obj_get_style_text_font(lbl,0);
        lv_obj_set_height(lbl,strchr(text,'\n')?2*font->line_height+lv_obj_get_style_text_line_space(lbl,0):font->line_height);
    }
	if (cb) lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, user);
	page_add_focusable(p, b);
	return b;
}

lv_obj_t *page_label(lv_obj_t *parent, const char *text, const lv_font_t *font)
{
	lv_obj_t *l = lv_label_create(parent);
	lv_label_set_text(l, text);
	lv_obj_set_width(l, lv_pct(100));
	lv_label_set_long_mode(l, LV_LABEL_LONG_WRAP);
	if (font) lv_obj_set_style_text_font(l, font, 0);
	return l;
}

/* Empty or unavailable state of a list/page: one short line, centred in its container (like Gallery's). */
lv_obj_t *page_empty(lv_obj_t *parent, const char *text)
{
	lv_obj_t *l = lv_label_create(parent);
	lv_label_set_text(l, text);
	/* Restore the list's flexible height without leaving a minimum that
	 * would clip rows when a search or reload makes it nonempty again. */
	if(lv_obj_check_type(parent,&lv_list_class))lv_obj_set_flex_grow(parent,1);
	lv_obj_scroll_to(parent,0,0,LV_ANIM_OFF);
	lv_obj_add_flag(l, LV_OBJ_FLAG_IGNORE_LAYOUT);
	lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
	lv_obj_set_style_text_opa(l, LV_OPA_70, 0);
	lv_obj_center(l);
	return l;
}

#define TA_NUMERIC ((void *)1)
#define TA_PHONE ((void *)2)

void page_phone_input(lv_obj_t *field)
{
 lv_obj_set_user_data(field, TA_PHONE);
}

static bool numeric_field(lv_obj_t *field)
{
 void *kind=lv_obj_get_user_data(field);
 return kind==TA_NUMERIC || kind==TA_PHONE;
}
static void textarea_changed(lv_event_t *e) { (void)e; page_refresh_softkeys(); }
lv_obj_t *page_textarea(page_t *p, lv_obj_t *parent, const char *placeholder,
			bool numeric, bool password, bool one_line)
{
	lv_obj_t *ta = lv_textarea_create(parent);
	lv_obj_set_width(ta, lv_pct(100));
	lv_textarea_set_placeholder_text(ta, placeholder);
	lv_textarea_set_one_line(ta, one_line);
	lv_textarea_set_password_mode(ta, password);
	if (password) lv_textarea_set_password_show_time(ta, 1200);
	if (numeric) lv_obj_set_user_data(ta, TA_NUMERIC);
	lv_obj_add_style(ta, &st_motion, 0);
	lv_group_add_obj(p->group, ta);
	lv_obj_add_flag(ta, LV_OBJ_FLAG_SCROLL_ON_FOCUS);
	lv_obj_set_style_outline_width(ta, 0, LV_STATE_FOCUS_KEY);
	lv_obj_set_style_border_color(ta, lv_color_hex(FLIP_ACCENT_HEX), LV_STATE_FOCUSED);
	lv_obj_add_style(ta, &st_placeholder, LV_PART_TEXTAREA_PLACEHOLDER);
	lv_obj_add_event_cb(ta, textarea_changed, LV_EVENT_VALUE_CHANGED, NULL);   /* Erase/Back label follows the text */
	return ta;
}

/* ------------------------------------------------------- toast / busy */
static void toast_show(const char *msg, bool outcome)
{
	page_t *top = page_top();
	int in_front = job_completion_in_front();             /* -1: said now, about the page in front */
	if (!outcome && in_front == 0) return;
	long long now = plat_now_ms();
	if (outcome) {
		/* One newest outcome, including when the visible label is later covered. */
		toast_kept[0] = 0;
		if (in_front != 1 && top && top->urgent) {
			toast_outcome = false;
			toast_keep(msg, now);
			return;
		}
	}
	toast_put(msg, outcome, top, now);
}
void shell_toast(const char *msg) { toast_show(msg, false); }
void shell_toast_outcome(const char *msg) { toast_show(msg, true); }

static void busy_refresh(page_t *page)
{
 busy=page && page->busy_text[0];
 if(busy) {
  if(!busy_spinner){busy_spinner=page_loading(busy_box);lv_obj_move_to_index(busy_spinner,0);}
  lv_label_set_text(busy_lbl,page->busy_text);
  lv_obj_remove_flag(busy_box,LV_OBJ_FLAG_HIDDEN);
 } else {
  if(busy_spinner){lv_obj_delete(busy_spinner);busy_spinner=NULL;}
  lv_obj_add_flag(busy_box,LV_OBJ_FLAG_HIDDEN);
 }
}
void page_busy(page_t *page,const char *text,page_fn cancel)
{
 /* Completion adapters resolve their own generation before calling. Ignore a
  * page already removed from the stack, including during its destructor. */
 bool live=false;for(int i=0;i<depth;i++)if(stack[i]==page){live=true;break;}
 if(!live)return;
 snprintf(page->busy_text,sizeof page->busy_text,"%s",text?text:"");
 page->busy_cancel=text?cancel:NULL;
 if(page==page_top()){if(text){stop_key_hold();shell_notice_hide();}page_refresh_softkeys();}
}

/* A stock status-bar icon: shown to the left of the one before it, or hidden. */
static void status_icon(lv_obj_t *icon, bool shown, lv_obj_t **right)
{
	if (!shown) { lv_obj_add_flag(icon, LV_OBJ_FLAG_HIDDEN); return; }
	lv_obj_remove_flag(icon, LV_OBJ_FLAG_HIDDEN);
	lv_obj_align_to(icon, *right, LV_ALIGN_OUT_LEFT_MID, -4, 0);
	*right = icon;
}
static void mark_set(bool *mark, bool on)
{
	if (*mark == on) return;
	*mark = on;
	shell_tick();
}
void shell_set_wifi(bool connected) { mark_set(&wifi_up, connected); }
bool shell_wifi_connected(void) { return wifi_up; }
void shell_set_media_mark(bool playing) { mark_set(&media_mark, playing); }
/* The Bluetooth icon (owner, 2026-12-25): hidden while Bluetooth is off, grey with nothing connected, white with a device,
 * in turn grey and white while a scan, a pairing or a file is under way. The timer lives only then, and only while the
 * screen is lit; the next tick starts it again. */
static lv_timer_t *bluetooth_blink;
static bool bluetooth_lit;
static void bluetooth_show(void)
{
	enum bt_status status = bt_status();
	bool lit = status == BT_STATUS_BUSY ? bluetooth_lit : status == BT_STATUS_CONNECTED;
	lv_obj_set_style_text_color(bluetooth_icon, lv_color_hex(lit ? STATUS_LIT_HEX : STATUS_UNLIT_HEX), 0);
}
static void bluetooth_turn(lv_timer_t *timer)
{
	bluetooth_lit = !bluetooth_lit;
	if (bt_status() != BT_STATUS_BUSY || !plat_screen_on()) { lv_timer_delete(timer); bluetooth_blink = NULL; }
	bluetooth_show();
}
static void bluetooth_status(lv_obj_t **right)
{
	enum bt_status status = bt_status();
	if (status == BT_STATUS_BUSY && !bluetooth_blink && plat_screen_on()) bluetooth_blink = lv_timer_create(bluetooth_turn, 500, NULL);
	bluetooth_show();
	status_icon(bluetooth_icon, status != BT_STATUS_OFF, right);
}
/* The wired jack (MT6357 ACCDET switches; flip-jack.h). The audio owner reads the same events and moves the sound;
 * here the status bar shows it (stock PhoneStatusBarPolicy.updateHeadsetPlug: stat_sys_headset_mic with a
 * microphone, stat_sys_headset without) and the pages that play or call follow it. */
void shell_switch(int code, int value)
{
	if (code == SW_LID) {
		shell_key(K_LID, !!value);
		return;
	}

	if (code < 0 || code > SW_LINEOUT_INSERT) return;
	switch_bits = value ? switch_bits | 1u << code : switch_bits & ~(1u << code);
	int next = flip_jack_device(switch_bits);
	if (next == jack) return;
	jack = next;
	if (!jack) hold_cancel(&hook);                     /* the driver may clear the switches before the key */
	music_headset_changed(jack != FLIP_JACK_NONE);
	media_headset_changed(jack);
	apps_headset_changed(jack);
	shell_tick();
}
int shell_headset(void) { return jack; }

/* ----------------------------------------------------------- multi-tap */
enum { M_T9, M_abc, M_Abc, M_ABC, M_123, M_COUNT };
static const char *mode_names[M_COUNT] = { "T9", "abc", "Abc", "ABC", "123" };
static int tmode = M_T9;
#define taps multitap_letters
#define sym_taps multitap_symbols
const char *shell_multitap_set(int key) { return key == 10 ? sym_taps : key >= 0 && key <= 9 ? taps[key] : ""; }
static int tap_key = -1, tap_idx;
static long long tap_deadline;
static lv_obj_t *tap_ta;
static lv_obj_t *mode_ta, *pred_ta;
static T9 prediction;
static size_t pred_rendered;
static bool pred_capital;

const char *shell_input_mode(void) { return mode_names[tmode]; }
static void input_preferences_init(void) { tmode = settings_read_int("predictive_text", 1) ? M_T9 : M_Abc; }
void shell_set_predictive(bool enabled)
{
	input_finish(); tmode = enabled ? M_T9 : M_Abc; shell_tick();
}

static void update_input_badge(void)
{
	if (!input_badge) return;
	page_t *p = page_top();
	lv_obj_t *f = p ? lv_group_get_focused(p->group) : NULL;
	bool typing = f && lv_obj_check_type(f, &lv_textarea_class);
	if (typing) input_focus(f);
	if (typing || (p && p->input_badge[0])) {               /* a field's mode, or a page's own (the Terminal) */
		lv_label_set_text(input_badge, !typing ? p->input_badge : numeric_field(f) ? "123" : mode_names[tmode]);
		lv_obj_remove_flag(input_badge, LV_OBJ_FLAG_HIDDEN);
		typing = true;
	} else lv_obj_add_flag(input_badge, LV_OBJ_FLAG_HIDDEN);
	lv_obj_set_width(title_lbl, typing ? SCR_W - 100 : SCR_W - 12);
}


static void tap(lv_obj_t *ta, int key)
{
	long long t = plat_now_ms();
	const char *set = key == 10 ? sym_taps : taps[key];
	if (tap_key == key && tap_ta == ta && t < tap_deadline) {
		tap_idx++;
		lv_textarea_delete_char(ta);
	} else {
		if (tap_key >= 0 && tap_ta == ta && tmode == M_Abc) tmode = M_abc;   /* previous letter done */
		tap_key = key; tap_idx = 0; tap_ta = ta;
	}
	tap_deadline = t + MULTITAP_MS;
	char c = set[tap_idx % strlen(set)];
	if ((tmode == M_ABC || tmode == M_Abc) && c >= 'a' && c <= 'z') c -= 32;
	lv_textarea_add_char(ta, (uint32_t)c);
	shell_tick();
}

static void tap_end(void)
{
	if (tap_key >= 0 && tmode == M_Abc) tmode = M_abc;
	tap_key = -1;
}

/* A symbol from the Symbols table into the field that opened it (if it is still there) */
static void field_symbol(const char *text, void *user)
{
	lv_obj_t *field = user;
	if (lv_obj_is_valid(field)) lv_textarea_add_text(field, text);
	shell_tick();
}
static void input_finish(void);
static void input_finish(void)
{
	tap_end();
	t9_reset(&prediction); pred_ta = NULL; pred_rendered = 0;
}
static void input_forget(void) { mode_ta = NULL; }
/* A field changed between digits and text (a PIN stage after a password one): its entry mode starts afresh. */
void page_textarea_numeric(lv_obj_t *field, bool numeric)
{
	lv_obj_set_user_data(field, numeric ? TA_NUMERIC : NULL);
	if (field == mode_ta) { input_finish(); input_forget(); }
}
/* ------------------------------------------------------- copy and paste */
/* One clipboard for the whole GUI: text only, in memory, never written anywhere nor logged, gone when the GUI
 * restarts. Stock has none (docs/ui/STANDARD.md, "Copy and paste: not in stock"). */
static char *clipboard;
void page_clipboard_copy(const char *text)
{
	if (!text || !text[0]) { shell_toast("Nothing to copy"); return; }
	char *copy = strdup(text);
	if (!copy) { shell_toast("Memory unavailable"); return; }
	free(clipboard); clipboard = copy;
	shell_toast_outcome("Copied");
}
static lv_obj_t *focused_field(void)
{
	page_t *p = page_top();
	lv_obj_t *f = p ? lv_group_get_focused(p->group) : NULL;
	return f && lv_obj_check_type(f, &lv_textarea_class) ? f : NULL;
}
static size_t utf8_chars(const char *s) { size_t n = 0; for (; *s; s++) n += ((unsigned char)*s & 0xc0) != 0x80; return n; }
/* What FIELD takes of TEXT, into OUT (as long as TEXT). A number field: the first number in it, its dial characters
 * only ("+1 (555) 010-0199" or the code in "Your code is 123456."; the spaces, dashes, dots, brackets and slashes
 * that write a number out are left behind, anything else ends it, so two numbers never run into one), its + kept
 * only where the field's number starts. A one-line field: no line breaks. A field with its own set of characters:
 * only those. */
static void paste_filter(lv_obj_t *f, const char *text, char *out)
{
	bool numeric = numeric_field(f), one_line = lv_textarea_get_one_line(f);
	const char *accepted = lv_textarea_get_accepted_chars(f), *typed = lv_textarea_get_text(f);
	bool plus = lv_obj_get_user_data(f) == TA_PHONE && lv_textarea_get_cursor_pos(f) == 0 && typed[0] != '+';
	bool started = false;
	size_t n = 0;
	for (const char *s = text; *s; s++) {
		char c = *s;
		if (numeric) {
			bool dial = (c >= '0' && c <= '9') || c == '*' || c == '#' || (c == '+' && !started);
			if (!dial && started && !strchr(" -.()/", c)) break;
			if (dial) started = true;
			if (!dial || (c == '+' && !plus)) continue;
		} else if (c == '\t' || (one_line && c == '\n')) c = ' ';
		else if (c == '\r' || ((unsigned char)c < 0x20 && c != '\n')) continue;
		if (accepted && !strchr(accepted, c)) continue;
		out[n++] = c;
	}
	out[n] = 0;
}
static void field_copy(void *user) { (void)user; lv_obj_t *f = focused_field(); if (f) page_clipboard_copy(lv_textarea_get_text(f)); }
/* At the cursor, whole or not at all: a paste that would pass the field's limit is refused, never cut. */
static void field_paste(void *user)
{
	(void)user;
	lv_obj_t *f = focused_field();
	if (!f || !clipboard) return;
	input_finish();
	char *text = malloc(strlen(clipboard) + 1);
	if (!text) { shell_toast("Memory unavailable"); return; }
	paste_filter(f, clipboard, text);
	uint32_t max = lv_textarea_get_max_length(f);
	if (!text[0]) shell_toast(numeric_field(f) ? "No number to paste" : "Nothing to paste");
	else if (max && utf8_chars(lv_textarea_get_text(f)) + utf8_chars(text) > max) shell_toast("Too long to paste");
	else {
		/* Filtered and measured above: inserted in one change, not character by character (which LVGL does for a
		 * field with a limit), so a long text is one VALUE_CHANGED (the composer's counter and draft run once). */
		const char *accepted = lv_textarea_get_accepted_chars(f);
		lv_textarea_set_max_length(f, 0); lv_textarea_set_accepted_chars(f, NULL);
		lv_textarea_add_text(f, text);
		lv_textarea_set_max_length(f, max); lv_textarea_set_accepted_chars(f, accepted);
	}
	free(text);
	page_refresh_softkeys();
}
#define FIELD_NO_CLIPBOARD LV_OBJ_FLAG_USER_2
void page_field_no_clipboard(lv_obj_t *field) { lv_obj_add_flag(field, FIELD_NO_CLIPBOARD); }
/* Copy (the field's whole text; never a secret field's) and Paste (while the clipboard holds text). */
unsigned page_field_options(struct page_option *items, unsigned room)
{
	lv_obj_t *f = focused_field();
	unsigned n = 0;
	if (f && lv_obj_has_flag(f, FIELD_NO_CLIPBOARD)) return 0;
	if (f && n < room && !lv_textarea_get_password_mode(f) && lv_textarea_get_text(f)[0])
		items[n++] = (struct page_option){LV_SYMBOL_COPY, "Copy", field_copy};
	if (f && n < room && clipboard) items[n++] = (struct page_option){LV_SYMBOL_PASTE, "Paste", field_paste};
	return n;
}
/* A field on a page whose left key is free: the left key is "Options" with the field's own entries. */
static bool field_menu(page_t *p)
{
	struct page_option items[2];
	return p == page_top() && !p->on_left && !(p->sk_left && p->sk_left[0]) && !p->input_pending && page_field_options(items, 2);
}
static void field_menu_open(void)
{
	struct page_option items[2];
	unsigned n = page_field_options(items, 2);
	if (n) page_options(items, n, NULL);
}
static void input_focus(lv_obj_t *ta)
{
	if (ta == mode_ta) return;
	input_finish(); mode_ta = ta;
	/* A field marked LV_OBJ_FLAG_USER_1 starts with digits (PIN or a reply to a network menu), a secret or an address
	 * (LV_OBJ_FLAG_USER_3) with small letters, neither being words; # still switches. */
	tmode = ta && lv_obj_has_flag(ta, LV_OBJ_FLAG_USER_1) ? M_123 :
		ta && (lv_textarea_get_password_mode(ta) || lv_obj_has_flag(ta, LV_OBJ_FLAG_USER_3)) ? M_abc : M_T9;
}
static void pred_remove(void)
{
	while (pred_rendered) { lv_textarea_delete_char(pred_ta); pred_rendered--; }
}
static void pred_render(void)
{
	char word[T9_MAX + 1];
	snprintf(word, sizeof word, "%s", t9_word(&prediction));
	if ((pred_capital || !strcmp(word, "i")) && word[0] >= 'a' && word[0] <= 'z') word[0] -= 32;
	lv_textarea_add_text(pred_ta, word);
	pred_rendered = strlen(word);
}
static void pred_digit(lv_obj_t *ta, int digit)
{
	tap_end();
	if (!pred_ta) {
		pred_ta = ta;
		uint32_t pos = lv_textarea_get_cursor_pos(ta);
		const char *text = lv_textarea_get_text(ta);
		while (pos && text[pos - 1] == ' ') pos--;
		pred_capital = !pos || text[pos - 1] == '.' || text[pos - 1] == '!' || text[pos - 1] == '?' || text[pos - 1] == '\n';
	}
	if (prediction.length >= T9_MAX) { shell_toast("Word limit"); return; }
	pred_remove(); t9_digit(&prediction, digit); pred_render();
}

/* --------------------------------------------------------- key dispatch */
static bool lid_closed, lid_initialized;
static long long end_pressed_at;
static bool end_down, end_handled, end_wake_only;
bool shell_end_pressed(void) {return end_down;}
/* Something on screen that must stay visible without a key, like a ringing alarm (stock FLAG_KEEP_SCREEN_ON). */
static bool screen_kept;
void shell_keep_screen_on(bool on) { screen_kept = on; }
bool shell_returning_home(void) {return returning_home;}
static lv_timer_t *end_hold_timer;
#define END_HOLD_MS 800

static void cancel_end_hold(void)
{
	if (end_hold_timer) lv_timer_delete(end_hold_timer);
	end_hold_timer = NULL;
	end_down = false;
}

static void end_open_power(void)
{
	end_handled = true;
	input_finish();
	apps_open_power();
}

static void end_hold_elapsed(lv_timer_t *timer)
{
	(void)timer;
	end_hold_timer = NULL;
	if (end_down && !lid_closed) end_open_power();
}

void shell_home(void)
{
	shell_notice_hide();
	shell_clear_pending_keys();
	returning_home = true;
	job_cancel_all();
	input_finish();
	motion_home();
	while (depth > 1) page_pop();
	returning_home = false;
	page_busy(page_top(),NULL,NULL);
	sim_lock_home();          /* a locked SIM's unlock screen is the floor, as stock's keyguard */
}
static void go_home(void)     /* End */
{
	if (toast_until && !toast_outcome) toast_hide();   /* a page's toast goes, even on Home */
	alerts_ack_visible();
	music_end_key();                       /* before the call ends: one it waits for goes on after it */
	apps_end_call();
	shell_home();
	plat_backlight(true);
}

static lv_timer_t *hold_timer;
static page_t *held_page;
static int held_code;
static lv_obj_t *held_phone_field;
static long long phone_zero_pressed_at;
enum { PHONE_ZERO_HOLD_MS = 500 };

static void held_step(lv_timer_t *timer);
static void arm_key_hold(page_t *page,int code,unsigned delay)
{
 if(!hold_timer)hold_timer=lv_timer_create(held_step,delay,NULL);
 if(!hold_timer)return;
 held_page=page;held_code=code;
 lv_timer_set_period(hold_timer,delay);
 lv_timer_reset(hold_timer);
 lv_timer_resume(hold_timer);
}

static void stop_key_hold(void)
{
 held_page=NULL;held_phone_field=NULL;
 if(hold_timer)lv_timer_pause(hold_timer);
}

static void finish_phone_zero(void)
{
 page_t *page=page_top();
 lv_obj_t *field=held_phone_field;
 bool focused=page && page==held_page && lv_group_get_focused(page->group)==field;
 stop_key_hold();
 if(!focused || !plat_screen_on() || lid_closed || busy || shell_notice_visible() ||
    lv_textarea_get_cursor_pos(field)!=1 || lv_textarea_get_text(field)[0]!='0')return;
 lv_textarea_delete_char(field);
 lv_textarea_add_char(field,'+');
}

static bool may_hold(page_t *p,int code)
{
 if(!p || p==stack[0] || !plat_screen_on() || lid_closed || shell_notice_visible() || busy || p->input_pending || deferred_count)
  return false;
 if(code==K_UP || code==K_DOWN || code==K_LEFT || code==K_RIGHT)return true;
 if(code!=K_SOFT_RIGHT)return false;
 lv_obj_t *focused=lv_group_get_focused(p->group);
 return (focused && lv_obj_check_type(focused,&lv_textarea_class) && lv_textarea_get_text(focused)[0])
     || (p->searchable && p->search[0]);
}

static void direction_step(page_t *p,int count,bool repeat)
{
 motion_select();
 lv_obj_t *focused=lv_group_get_focused(p->group);
 if(!focused) {
  lv_obj_t *scroll=p->list?p->list:p->root;
  if(!page_scroll_step(scroll,count<0?-36:36) && repeat)stop_key_hold();
  return;
 }
 /* A row taller than the screen (a long message) is read through first: Down/Up scroll within it until its edge
  * shows, then move on (stock ListView with a tall item). */
 if(abs(count)==1 && !p->grid_cols) {
  lv_obj_t *scroll=p->list?p->list:p->root;
  lv_area_t view,row;lv_obj_get_coords(scroll,&view);lv_obj_get_coords(focused,&row);
  int beyond=count>0?row.y2-view.y2:view.y1-row.y1, page=(view.y2-view.y1)*3/4;
  if(beyond>4) {
   int step=beyond<page?beyond+4:page;
   lv_obj_scroll_by_bounded(scroll,0,count>0?-step:step,LV_ANIM_OFF);
   return;
  }
 }
 for(int i=0;i<abs(count);i++) {
  if(count>0)lv_group_focus_next(p->group);else lv_group_focus_prev(p->group);
  if(page_top()!=p)return;
  lv_obj_t *next=lv_group_get_focused(p->group);
  if(next==focused) {
   /* At the last row that takes the focus (or the first): what lies beyond it without taking the focus (the
    * facts under a page's switches) comes into view a step at a time, as stock's ListView scrolls on to rows that
    * cannot be selected; otherwise such rows below the page could not be seen at all. Not in a grid. */
   if(!p->grid_cols) {        /* and the focused row is not pulled back into view below: return, not break */
    if(page_scroll_step(p->list?p->list:p->root,count>0?48:-48))page_refresh_softkeys();
    else if(repeat)stop_key_hold();
    return;
   }
   if(repeat)stop_key_hold();
   break;
  }
  focused=next;
 }
 /* The list follows the selection at once, as Android's ListView does for arrow keys. LVGL animates
  * scroll-on-focus for 200-400 ms whatever the style says and restarts it on every held step, so the
  * selection used to sit below the edge until the list caught up. */
 if(focused && lv_obj_has_flag(focused,LV_OBJ_FLAG_SCROLL_ON_FOCUS))lv_obj_scroll_to_view_recursive(focused,LV_ANIM_OFF);
}

static void dispatch_key(int code,int value)
{
	if (code == K_LID) {
        shell_notice_hide();
		bool closed = value != 0;
		bool first = !lid_initialized;
		bool changed = !first && closed != lid_closed;
		if (changed) { cancel_end_hold(); hold_cancel(&side); }
		lid_closed = closed; lid_initialized = true;
        plat_set_lid(closed);
		if (changed) apps_lid_changed(closed);
		tap_end();
		if (first || closed) plat_backlight(!closed);
		if (!closed) shell_wake_for_notice();
		if (lid_closed) outer_wake(false);
		else plat_outer(false);
		return;
	}
	if (code == K_POWER) {
		if (value == 1 && !end_down) {
			/* As stock (PhoneWindowManager: TelecomManager.endCall() on key down takes the key): End while a
			 * call rings or is up only ends it. No Home, no Power menu; the page under the call stays. */
			bool ended = apps_end_call();
			end_down = true;
			end_pressed_at = plat_now_ms(); end_handled = ended;
			end_wake_only = !plat_screen_on();
			if (!lid_closed) {
				plat_backlight(true);
				if (!ended) end_hold_timer = lv_timer_create(end_hold_elapsed, END_HOLD_MS, NULL);
				if (end_hold_timer) lv_timer_set_repeat_count(end_hold_timer, 1);
			}
		} else if (value == 0 && end_down) {
			/* A release queued after the deadline still counts as a hold if
			 * the renderer has not dispatched the timer yet. */
			if (!end_handled && !lid_closed && plat_now_ms()-end_pressed_at >= END_HOLD_MS)
				end_open_power();
			cancel_end_hold();
			if (!end_handled && !end_wake_only && !lid_closed) {
				page_t *p = page_top();
				if (busy || shell_notice_visible() || !p || !p->on_end || !p->on_end(p)) go_home();
			}
		}
		last_input = plat_now_ms();
		return;
	}
	if (lid_closed) { closed_key(code, value); return; }
	if (value == 0) return;
	bool repeat = value == 2;
	if (notice_key(code, repeat)) return;
	last_input = plat_now_ms();
	if (code == K_RINGER) { if (!repeat) apps_ringer_key(); return; }
	if (code == K_VOLUP || code == K_VOLDOWN) {
		page_t *top = page_top();
		if (!(top && top->volume_keys && top->on_key && plat_screen_on() && top->on_key(top, code))) apps_volume_key(code);
		return;
	}
	if (!plat_screen_on()) { if (!repeat) plat_backlight(true); return; }
	if(busy) {
  page_t *owner=page_top();
  if(!repeat && (code==K_CALL || (code==K_MESSAGES && !sim_lock_restricted()))) {
   shell_clear_pending_keys();input_finish();
   if(code==K_CALL)apps_open_dialer(-1);else apps_open_messages();
  } else if(!repeat && (code==K_BACK || code==K_SOFT_RIGHT)) {
   if(owner->busy_cancel)owner->busy_cancel(owner);else shell_toast("In progress");
  }
  return;
 }

	if (repeat && code != K_UP && code != K_DOWN && code != K_LEFT && code != K_RIGHT && code != K_SOFT_RIGHT)
		return;

	page_t *p = page_top();
	if (!p) return;
	lv_obj_t *f = lv_group_get_focused(p->group);
	bool is_ta = f && lv_obj_check_type(f, &lv_textarea_class);
	bool numeric = is_ta && numeric_field(f);
	input_focus(is_ta ? f : NULL);

#ifdef FLIP_HAVE_NATIVE_DRM
	const char *native = getenv("FLIPUI_DRM");

	if (native && !strcmp(native, "1") &&
	    code == K_BACK && is_ta &&
	    (prediction.length || lv_textarea_get_text(f)[0]))
		code = K_SOFT_RIGHT;
#endif

	if (code == K_BACK) {
		shell_clear_pending_keys();
		input_finish();
		if(f && lv_obj_check_type(f,&lv_dropdown_class) && lv_dropdown_is_open(f)) {
			if(!repeat)kq_push(LV_KEY_ESC);
			return;
		}
		if (!repeat && (!p->on_key || !p->on_key(p, code)) && !page_search_key(p, code)) page_pop();
		return;
	}
	/* Right softkey on an empty field is Back, as its label says: immediate, like Back on any page. */
	bool erases = is_ta && (prediction.length || lv_textarea_get_text(f)[0]);
	bool edits = is_ta && (code == K_OK || code == K_LEFT || code == K_RIGHT || code == K_STAR || code == K_POUND ||
		(code == K_MESSAGES && !numeric) || (code >= K_1 && code <= K_0) || (code == K_SOFT_RIGHT && erases));
	/* With nothing queued ahead, a key that needs none of the loading data acts at once: typing and moving between
	 * fields on a page that takes typing while it loads (never OK: that submits), its data-free left softkey, and
	 * digits that filter a searchable list. Anything else waits behind the queue, in the order pressed. */
	bool early = p->input_pending && !deferred_count && !delivering_deferred &&
		((p->type_ready && is_ta && ((edits && code != K_OK) || code == K_UP || code == K_DOWN)) ||
		 (p->left_ready && code == K_SOFT_LEFT && p->sk_left && p->sk_left[0]) ||
		 (p->searchable && !is_ta && code >= K_1 && code <= K_0));
	if (edits && !early && (delivering_deferred ? replaying_loading_key : p->input_pending && !deferred_count)) {
		shell_clear_pending_keys(); shell_toast("Loading"); return;
	}
	if (code == K_CALL || code == K_CONTACTS || code == K_BROWSER || code == K_MAIL || (code == K_MESSAGES && !is_ta)) shell_clear_pending_keys();
	else if (code == K_SOFT_RIGHT && !erases && !repeat) shell_clear_pending_keys();
	else if (!early && !delivering_deferred && (p->input_pending || deferred_count)) { defer_key(p, code); return; }
	if (code == K_SOFT_LEFT || code == K_CALL || code == K_CONTACTS || code == K_BROWSER || code == K_MAIL) input_finish();

	if (!is_ta && (!repeat || code==K_SOFT_RIGHT) && page_search_key(p, code)) return;
	if (p->on_key && p->on_key(p, code)) return;

	/* text entry */
	if (is_ta) {
		int d = -1;
		if (code >= K_1 && code <= K_1 + 8) d = code - K_1 + 1;
		if (code == K_0) d = 0;
		if (d >= 0) {
			if (numeric || tmode == M_123) {
				bool hold_prefix = d==0 && !delivering_deferred && lv_obj_get_user_data(f)==TA_PHONE &&
				                   lv_textarea_get_cursor_pos(f)==0 && lv_textarea_get_text(f)[0]!='+';
				input_finish(); lv_textarea_add_char(f, '0' + d);
				if (hold_prefix && lv_textarea_get_cursor_pos(f)==1) {
					arm_key_hold(p,K_0,PHONE_ZERO_HOLD_MS);
					if (held_page==p) { held_phone_field=f; phone_zero_pressed_at=plat_now_ms(); }
				}
			}
			else if (tmode == M_T9 && d >= 2) pred_digit(f, d);
			else if (d == 0) { input_finish(); lv_textarea_add_char(f, ' '); }
			else { if (tmode == M_T9) { t9_reset(&prediction); pred_ta = NULL; pred_rendered = 0; } tap(f, d); }
			return;
		}
		if (code == K_STAR) {
			if (numeric) { input_finish(); lv_textarea_add_char(f, '*'); }
			else if (tmode == M_T9 && prediction.length) { pred_remove(); t9_next(&prediction); pred_render(); }
			else { input_finish(); page_symbols(!lv_textarea_get_one_line(f), field_symbol, f); }   /* stock: * opens the symbols */
			return;
		}
		if (code == K_POUND) {
			input_finish();
			if (numeric) lv_textarea_add_char(f, '#');
			else { tmode = (tmode + 1) % M_COUNT; if (lv_textarea_get_password_mode(f) && tmode == M_T9) tmode = M_abc; shell_tick(); }
			return;
		}
		if (code == K_MESSAGES && !numeric) { if (tap_key != 10) input_finish(); tap(f, 10); return; }
		if (code == K_SOFT_RIGHT) {
			if (!prediction.length && !lv_textarea_get_text(f)[0]) {   /* nothing to erase: act as Back */
				tap_end(); if (p->on_right) p->on_right(p); else page_pop(); return;
			}
			if (prediction.length) {
				pred_remove(); t9_backspace(&prediction); pred_render();
				if (!prediction.length) input_finish();
			} else { tap_end(); lv_textarea_delete_char(f); }
			return;
		}
		if (code == K_LEFT) { input_finish(); lv_group_send_data(p->group, LV_KEY_LEFT); return; }
		if (code == K_RIGHT) { input_finish(); lv_group_send_data(p->group, LV_KEY_RIGHT); return; }
		if (code == K_UP) { input_finish(); direction_step(p,-1,repeat); page_refresh_softkeys(); return; }
		if (code == K_DOWN) { input_finish(); direction_step(p,1,repeat); page_refresh_softkeys(); return; }
		if (code == K_OK) { input_finish(); kq_push(LV_KEY_ENTER); return; }
	}

	/* open dropdowns / sliders take the d-pad */
	if (f && lv_obj_check_type(f, &lv_dropdown_class) && lv_dropdown_is_open(f)) {
		if (code == K_UP) { kq_push(LV_KEY_UP); return; }
		if (code == K_DOWN) { kq_push(LV_KEY_DOWN); return; }
		if (code == K_OK) { kq_push(LV_KEY_ENTER); return; }
		if (code == K_BACK || code == K_SOFT_RIGHT) { kq_push(LV_KEY_ESC); return; }
	}
	if (f && (lv_obj_check_type(f, &lv_slider_class) || lv_obj_check_type(f, &lv_switch_class))) {
		if (code == K_LEFT) { kq_push(LV_KEY_LEFT); return; }
		if (code == K_RIGHT) { kq_push(LV_KEY_RIGHT); return; }
	}

	switch (code) {
	case K_SOFT_LEFT: {
		void *user=NULL;const struct page_row_keys *row=row_keys(p,&user);
		if (row_options(p,row)) row->options(user); else if (field_menu(p)) field_menu_open(); else if (p->on_left) p->on_left(p);
		return;
	}
	case K_SOFT_RIGHT: if (p->on_right) p->on_right(p); else page_pop(); return;
	case K_BACK:       page_pop(); return;
	case K_OK:         if (!focus_out_of_view(p)) kq_push(LV_KEY_ENTER); return;
	case K_UP:    direction_step(p,p->grid_cols?-p->grid_cols:-1,repeat); return;
	case K_DOWN:  direction_step(p,p->grid_cols?p->grid_cols:1,repeat); return;
	case K_LEFT:  if(p->grid_cols)direction_step(p,-1,repeat);else kq_push(LV_KEY_LEFT); return;
	case K_RIGHT: if(p->grid_cols)direction_step(p,1,repeat);else kq_push(LV_KEY_RIGHT); return;
	case K_CALL:     apps_open_dialer(-1); return;     /* emergency calls only while the SIM is locked */
	}
	/* While the SIM asks for its PIN or PUK no other app opens (stock keyguard). */
	if (sim_lock_restricted()) return;
	switch (code) {
	case K_MESSAGES: apps_open_messages(); return;
	case K_MAIL: apps_open_inbox(); return;
	case K_CONTACTS: contacts_open(); return;
	case K_CAMERA: camera_open(); return;
	case K_BROWSER: apps_open_browser(); return;
	}
}

static void held_step(lv_timer_t *timer)
{
 if(held_phone_field){finish_phone_zero();return;}
 page_t *p=page_top();
 if(p!=held_page || !may_hold(p,held_code)){stop_key_hold();return;}
 /* LVGL runs this once per handler call. A late frame skips the elapsed
  * intervals, rather than applying a burst of focus moves. */
 lv_timer_set_period(timer,HOLD_STEP_MS);
 dispatch_key(held_code,2);
}

/* The headset button (MT6357 MD_KEY = KEY_PLAYPAUSE). Stock HeadsetMediaButton: held for the long-press timeout
 * (ViewConfiguration.DEFAULT_LONG_PRESS_TIMEOUT, 400 ms) it is a long press, acted on while still held; shorter, it
 * acts on release. It works with the screen off or the lid closed and wakes nothing; unplugging cancels it. */
#define HOOK_LONG_MS 400
static void hold_cancel(struct hold_key *k)
{
	timer_once(&k->timer, 0, NULL, NULL);
	k->code = 0; k->acted = false;
}
static void hold_due(lv_timer_t *timer)
{
	struct hold_key *k = lv_timer_get_user_data(timer);
	k->timer = NULL;
	if (k->code && !k->acted) { k->acted = true; k->act(k->code, true); }
}
static void hold_press(struct hold_key *k, int code)
{
	if (k->code) return;
	k->code = code; k->acted = false; k->pressed_at = plat_now_ms();
	timer_once(&k->timer, HOOK_LONG_MS, hold_due, k);
}
static void hold_release(struct hold_key *k, int code)
{
	if (!k->code || k->code != code) return;
	/* A release queued after the deadline still counts as held if the timer has not run yet. */
	bool held = plat_now_ms() - k->pressed_at >= HOOK_LONG_MS, acted = k->acted;
	hold_cancel(k);
	if (!acted) k->act(code, held);
}
static void hook_key(int value)
{
	if (value == 1 && jack) hold_press(&hook, K_HEADSET_HOOK);
	else if (value == 0) hold_release(&hook, K_HEADSET_HOOK);
}
/* The side keys while the lid is closed (End is not one: dispatch_key has it). They light the outer display. */
static void closed_key(int code, int value)
{
	if (value == 0) { hold_release(&side, code); return; }
	if (value != 1) return;
	bool waking = plat_outer_display() && !plat_outer_on();
	outer_wake(false);
	if (!apps_closed_press(code, waking)) hold_press(&side, code);
}

void shell_key(int code,int value)
{
 if(code==K_LID){stop_key_hold();dispatch_key(code,value);return;}
 if(code==K_HEADSET_HOOK){hook_key(value);return;}
 if(value==2) {
  if(code==K_VOLUP || code==K_VOLDOWN)dispatch_key(code,value);
  return;
 }
 if(!value) {
  if(held_page && held_code==code) {
   if(held_phone_field && plat_now_ms()-phone_zero_pressed_at>=PHONE_ZERO_HOLD_MS)finish_phone_zero();
   else stop_key_hold();
  }
  page_t *p=page_top();
  if(p && p->on_key_release)p->on_key_release(p,code);
  dispatch_key(code,value);return;
 }
 if(value!=1)return;
 key_sound(code,false);
 stop_key_hold();
 page_t *p=page_top();
 bool arm=!delivering_deferred && may_hold(p,code);
 dispatch_key(code,value);
 key_sound(code,true);
 if(!arm || p!=page_top() || !may_hold(p,code))return;
 arm_key_hold(p,code,HOLD_DELAY_MS);
}

/* What stands left of the battery, from the right; the clock is never touched: the network's name (or the words for no
 * service) goes first when there is no room, then R, then the note of playing media. */
int shell_signal_bars(const struct plat_modem *m, bool *connected)
{
	*connected = m->sim != 0 && m->sim != 2 && (m->registration == 1 || m->registration == 5);
	return !*connected ? 0 : m->level >= 0 && m->level <= 4 ? m->level : !m->legacy || m->rssi == 99 ? 0 :
		m->rssi < 3 ? 0 : m->rssi < 8 ? 1 : m->rssi < 15 ? 2 : m->rssi < 22 ? 3 : 4;
}
static void status_pictures(void)
{
	struct plat_modem modem;
	plat_modem_status(&modem);
	int sim = modem.sim, registration = modem.registration, rat = modem.rat;
	bool connected; int bars = shell_signal_bars(&modem, &connected);
	/* Calls and signal are two pictures (owner's design, 2026-12-24). Calls: IMS over Wi-Fi (/run/flip-device/vowifi, the
	 * modem's handover report; airplane mode too), the Wi-Fi link's quality in its waves, or IMS on LTE
	 * (/run/flip-device/volte). The signal's bars are always the cellular ones; the network's name beside them is that of
	 * mobile data, so it goes while Mobile data is off (owner, 2026-12-25). R: roaming, with mobile data off too. */
	bool vowifi = plat_device_flag("vowifi"), lte = rat == 7 || rat == 9, volte = !vowifi && connected && lte && plat_device_flag("volte");
	static int quality = -1;
	quality = wifi_up || vowifi ? wifi_quality(plat_wifi_rssi(), quality) : -1;
	/* Airplane mode (stock stat_sys_airplane_mode): the plane, and no cellular state beside it. If the radio is
	 * still registered (it could not be switched off), its bars stay: the bar never hides what is true. */
	bool airplane = settings_read_int("flight_mode", 0) == 1, cellular = !airplane || connected;
	bool data = connected && settings_read_int("mobile_data", 1), roaming = connected && registration == 5;
	const char *network = data ? lte ? "LTE" : rat >= 2 ? "3G" : "2G" : "";
	int ringer = apps_ringer_mode();
	if (jack) lv_image_set_src(headset_icon, jack == FLIP_JACK_HEADSET ? &stock_headset_mic_icon : &stock_headset_icon);
	if (ringer != RINGER_NORMAL) lv_image_set_src(ringer_icon, ringer == RINGER_VIBRATE ? &stock_ringer_vibrate_icon : &stock_ringer_silent_icon);
	if (wifi_up) status_icon_wifi(wifi_icon, quality);
	status_icon_signal(cell_signal, bars, connected, data && settings_mobile_data_problem()[0]);
	lv_obj_update_flag(cell_cross, LV_OBJ_FLAG_HIDDEN, connected);
	if (vowifi || volte) status_icon_voice(cell_voice, vowifi, quality < 0 ? 0 : quality);
	char text[24];
	snprintf(text, sizeof text, "%s%s%s", network, network[0] && roaming ? " " : "", roaming ? "R" : "");
	if (!connected) snprintf(text, sizeof text, "%s", sim == 0 ? "No SIM" : sim == 2 ? (sim_lock_unusable() ? "Unusable SIM" : "SIM locked") :
		registration == 2 ? "Searching" : "No service");
	const char *const texts[] = {text, roaming ? "R" : "", "", ""};
	for (unsigned i = 0; i < sizeof texts / sizeof *texts; i++) {
		lv_obj_t *right = st_right;
		status_icon(wifi_icon, wifi_up, &right);
		bluetooth_status(&right);
		status_icon(media_icon, media_mark && i < 3, &right);            /* the last to go: Music says it too */
		status_icon(headset_icon, jack != 0, &right);
		/* Wi-Fi hotspot on (stock StatusBarSignalPolicy: the hotspot icon while tethering). flip-hotspot publishes
		 * /run/flip-device/tether while the access point is up. */
		status_icon(hotspot_icon, plat_device_flag("tether"), &right);
		status_icon(ringer_icon, ringer != RINGER_NORMAL, &right);       /* stock: the mark while not Normal */
		status_icon(voicemail_icon, voicemail_waiting() != 0, &right);   /* the radio's count (voicemail_notice.c) */
		status_icon(airplane_icon, airplane, &right);
		status_icon(cell_signal, cellular, &right);
		lv_label_set_text(cell_text, cellular ? texts[i] : "");
		status_icon(cell_text, lv_label_get_text(cell_text)[0] != 0, &right);
		status_icon(cell_voice, vowifi || volte, &right);
		lv_obj_update_layout(status_bar);
		if (right == st_right || lv_obj_get_x(right) > lv_obj_get_x2(st_time) + 2) break;
	}
}

/* -------------------------------------------------------- once a second */
void shell_tick(void)
{
	time_t t = time(NULL);
	struct tm tm;
	localtime_r(&t, &tm);
	char clock[16]; shell_format_time(clock, sizeof clock, &tm, false);
	lv_label_set_text(st_time, clock);
	int capacity=plat_battery();
	const char *battery_status=plat_battery_status();
	char battery[32];shell_battery_text(battery,sizeof battery,capacity,battery_status);
	page_t *p = page_top();
	lv_obj_t *f = p ? lv_group_get_focused(p->group) : NULL;
	input_focus(f && lv_obj_check_type(f, &lv_textarea_class) ? f : NULL);
	page_refresh_softkeys();
	lv_label_set_text(st_right,battery);
	bt_status_tick();
	status_pictures();

	long long now = plat_now_ms();
	notice_tick(now);
	if (toast_until && now > toast_until) toast_hide();
	if (!last_input) last_input = now;
	int to = settings_read_int("screen_timeout", 60);
	if (to > 0 && plat_screen_on() && !lid_closed && !camera_foreground() && !screen_kept && now - last_input > to * 1000LL) plat_backlight(false);
	if (tap_key >= 0 && now > tap_deadline) tap_end();
	low_battery_tick(capacity,battery_status);
	hotspot_tick();
	bt_receive_tick();
	web_notice_tick();
	visual_voicemail_tick();
	if (lid_closed && (apps_call_in_progress() || screen_kept)) last_input = now;   /* the 10 s count from the call's or alarm's end */
	long long outer_off = shell_outer_deadline();
	if (outer_off >= 0 && now >= outer_off) plat_outer(false);
	if (lid_closed && plat_outer_on()) outer_draw();
}

/* Fixed shell objects used by the dormant diagnostics. */
int shell_state_roles(const lv_obj_t *objects[7])
{
 objects[0]=title_lbl;
 objects[1]=sk_l;
 objects[2]=sk_m;
 objects[3]=sk_r;
 objects[4]=toast_lbl;
 objects[5]=busy_box;
 objects[6]=notice_front();
 return depth;
}

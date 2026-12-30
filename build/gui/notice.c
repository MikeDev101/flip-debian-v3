/* The notices: cards that come in from the top edge over whatever page is open, the newest in front. The ones before
 * it stay behind it, their lower edges showing, and each comes forward when the one in front goes. A card that goes
 * fades. Open and Dismiss act on the front one; any other key puts them all away; each goes by itself after SHOWN_MS.
 * What a card stands for stays in Notifications. */
#include "flipui.h"
#include <string.h>

enum { NOTICES = 4, SHOWN_MS = 8000, FORWARD_MS = 4000, IN_MS = 240, OUT_MS = 180, TOP = 24, EDGE = 7, INSET = 8 };
static struct notice {
	lv_obj_t *card;
	long long until;
	void (*action)(bool open, unsigned tag);
	unsigned tag;
} notices[NOTICES];                     /* [0] is the front one */
static unsigned count;

bool shell_notice_visible(void) { return count != 0; }
const lv_obj_t *notice_front(void) { return count ? notices[0].card : NULL; }

static void set_y(void *card, int32_t y) { lv_obj_set_y(card, y); }
static void animate(lv_obj_t *card, lv_anim_exec_xcb_t set, int from, int to, int ms, lv_anim_completed_cb_t done)
{
	lv_anim_t a;
	lv_anim_init(&a);
	lv_anim_set_var(&a, card); lv_anim_set_exec_cb(&a, set); lv_anim_set_values(&a, from, to);
	lv_anim_set_duration(&a, (uint32_t)ms); lv_anim_set_path_cb(&a, lv_anim_path_ease_out);
	if (done) lv_anim_set_completed_cb(&a, done);
	lv_anim_start(&a);
}
static void faded(lv_anim_t *a) { lv_obj_delete(a->var); }

/* Every card to its place: the front one whole, the others narrower and as high as it, an edge lower each. */
static void arrange(void)
{
	if (!count) return;
	lv_obj_t *front = notices[0].card;
	lv_obj_set_size(front, SCR_W - 2 * INSET, LV_SIZE_CONTENT); lv_obj_set_x(front, INSET);
	for (unsigned c = 0; c < lv_obj_get_child_count(front); c++) lv_obj_remove_flag(lv_obj_get_child(front, (int)c), LV_OBJ_FLAG_HIDDEN);
	lv_obj_update_layout(front);
	int height = lv_obj_get_height(front);
	for (unsigned i = 0; i < count; i++) {
		lv_obj_t *card = notices[i].card;
		int y = TOP + EDGE * (int)i;
		if (i) {
			for (unsigned c = 0; c < lv_obj_get_child_count(card); c++) lv_obj_add_flag(lv_obj_get_child(card, (int)c), LV_OBJ_FLAG_HIDDEN);
			lv_obj_set_size(card, SCR_W - 2 * (INSET + EDGE * (int)i), height); lv_obj_set_x(card, INSET + EDGE * (int)i);
		}
		if (lv_obj_get_style_y(card, 0) != y) animate(card, set_y, lv_obj_get_style_y(card, 0), y, IN_MS, NULL);
	}
}
static void drop(unsigned at, bool fade)
{
	lv_obj_t *card = notices[at].card;
	memmove(notices + at, notices + at + 1, (--count - at) * sizeof *notices);
	if (fade) animate(card, page_set_opacity, LV_OPA_COVER, LV_OPA_TRANSP, OUT_MS, faded);
	else lv_obj_delete(card);
	if (!at && count) notices[0].until = LV_MAX(notices[0].until, plat_now_ms() + FORWARD_MS);
}
static void changed(void)
{
	arrange();
	if (page_top()) page_refresh_softkeys();
}
/* All of them at once, also the ones still fading: what comes next (the lock, the lid, a call) must not have them. */
void shell_notice_hide(void)
{
	while (count) drop(count - 1, false);
	for (int i = (int)lv_obj_get_child_count(lv_layer_top()) - 1; i >= 0; i--) {
		lv_obj_t *card = lv_obj_get_child(lv_layer_top(), i);
		if (lv_anim_get(card, page_set_opacity)) lv_obj_delete(card);
	}
	changed();
}
bool shell_notice_show(const char *sender, const char *preview, void (*action)(bool open, unsigned tag), unsigned tag)
{
	if (!shell_notice_ready()) return false;
	for (unsigned i = 0; i < count; i++) if (notices[i].action == action && notices[i].tag == tag) { drop(i, false); break; }
	if (count == NOTICES) drop(count - 1, true);
	memmove(notices + 1, notices, count++ * sizeof *notices);
	lv_obj_t *card = page_notice_card(lv_layer_top(), sender, preview);
	notices[0] = (struct notice){card, plat_now_ms() + SHOWN_MS, action, tag};
	lv_obj_update_layout(card);
	lv_obj_set_y(card, -lv_obj_get_height(card));
	changed();
	return true;
}
void shell_notice_dismiss(void (*action)(bool open, unsigned tag), unsigned tag)
{
	for (unsigned i = 0; i < count; i++) if (notices[i].action == action && notices[i].tag == tag) { drop(i, true); changed(); return; }
}
void notice_tick(long long now)
{
	unsigned before = count;
	for (unsigned i = count; i-- > 0;) if (now >= notices[i].until) drop(i, true);
	if (count != before) changed();
}
/* A key while a card is up: true when it was the front card's. */
bool notice_key(int code, bool repeat)
{
	if (!count) return false;
	struct notice front = notices[0];
	bool own = code == K_OK || code == K_SOFT_RIGHT || code == K_BACK || code == K_SOFT_LEFT;
	if (own && repeat) return true;
	if (own) drop(0, true); else while (count) drop(count - 1, true);
	changed();
	if (!own) return false;
	/* Opening one while the keyguard is up asks for the unlock first, then opens it (stock); dismissing does not */
	if (code == K_OK && sim_lock_restricted()) sim_lock_after_unlock(front.action, front.tag);
	else if (code != K_SOFT_LEFT) front.action(code == K_OK, front.tag);
	return true;
}

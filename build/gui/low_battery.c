/* Low-battery warning: the stock rule (low_battery.h) shown with the shared notice card on the main display,
 * and on the outer display while the lid is closed. Called from shell_tick, which already reads the battery
 * once a second: no timer and no wakeup of its own. The battery guard's shutdown is not touched. */
#include "flipui.h"
#include "low_battery.h"
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

static struct low_battery state;
static bool unseen;                     /* warned, not yet shown on the main display */
static bool warned, cleared;            /* a warning stands (until charging or a level back above it); Clear all hid it */
static int level;                       /* last readable level, for the text */

static void opened(bool open, unsigned tag) { if (open) settings_open_battery(); }

/* Stock (SystemUI channel "BAT"): the low-battery tone with the ring setting on and no vibration of its own;
 * vibration only when the tone is off (stock's vibrate-mode fallback); nothing in quiet mode. The audio service
 * skips the tone during a call, at volume 0 or while anything else plays or records (`notify`). Without the
 * extracted stock tone, this system's own. */
static void signal_warning(void)
{
	if (!access("/run/flip-quiet-test", F_OK)) return;
	char tone[512]; const char *directory = getenv("FLIP_UI_TONES");
	snprintf(tone, sizeof tone, "%s/low_battery.wav", directory ? directory : "/opt/android/media/ui");
	if (!(apps_ringer_sounds() && settings_read_int("call_sound", 1) && (sound_notify(tone) || system_sound(NULL, "low_battery"))) &&
	    apps_ringer_vibrates("message_vibration"))
		plat_vibrate(400);
}
bool low_battery_unseen(void) { return unseen; }
/* Notifications: the warning as a row while it stands (stock's low-battery notification lasts until charging);
 * Open goes to Battery; Clear all hides it until the next warning. */
static void row_opened(lv_event_t *e) { (void)e; settings_open_battery(); }
void low_battery_row(page_t *p, lv_obj_t *list)
{
	if (!warned || cleared) return;
	char text[24]; low_battery_text(text, sizeof text);
	lv_obj_t *item = page_notice_row(p, list, LV_SYMBOL_BATTERY_EMPTY, "Battery is low", text, "", false, NULL, row_opened, NULL);
	page_text_role(lv_obj_get_child(item, 0), PAGE_TEXT_ALERT);
}
bool low_battery_row_shown(void) { return warned && !cleared; }
void low_battery_row_clear(void) { cleared = true; }
void low_battery_text(char *out, size_t size) { snprintf(out, size, "%d%% remaining", level); }

void low_battery_tick(int capacity, const char *status)
{
	if (!page_top()) return;
	if (!strcmp(status, "Not charging")) {
		int connected = plat_charger_online();
		status = connected < 0 ? "" : connected ? "Not charging" : "Discharging";
	}
	enum low_battery_action action = low_battery_step(&state, capacity, status);
	if (capacity >= 0 && capacity <= 100) level = capacity;
	if (action == LOW_BATTERY_CLEAR) {
		unseen = false; warned = cleared = false;
		shell_notice_dismiss(opened, 0);
	}
	if (action == LOW_BATTERY_WARN) {
		unseen = true; warned = true; cleared = false;
		shell_notice_dismiss(opened, 0);
		if (!apps_call_in_progress() && !alerts_foreground()) {
			signal_warning();
			shell_wake_for_notice();
		}
	}
	if (unseen && !plat_lid_closed() && plat_screen_on()
	    && !apps_call_in_progress() && !alerts_foreground()) {
		char text[24]; low_battery_text(text, sizeof text);
		unseen = !shell_notice_show("Battery is low", text, opened, 0);
	}
}

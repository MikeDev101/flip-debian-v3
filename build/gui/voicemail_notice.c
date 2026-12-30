/* Voicemail waiting (stock TeleService NotificationMgr.updateMwi): the count the radio adapter keeps
 * (/var/lib/flip/radio/voicemail: n messages, -1 waiting with no count, 0 none; "+FLIPVOICEMAIL: n" in its journal)
 * shows as stock's status-bar icon (framework stat_notify_voicemail) and a Notifications row: "New voicemail", or
 * "New voicemail (n)" when the count is above one; under it "Dial <the voicemail number>", or "Voicemail number
 * unknown"; Open calls voicemail. With visual voicemail on (visual_voicemail.c) the count is that of the voicemails not
 * heard, the row says who left the newest, and Open shows them. Clear all dismisses it until the count changes (stock's notification is not
 * ongoing). */
#include "flipui.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int voicemail_dismissed = 0x7fffffff;     /* the count Clear all dismissed (no count dismissed yet) */

int voicemail_waiting(void)                      /* n, -1 (waiting, no count) or 0 */
{
	if (visual_voicemail_current() || visual_voicemail_waiting()) return visual_voicemail_waiting();
	const char *fixture = getenv("FLIPUI_MOCK") ? getenv("FLIP_VOICEMAIL_STATE") : NULL;
	if (getenv("FLIPUI_MOCK") && !fixture) return 0;            /* host runs: never the build machine's file */
	FILE *f = fopen(fixture ? fixture : "/var/lib/flip/radio/voicemail", "re");
	int count = 0;
	if (f) { if (fscanf(f, "%d", &count) != 1) count = 0; fclose(f); }
	return count < -1 ? 0 : count;
}
bool voicemail_notice_shown(void)
{
	int count = voicemail_waiting();
	return count != 0 && count != voicemail_dismissed;
}
void voicemail_notice_clear(void) { voicemail_dismissed = voicemail_waiting(); visual_voicemail_seen(); }
void voicemail_notice_new(void) { voicemail_dismissed = 0x7fffffff; }
static void voicemail_open(lv_event_t *e) { (void)e; if (visual_voicemail_on()) visual_voicemail_open(); else apps_dial_voicemail(); }
void voicemail_notice_row(page_t *p, lv_obj_t *list)
{
	if (!voicemail_notice_shown()) return;
	int count = voicemail_waiting();
	char title[32], text[64];
	if (count > 1) snprintf(title, sizeof title, "New voicemail (%d)", count);
	else snprintf(title, sizeof title, "New voicemail");
	const char *number = apps_voicemail_number();
	if (visual_voicemail_on()) snprintf(text, sizeof text, "%s", visual_voicemail_newest());
	else if (number && number[0]) snprintf(text, sizeof text, "Dial %s", number);
	else snprintf(text, sizeof text, "Voicemail number unknown");
	page_notice_row(p, list, FLIP_SYMBOL_VOICEMAIL, title, text, "", true, NULL, voicemail_open, NULL);
}

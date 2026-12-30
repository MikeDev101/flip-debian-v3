/* Notifications of web pages, and of the browser itself (a page sent from another device): the notice, a row in
 * Notifications, the outer display while the lid is closed. Opening one goes to its page. docs/ui/browser.md */
#include "web.h"
#include <stdio.h>
#include <string.h>

#define NOTICES 16
static struct notice { int number; unsigned order; char title[120], text[300], site[120]; time_t when; } notices[NOTICES];      /* the newest first; number 0: its browser has ended */
static unsigned count, last;            /* a card's tag is its order */
static bool unseen;                     /* the newest has not been on the main display */

static void opened(bool open, unsigned order);
static const char *title(const struct notice *n) { return lock_hides_content() ? "Browser" : n->title; }
static const char *text(const struct notice *n) { return lock_hides_content() ? "New notification" : n->text[0] ? n->text : n->site; }
static void drop(unsigned at)
{
	shell_notice_dismiss(opened, notices[at].order);
	if (!at) unseen = false;
	memmove(notices + at, notices + at + 1, (--count - at) * sizeof *notices);
}
static void changed(void) { apps_notifications_changed(); if (plat_lid_closed()) outer_draw(); }

void web_notice_told(int number, bool shown, char *line)
{
	unsigned at = 0;
	while (at < count && notices[at].number != number) at++;
	if (at < count) drop(at);
	if (shown) {
		if (count == NOTICES) count--;
		memmove(notices + 1, notices, count++ * sizeof *notices);
		char *rest = line; struct notice *n = &notices[0];
		*n = (struct notice){.number = number, .order = ++last, .when = time(NULL)};
		snprintf(n->title, sizeof n->title, "%s", strsep(&rest, "\t"));
		snprintf(n->text, sizeof n->text, "%s", rest ? strsep(&rest, "\t") : "");
		snprintf(n->site, sizeof n->site, "%s", rest ? rest : "");
		if (!n->title[0]) snprintf(n->title, sizeof n->title, "%s", n->site[0] ? n->site : "Browser");
		unseen = true;
		if (!apps_call_in_progress() && !alerts_foreground()) { apps_message_alert(); shell_wake_for_notice(); }
		web_notice_tick();
	}
	changed();
}
void web_notice_ended(void) { for (unsigned i = 0; i < count; i++) notices[i].number = 0; }

static void open_at(unsigned at)
{
	if (at >= count) return;
	struct notice n = notices[at];
	drop(at); changed();
	if (n.number) { web_view(NULL); web_say(FWEB_NOTIFIED, n.number, 1, 0, NULL); }
	else if (n.site[0]) web_view(n.site);
	else web_open();
}
static void opened(bool open, unsigned order)
{
	unsigned at = 0;
	while (at < count && notices[at].order != order) at++;
	if (at == count) return;
	if (open) { open_at(at); return; }
	web_say(FWEB_NOTIFIED, notices[at].number, 0, 0, NULL); drop(at); changed();
}
static void row_opened(lv_event_t *e) { open_at((unsigned)(uintptr_t)lv_event_get_user_data(e)); }
void web_notice_rows(page_t *p, lv_obj_t *list)
{
	for (unsigned i = 0; i < count; i++) {
		char when[16]; struct tm tm; localtime_r(&notices[i].when, &tm); shell_format_time(when, sizeof when, &tm, true);
		page_notice_row(p, list, LV_SYMBOL_BELL, title(&notices[i]), text(&notices[i]), when, true, NULL, row_opened, (void *)(uintptr_t)i);
	}
}
unsigned web_notice_count(void) { return count; }
void web_notice_clear(void)
{
	for (unsigned i = 0; i < count; i++) if (notices[i].number) web_say(FWEB_NOTIFIED, notices[i].number, 0, 0, NULL);
	while (count) drop(count - 1);
}
bool web_notice_unseen(const char **heading, const char **detail)
{
	if (!unseen || !count) return false;
	*heading = title(&notices[0]); *detail = text(&notices[0]);
	return true;
}
void web_notice_tick(void)
{
	if (!unseen || !count || !page_top() || plat_lid_closed() || !plat_screen_on() || apps_call_in_progress() || alerts_foreground()) return;
	unseen = !shell_notice_show(title(&notices[0]), text(&notices[0]), opened, notices[0].order);
}

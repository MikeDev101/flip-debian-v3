/* Toasts around urgent pages, with nothing drawn between the events.
 * The real shell, pages, apps, contacts and alerts on ARM; commands are the preview fixture's mocks (FLIPUI_MOCK).
 * Proves: a toast said in the same handler that pushes the call page or the emergency alert never stays over it,
 * whether the next draw comes before or after the urgent page opens. A page's toast is then gone for good. An
 * outcome (a save, a send result) said just before, or arriving while the call or alert is in front, is said again
 * on the next ordinary page, once, the newest one, and not after TOAST_KEEP_MS.
 *   tools/ui-toast-scope-test.sh        FLIP_GUI_DIR=<private copy of build/gui> to build elsewhere */
#define _GNU_SOURCE
#define TOAST_KEEP_MS 6000      /* the bound itself (30 s in the product) is shortened so expiry is tested in seconds */
#include "../build/gui/flipui.h"
#include "../build/gui/shell.c"
#include "../build/gui/apps.c"
#include <assert.h>
void contacts_exported(int status, const char *out, void *user);   /* contacts_app.c, the export job's completion */

static unsigned failures;
#define CHECK(what, condition) do { if (!(condition)) { failures++; fprintf(stderr, "FAIL %s: %s (top %s, toast \"%s\")\n", \
    what, #condition, page_top() ? page_top()->title : "-", toast()); } } while (0)

static bool shown(lv_obj_t *object) { return !lv_obj_has_flag(object, LV_OBJ_FLAG_HIDDEN); }
static const char *toast(void) { return toast_until && shown(toast_lbl) ? lv_label_get_text(toast_lbl) : ""; }
static void draw(void) { lv_timer_handler(); }
static void pump(unsigned ms)
{
	static long long last;
	long long end = plat_now_ms() + ms;
	while (plat_now_ms() < end) {
		lv_timer_handler(); plat_poll(10);
		long long now = plat_now_ms();
		if (now - last >= 1000) { last = now; shell_tick(); apps_tick(); }
	}
}
static void key(int code) { shell_key(code, 1); shell_key(code, 0); }
static void fresh(void)
{
	key(K_POWER); pump(300);
	lv_obj_add_flag(toast_lbl, LV_OBJ_FLAG_HIDDEN); toast_until = 0;   /* End shows Home, which already said anything kept */
	assert(!page_top()->title[0] && !call_active);
}
static void ring(void) { update_call(4, "+15550100101", NULL); }
static void hang_up(void)
{
	update_call(-1, NULL, NULL);
	for (int i = 0; i < 600 && call_page; i++) pump(10);
	assert(!call_page);
}
static void mock(const char *name, const char *text)
{
	char path[512]; snprintf(path, sizeof path, "%s/%s", getenv("FLIPUI_MOCK"), name);
	FILE *file = fopen(path, "w"); assert(file); fputs(text, file); fclose(file);
}
#include "ui_fixture_rows.h"
static void row_down(void) { key(K_DOWN); pump(60); }
static void editor(void)               /* Contacts, first contact, Options, the row that says Edit: OK is Save */
{
	contacts_open(); pump(300); key(K_OK); pump(300); key(K_SOFT_LEFT); pump(300);
	assert(fixture_focus_row("Edit", row_down));
	key(K_OK); pump(300);
	assert(!strcmp(page_top()->title, "Edit contact"));
}
static void dialer_no_number(void)     /* the dialer, Call with nothing typed: "No number", a page's toast */
{
	apps_open_dialer(-1); pump(300); key(K_CALL);
	assert(!strcmp(toast(), "No number"));
}
static void alert_ready(char id)       /* a new unread warning loaded, popup not yet shown (no tick, no draw) */
{
	char row[400], snapshot[420]; char warning[65]; memset(warning, id, 64); warning[64] = 0;
	snprintf(row, sizeof row, "%s\tcmas_alert_extreme\tExtreme alert\tNov 16, 10:24 AM\t1\tTest warning.\n", warning);
	snprintf(snapshot, sizeof snapshot, "1\n%s", row);
	mock("flip-alert.snapshot-ui", snapshot); mock("flip-alert.show-ui", row);
	alerts_refresh();
	for (int i = 0; i < 30; i++) plat_poll(10);
}
static void alert_gone(void) { mock("flip-alert.snapshot-ui", "0\n"); key(K_OK); pump(300); }
static void own_export_result(void)
{
	const char *const args[] = {"flip-toast-fixture", NULL};
	job_run_argv(args, contacts_exported, NULL, true);
	pump(150);
}
static void result_as_call_opens(int status, const char *output, void *user)
{
	(void)status; (void)output; (void)user;
	ring();
	sms_sent(0, "SENT", (void *)0);
}
/* Judged by what is on the screen, so the same fixture also runs on builds without the rule (must-fail). */
static bool urgent_in_front(const char *title) { return !strcmp(page_top()->title, title); }
static bool ordinary_in_front(void) { return strcmp(page_top()->title, "Incoming call") && strcmp(page_top()->title, "Call") && strcmp(page_top()->title, "Extreme alert"); }

static void preview(const char *state)
{
	bool alert = !strcmp(state, "alert") || !strcmp(state, "after-alert");
	bool after = !strncmp(state, "after-", 6);
	editor();
	if (alert) alert_ready('4');
	key(K_OK);
	if (alert) alerts_tick(); else ring();
	if (after) {
		if (alert) alert_gone(); else hang_up();
		assert(!strcmp(page_top()->title, "Contact") && !strcmp(toast(), "Contact saved"));
	} else {
		assert(urgent_in_front(alert ? "Extreme alert" : "Incoming call") && !toast()[0]);
	}
	pump(60);
	shell_shutdown(); plat_shutdown();
}

int main(void)
{
	const char *capture = getenv("FLIP_TOAST_PREVIEW");
	if (capture) mock("flip-alert.snapshot-ui", "0\n");
	plat_init(); shell_init(); apps_start(); shell_key(K_LID, 0); pump(500);
	if (capture) { preview(capture); return 0; }
	mock("flip-message.send", "SENT\n");

	/* 1. A page's toast and the call page pushed in the same handler (the D11 case without a gap). */
	fresh(); dialer_no_number(); ring(); draw();
	CHECK("page toast, call pushed in the same handler", urgent_in_front("Incoming call") && !toast()[0]);
	pump(500); hang_up();
	CHECK("page toast is not said again after the call", !toast()[0]);

	/* 2. Save (Contact saved, an outcome) and the call in the same handler. */
	fresh(); editor(); key(K_OK); ring(); draw();
	CHECK("save, call pushed in the same handler", urgent_in_front("Incoming call") && !toast()[0]);
	pump(1000);
	CHECK("save result stays off the ringing call", !toast()[0]);
	hang_up();
	CHECK("save result said on the next ordinary page", !strcmp(page_top()->title, "Contact") && !strcmp(toast(), "Contact saved"));

	/* 3. A send whose result arrives while the call rings (the real send job, mock answers 400 ms later). */
	fresh(); sms_compose(NULL); pump(400); page_t *composer = page_top(); assert(!strcmp(composer->title, "New message"));
	setenv("FLIPUI_MOCK_DELAY_MS", "400", 1); sms_send(composer); ring(); unsetenv("FLIPUI_MOCK_DELAY_MS");
	draw(); pump(1200);
	CHECK("send result arrived during the ring and is not shown", urgent_in_front("Incoming call") && !toast()[0]);
	hang_up();
	CHECK("send result said after the call (the sent composer closes itself)", ordinary_in_front() && !strcmp(toast(), "Message sent"));

	/* 4. Two results during one ring: the newest is said. */
	fresh(); ring(); draw(); contacts_exported(0, "", NULL); sms_sent(1, "", (void *)0); draw();
	CHECK("two results during a ring", !toast()[0]);
	hang_up();
	CHECK("the newest result is said, once", !strcmp(toast(), "Not sent"));
	pump(3600);
	CHECK("and not again", !toast()[0]);

	/* 5. A result older than the bound is not said. */
	fresh(); ring(); draw(); contacts_exported(1, "", NULL); pump(TOAST_KEEP_MS + 600); hang_up();
	CHECK("a result older than TOAST_KEEP_MS is dropped", !toast()[0]);

	/* 6. The call page revealed (Call key during a call) over a page showing a result. */
	fresh(); ring(); draw(); key(K_MESSAGES); pump(300); contacts_exported(0, "", NULL);
	CHECK("a result on a page above the ringing call is shown", ordinary_in_front() && !strcmp(toast(), "Contacts exported"));
	key(K_CALL); draw();
	CHECK("call page revealed: result hidden and kept", urgent_in_front("Incoming call") && !toast()[0]);
	hang_up();
	CHECK("result said after the call", !strcmp(toast(), "Contacts exported"));

	/* 7. A page's toast and the emergency alert pushed in the same handler. */
	fresh(); dialer_no_number(); alert_ready('4'); CHECK("alert not yet shown", ordinary_in_front());
	alerts_tick(); draw();
	CHECK("page toast, alert pushed in the same handler", urgent_in_front("Extreme alert") && !toast()[0]);
	alert_gone();
	CHECK("page toast is not said again after the alert", !strcmp(page_top()->title, "Phone") && !toast()[0]);

	/* 8. Save and the alert in the same handler. */
	fresh(); editor(); alert_ready('5'); key(K_OK); alerts_tick(); draw();
	CHECK("save, alert pushed in the same handler", urgent_in_front("Extreme alert") && !toast()[0]);
	alert_gone();
	CHECK("save result said after the alert", !strcmp(page_top()->title, "Contact") && !strcmp(toast(), "Contact saved"));

	/* 9. A send result said just before the alert, same handler. */
	fresh(); alert_ready('6'); sms_sent(0, "SENT", (void *)0); alerts_tick(); draw();
	CHECK("send result, alert pushed in the same handler", urgent_in_front("Extreme alert") && !toast()[0]);
	alert_gone();
	CHECK("send result said after the alert", !page_top()->title[0] && !strcmp(toast(), "Message sent"));

	/* 9b. A save result arriving while the alert is in front (the export job's completion, as the media and wallpaper
	 * saves complete). */
	fresh(); alert_ready('7'); alerts_tick(); draw(); contacts_exported(0, "", NULL); draw();
	CHECK("save result during the alert is not shown", urgent_in_front("Extreme alert") && !toast()[0]);
	alert_gone();
	CHECK("save result said after the alert", ordinary_in_front() && !strcmp(toast(), "Contacts exported"));

	/* 10. The volume key while connected is answered on the call screen: its panel (over every page), or "Could not
	 * save" where the fixture cannot write the setting (the writer's toast, the call page's own). */
	fresh(); ring(); update_call(0, "+15550100101", NULL); pump(300); apps_volume_key(K_VOLUP); draw();
	CHECK("the call page's own answer", urgent_in_front("Call") && (toast()[0] || page_volume_panel_shown()));
	hang_up();

	/* A newer deferred result survives a second urgent page covering an older visible result. */
	fresh(); alert_ready('8'); alerts_tick(); own_export_result();
	CHECK("result from alert's own job is visible", !strcmp(toast(), "Contacts exported"));
	sms_sent(1, "", (void *)0); ring(); draw();
	CHECK("incoming call covers the alert's visible result", urgent_in_front("Incoming call") && !toast()[0]);
	hang_up(); alert_gone();
	CHECK("covered old result cannot replace the newer deferred one", !strcmp(toast(), "Not sent"));

	/* The reverse order must keep the newer visible result when it becomes covered. */
	fresh(); alert_ready('9'); alerts_tick(); sms_sent(1, "", (void *)0); own_export_result();
	ring(); hang_up(); alert_gone();
	CHECK("newer visible result supersedes the earlier deferred one", !strcmp(toast(), "Contacts exported"));

	fresh();
	const char *const args[] = {"flip-toast-fixture", NULL};
	job_run_argv(args, result_as_call_opens, NULL, true); pump(150);
	CHECK("job checks its origin again after switching pages", urgent_in_front("Incoming call") && !toast()[0]);
	hang_up();
	CHECK("result from a job that switched pages is kept", !strcmp(toast(), "Message sent"));

	fprintf(stderr, "%s: %u failure(s)\n", failures ? "FAIL" : "PASS", failures);
	return failures ? 1 : 0;
}

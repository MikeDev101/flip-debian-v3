/* First boot (docs/ui/first-boot.md): stock's HopeRun SetupWizard, kept to what applies here, built
 * from the shared components. It runs only while /etc/flip/setup_pending says 1 (flip-firstboot writes it on the
 * phone's first boot; a phone already in use never has it) and writes 0 at its end. The pages, in stock's order:
 *   SIM card    only without one (stock UiccActivity): "No SIM card"; a locked SIM gets the SIM lock page by itself
 *   Minimal mode (ours, docs/ui/minimal-mode.md): what it does; Turn on asks, then takes it; Next goes on without
 *   Wi-Fi       (stock WifiTipsActivity): whether it is connected; Set up opens the Wi-Fi networks page, Next goes on
 *   Date & time only when the network has not set the clock (no NITZ yet): the clock now; Set opens Date & time
 *   Done        (stock SummaryActivity "Ready to go!", "Setup complete", Got it!)
 * Not carried over (docs/ui/first-boot.md): language (one today), terms, the carrier's activation and cloud, the
 * residence and age pages. At most five pages; Back goes to the page before. */
#include "flipui.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

enum { SETUP_SIM, SETUP_MINIMAL, SETUP_WIFI, SETUP_TIME, SETUP_DONE, SETUP_PAGES };
static int setup_step;
static page_t *setup_page;
static lv_obj_t *setup_state;                 /* the page's one line: what it is about, as it is now */

static bool setup_wanted(int step)
{
	struct plat_modem modem;
	switch (step) {
	case SETUP_SIM: return plat_modem_status(&modem) && modem.sim == 0;
	case SETUP_TIME: {
		const char *fixture = getenv("FLIPUI_MOCK") ? getenv("FLIP_SETUP_NITZ") : NULL;
		return access(fixture ? fixture : "/run/flip/nitz-last", F_OK) != 0;     /* the network gave no time */
	}
	default: return true;
	}
}
static void setup_show(int step);
static void setup_forward(page_t *p)
{
	(void)p;
	int next = setup_step + 1;
	while (next < SETUP_DONE && !setup_wanted(next)) next++;
	setup_show(next);
}
static void setup_back(page_t *p)
{
	(void)p;
	int previous = setup_step - 1;
	while (previous >= 0 && !setup_wanted(previous)) previous--;
	if (previous >= 0) setup_show(previous);
}
static void setup_finish(page_t *p)
{
	(void)p;
	settings_write_int("setup_pending", 0);
	if (setup_page && page_top() == setup_page) page_pop();
	setup_page = NULL;
}
static void setup_destroyed(page_t *p) { if (setup_page == p) { setup_page = NULL; setup_state = NULL; } }
bool first_boot_on_top(void) { return setup_page && setup_page == page_top(); }
/* Back from the Wi-Fi or Date & time page: what was set there shows. */
static void setup_state_refresh(void)
{
	static const char *const texts[SETUP_PAGES] = {"No SIM card", "", "", "", "Setup complete"};
	char now[192] = "", address[64];
	if (setup_step == SETUP_MINIMAL) snprintf(now, sizeof now, "%s", minimal_mode() ? "On" : MINIMAL_ABOUT);
	else if (setup_step == SETUP_WIFI)
		snprintf(now, sizeof now, "%s", plat_wifi_address(address, sizeof address) ? "Connected" : "Not connected");
	else if (setup_step == SETUP_TIME) {
		time_t t = time(NULL); struct tm tm; localtime_r(&t, &tm);
		size_t used = strftime(now, sizeof now, "%d %B %Y  ", &tm);
		shell_format_time(now + used, (unsigned)(sizeof now - used), &tm, true);
	} else snprintf(now, sizeof now, "%s", texts[setup_step]);
	if (setup_state) lv_label_set_text(setup_state, now);
}
static void setup_shown(page_t *p) { (void)p; setup_state_refresh(); }
static void setup_minimal_on(void *user) { (void)user; if (minimal_set(true)) setup_forward(NULL); }      /* not saved: it stays */
/* The centre key, each page's main action: Next on the SIM page, the Wi-Fi or Date & time page, Got it! at the end. */
static bool setup_key(page_t *p, int code)
{
	if (code == K_BACK) { setup_back(p); return true; }      /* the page before; on the first, nothing: never dropped */
	if (code != K_OK) return false;
	switch (setup_step) {
	case SETUP_SIM: setup_forward(p); break;
	case SETUP_MINIMAL:
		if (!minimal_mode()) minimal_ask(setup_minimal_on);
		else if (minimal_set(false)) setup_forward(p);
		break;
	case SETUP_WIFI: apps_open_wifi(); break;
	case SETUP_TIME: settings_open_time(); break;
	default: setup_finish(p); break;
	}
	return true;
}
static void setup_show(int step)
{
	static const char *const titles[SETUP_PAGES] = {"SIM card", "Minimal mode", "Wi-Fi", "Date & time", "Ready to go!"};
	static const char *const centre[SETUP_PAGES] = {"Next", "Turn on", "Set up", "Set", "Got it!"};
	if (setup_page && page_top() == setup_page) page_pop();
	setup_step = step;
	page_t *p = page_push(titles[step]); if (!p) return;
	setup_page = p; p->on_destroy = setup_destroyed; p->on_key = setup_key; p->on_show = setup_shown;
	setup_state = step == SETUP_MINIMAL ? page_dialog_text(p, MINIMAL_ABOUT) : page_empty(p->root, "");    /* a sentence, or a word */
	setup_state_refresh();
	bool first = true;
	for (int s = step - 1; s >= 0; s--) if (setup_wanted(s)) first = false;
	bool optional = step == SETUP_MINIMAL || step == SETUP_WIFI || step == SETUP_TIME;
	page_set_softkeys(p, optional ? "Next" : "", step == SETUP_MINIMAL && minimal_mode() ? "Turn off" : centre[step], first ? "" : "Back");
	p->on_left = optional ? setup_forward : NULL;
	p->on_right = first ? NULL : setup_back;
	page_refresh_softkeys();
}
void first_boot_start(void)
{
	if (settings_read_int("setup_pending", 0) != 1) return;
	int step = 0;
	while (step < SETUP_DONE && !setup_wanted(step)) step++;
	setup_show(step);
}

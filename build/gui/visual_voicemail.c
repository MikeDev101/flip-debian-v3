/* Voicemail: the voicemails themselves, with who left them, to play, call back and delete (visual voicemail; vvmd and
 * flip-vvm behind it: docs/telephony/visual-voicemail.md). What is shown is two files the voicemail service keeps
 * (FOLDER): "state" (a word, then " new", " busy"; none: off) and "list". A SIM without it still has "Call voicemail". */
#include "flipui.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/inotify.h>
#include <sys/stat.h>
#include <unistd.h>

#define MOST 100
struct voicemail { char id[41], caller[64], sound[256]; time_t when; bool heard; unsigned seconds; lv_obj_t *row, *line; };
static struct voicemail voicemails[MOST];
static unsigned count, unheard;
static char state[16];                  /* "": off, or not known yet */
static bool announced, busy, known;     /* known: the files were read once; what comes after is news */
static const char *cannot;              /* why this SIM has none; NULL: it can, or not known yet */
static bool asked;                      /* flip-vvm open has answered */
static page_t *page;
static bool unseen;                     /* the newest has not been on the main display */
static lv_timer_t *settle;
static struct { int now; unsigned elapsed, duration; } clip;     /* what plays (media_inline_path) */
static void render(void);
static void opened(bool open, unsigned tag);

static const char *folder(void) { return getenv("FLIPUI_MOCK") ? getenv("FLIP_VVM_DIR") : "/var/lib/flip/vvm"; }
static FILE *file(const char *name)
{
	char path[512];
	return folder() && snprintf(path, sizeof path, "%s/%s", folder(), name) < (int)sizeof path ? fopen(path, "re") : NULL;
}
static const char *who(const struct voicemail *v)
{
	const char *name = v->caller[0] ? contacts_name(v->caller) : NULL;
	return name && name[0] ? name : v->caller[0] ? v->caller : "Unknown number";
}
static bool dialable(const struct voicemail *v) { return v->caller[0] && strspn(v->caller, "+0123456789") == strlen(v->caller); }
static const struct voicemail *newest(void) { for (unsigned i = 0; i < count; i++) if (!voicemails[i].heard) return &voicemails[i]; return NULL; }

static void read_state(void)
{
	FILE *f = file("state"); char line[64] = "", *rest = line;
	if (f) { if (!fgets(line, sizeof line, f)) line[0] = 0; fclose(f); }
	line[strcspn(line, "\n")] = 0;
	announced = strstr(line, " new"); busy = strstr(line, " busy");
	snprintf(state, sizeof state, "%s", strsep(&rest, " "));
}
static void read_list(void)
{
	FILE *f = file("list"); char *line = NULL; size_t room = 0;
	count = unheard = 0;
	while (f && count < MOST && getline(&line, &room, f) > 0) {
		char *field[6]; struct voicemail *v = &voicemails[count];
		line[strcspn(line, "\n")] = 0;
		if (!page_fields_n(line, field, 6, false) || strlen(field[0]) >= sizeof v->id || strlen(field[5]) >= sizeof v->sound) continue;
		*v = (struct voicemail){.when = strtoll(field[1], NULL, 10), .heard = field[2][0] == '1', .seconds = (unsigned)strtoul(field[3], NULL, 10)};
		snprintf(v->id, sizeof v->id, "%s", field[0]); snprintf(v->caller, sizeof v->caller, "%s", field[4]); snprintf(v->sound, sizeof v->sound, "%s", field[5]);
		if (!v->heard) unheard++;
		count++;
	}
	free(line); if (f) fclose(f);
}
/* The files changed. New: a voicemail not heard yet that is newer than any seen, or one told of that cannot be fetched
 * now; looked at once an exchange with the mailbox is over, so that several are one alert. */
static void changed(void)
{
	static time_t last; static bool told;
	read_state(); read_list();
	if (!busy) {
		time_t latest = last; bool came = false;
		for (unsigned i = 0; i < count; i++) {
			if (voicemails[i].when > last && !voicemails[i].heard) came = true;
			if (voicemails[i].when > latest) latest = voicemails[i].when;
		}
		if (known && (came || (announced && !told))) {
			unseen = true; voicemail_notice_new();
			if (!apps_call_in_progress() && !alerts_foreground()) { apps_message_alert(); shell_wake_for_notice(); }
		}
		if (!announced && !unheard) { unseen = false; shell_notice_dismiss(opened, 0); }
		last = latest; told = announced; known = true;
	}
	render(); visual_voicemail_tick();
	apps_notifications_changed(); if (plat_lid_closed()) outer_draw();
}
static void settled(lv_timer_t *timer) { (void)timer; settle = NULL; changed(); }
static void files_changed(int fd, short events, void *unused)
{
	(void)events; (void)unused; char bytes[4096];
	while (read(fd, bytes, sizeof bytes) > 0) {}
	if (!settle) timer_once(&settle, 100, settled, NULL);
}
void visual_voicemail_start(void)
{
	int fd = folder() ? inotify_init1(IN_NONBLOCK | IN_CLOEXEC) : -1;
	if (fd >= 0 && (inotify_add_watch(fd, folder(), IN_MOVED_TO | IN_DELETE) < 0 || !plat_watch_fd(fd, files_changed, NULL))) close(fd);
	if (folder()) changed();
}

/* ---- the notice, the row in Notifications (voicemail_notice.c), the outer display */
bool visual_voicemail_on(void) { return state[0]; }
bool visual_voicemail_current(void) { return !strcmp(state, "ready"); }
int visual_voicemail_waiting(void) { return unheard ? (int)unheard : announced ? -1 : 0; }
const char *visual_voicemail_newest(void) { const struct voicemail *v = newest(); return v ? who(v) : ""; }
bool visual_voicemail_unseen(void) { return unseen; }
void visual_voicemail_seen(void) { unseen = false; shell_notice_dismiss(opened, 0); }
static void opened(bool open, unsigned tag) { (void)tag; if (open) visual_voicemail_open(); else { voicemail_notice_clear(); apps_notifications_changed(); } }
void visual_voicemail_tick(void)
{
	if (unseen && page && page == page_top() && !plat_lid_closed() && plat_screen_on()) unseen = false;      /* in the list in front */
	if (!unseen || !page_top() || plat_lid_closed() || !plat_screen_on() || apps_call_in_progress() || alerts_foreground()) return;
	if (shell_notice_show("New voicemail", lock_hides_content() ? "" : visual_voicemail_newest(), opened, 0)) unseen = false;
}

/* ---- what the person asks for */
static void opened_sim(int status, const char *output, void *unused)
{
	(void)unused; asked = true;
	cannot = !status && job_output_line(output, "unsupported") ? "Visual voicemail not offered" : !status && job_output_line(output, "nosim") ? "No SIM" : NULL;
	if (status && !state[0]) cannot = "Visual voicemail unavailable";
	changed();
}
static void ask(void) { static const char *const argv[] = {"flip-vvm", "open", NULL}; job_run_argv(argv, opened_sim, &asked, false); }
static void done(int status, const char *output, void *quiet)
{
	if (status && status != 130 && !quiet) {          /* flip-vvm's own sentence; anything else is not for the screen */
		char text[64]; size_t length = strcspn(output, "\n");
		snprintf(text, sizeof text, "%.*s", (int)length, output);
		shell_toast_outcome(length && length < sizeof text && !strchr(text, ':') ? text : "Visual voicemail not available");
	}
	if (page) page_busy(page, NULL, NULL);
	changed();
}
static void tell(const char *verb, const char *id, const char *progress)
{
	const char *argv[] = {"flip-vvm", verb, id, NULL};
	if (page && progress) page_busy(page, progress, NULL);
	job_run_argv(argv, done, !strcmp(verb, "heard") ? &page : NULL, true);     /* told again by itself later */
}
static void turn_on(void *unused) { (void)unused; tell("on", NULL, "Asking carrier..."); }
static void ask_on(lv_event_t *e) { (void)e; page_confirm_choice("Turn on visual voicemail?", "Asks your carrier. Voicemails use data.", "Turn on", turn_on, NULL, NULL, false); }
static void turn_off(void *unused) { (void)unused; media_inline_stop(); tell("off", NULL, "Turning off..."); }
static void ask_off(void *unused) { (void)unused; page_confirm_choice("Turn off visual voicemail?", "Voicemails stay with your carrier.", "Turn off", turn_off, NULL, NULL, true); }
static void again(lv_event_t *e) { (void)e; tell("again", NULL, "Asking carrier..."); }
static void refresh(void *unused) { (void)unused; ask(); }
static void call_voicemail(void *unused) { (void)unused; apps_dial_voicemail(); }
static void call_voicemail_row(lv_event_t *e) { (void)e; apps_dial_voicemail(); }

/* ---- playing, in the row itself */
static bool is_playing(const struct voicemail *v) { return clip.now && v->sound[0] && !strcmp(v->sound, media_inline_path()); }
static void line_text(const struct voicemail *v)
{
	char length[16] = ""; if (v->seconds) snprintf(length, sizeof length, "%u:%02u", v->seconds / 60, v->seconds % 60);
	inline_audio_text(v->line, is_playing(v) ? clip.now : 0, clip.elapsed, clip.duration, length);
}
static void playing(void *unused, int now, unsigned elapsed, unsigned duration)
{
	(void)unused; clip.now = now; clip.elapsed = elapsed; clip.duration = duration;
	for (unsigned i = 0; i < count; i++) {
		struct voicemail *v = &voicemails[i];
		if (!v->line || strcmp(v->sound, media_inline_path())) continue;
		line_text(v);
		if (now == 2 && !v->heard) { v->heard = true; unheard--; tell("heard", v->id, NULL); }
	}
	page_refresh_softkeys();
}
static const char *centre(void *user) { return is_playing(user) ? "Stop" : "Play"; }
static void play(lv_event_t *e)
{
	struct voicemail *v = lv_event_get_user_data(e);
	if (v->sound[0]) media_inline_toggle(v->sound, playing, NULL); else shell_toast("Playback unavailable");
}

/* ---- Options on a voicemail; they own a copy, the list may change under them */
static void option_call(void *user) { apps_dial_number(((struct voicemail *)user)->caller); }
static void option_message(void *user) { apps_message_number(((struct voicemail *)user)->caller); }
static void option_contact(void *user) { contacts_new_number(((struct voicemail *)user)->caller); }
static void deleted(void *user) { struct voicemail *v = user; if (is_playing(v)) media_inline_stop(); tell("delete", v->id, NULL); }
static void *copy(const struct voicemail *v) { struct voicemail *made = malloc(sizeof *made); if (made) *made = *v; return made; }
static void option_delete(void *user)
{
	struct voicemail *v = copy(user);
	if (v) page_confirm_choice("Delete voicemail?", who(v), "Delete", deleted, free, v, true);
}
static void options(struct voicemail *v)
{
	struct page_option items[7]; unsigned n = 0;
	if (v && dialable(v)) {
		items[n++] = (struct page_option){LV_SYMBOL_CALL, "Call", option_call};
		items[n++] = (struct page_option){LV_SYMBOL_ENVELOPE, "Send message", option_message};
		if (!strcmp(who(v), v->caller)) items[n++] = (struct page_option){LV_SYMBOL_PLUS, "Add to contacts", option_contact};
	}
	if (v) items[n++] = (struct page_option){LV_SYMBOL_TRASH, "Delete", option_delete};
	items[n++] = (struct page_option){LV_SYMBOL_CALL, "Call voicemail", call_voicemail};
	items[n++] = (struct page_option){LV_SYMBOL_REFRESH, "Refresh", refresh};
	items[n++] = (struct page_option){LV_SYMBOL_CLOSE, "Turn off", ask_off};
	page_options_owned(items, n, v ? copy(v) : NULL, free);
}
static void row_options(void *user) { options(user); }
static void page_options_key(page_t *p) { (void)p; options(NULL); }
static bool key(page_t *p, int code)
{
	struct voicemail *v = code == K_CALL ? PAGE_FOCUSED(p, voicemails, count, row) : NULL;
	if (code != K_CALL) return false;
	if (v && dialable(v)) apps_dial_number(v->caller);
	return true;
}

/* ---- the page */
static void row(struct voicemail *v)
{
	static const struct page_row_keys keys = {.options = row_options, .centre = centre};
	char when[16]; apps_when_short(when, sizeof when, v->when);
	lv_obj_t *item = page_notice_row(page, page->list, LV_SYMBOL_CALL, who(v), " ", when, !v->heard, NULL, play, v);
	v->row = item; v->line = page_row_summary(item); line_text(v);
	page_row_keys(item, &keys, v);
}
static void note(const char *text) { page_text_role(page_label(page->list, text, NULL), PAGE_TEXT_CENTRED); }
static void render(void)
{
	if (!page) return;
	struct page_place place = page_place_note(page);
	lv_obj_t *list = page->list; bool on = state[0], ready = !strcmp(state, "ready"), offline = !strcmp(state, "offline");
	lv_obj_clean(list); page->search_empty = NULL;
	bool rows = (ready || offline) && count;                  /* each has its own Options */
	page->on_left = on && !rows ? page_options_key : NULL; page->sk_left = on && !rows ? "Options" : ""; page->sk_mid = "";
	if (ready || offline) {
		if (offline) note(announced ? "New voicemail. No connection" : "No connection");
		for (unsigned i = 0; i < count; i++) row(&voicemails[i]);
		if (!count && ready) page_empty(list, busy ? "Loading" : "No voicemails");
		if (offline && !count) { list_item(page, list, LV_SYMBOL_CALL, "Call voicemail", call_voicemail_row, NULL); page->sk_mid = "Call"; }
	} else if (!on && !asked) page_empty(list, "Loading");
	else {
		if (!strcmp(state, "waiting")) note("Waiting for carrier");
		else if (on) note(!strcmp(state, "refused") ? "Carrier refused the login" : "No mailbox from carrier");
		else if (cannot) note(cannot);
		if (on) list_item(page, list, LV_SYMBOL_REFRESH, "Ask carrier again", again, NULL);
		else if (!cannot) list_item(page, list, FLIP_SYMBOL_VOICEMAIL, "Turn on visual voicemail", ask_on, NULL);
		list_item(page, list, LV_SYMBOL_CALL, "Call voicemail", call_voicemail_row, NULL);
		page->sk_mid = "Select";
	}
	page_place_restore(page, place, NULL);
	page_refresh_softkeys();
}
static void hidden(page_t *p) { (void)p; media_inline_stop(); }
static void shown(page_t *p) { (void)p; visual_voicemail_seen(); render(); }
static void closed(page_t *p) { (void)p; media_inline_stop(); page = NULL; for (unsigned i = 0; i < count; i++) voicemails[i].row = voicemails[i].line = NULL; }
void visual_voicemail_open(void)
{
	if (!page_home_open(&page, "Voicemail", closed)) return;
	page->on_show = shown; page->on_hide = hidden; page->on_key = key;
	asked = false; ask(); shown(page);
}

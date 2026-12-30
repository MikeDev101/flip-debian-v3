/* Browser: the start page (an address or a search, the open page, the bookmarks) and the page itself, which Firefox
 * draws and flip-web hands over (flip-web-protocol.h). The arrows move a pointer, and the page once it is at an edge;
 * OK presses. What is typed into the page is typed on the interface's own entry page. docs/ui/browser.md.
 * One browser. Its page can be minimized (End: Home, and Browser brings it back) or closed; left with Back it is kept for
 * a while. It stands still while nobody sees or hears it. */
#define _GNU_SOURCE
#include "flipui.h"
#include "saved_list.h"
#include "web.h"
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <unistd.h>

#define KEEP_MS 600000                /* after its page was left */
#define REST_MS 5000                  /* unseen this long: it is stopped until it is seen again */
#define MOVE_MS 16
#define SHOP "https://addons.mozilla.org/firefox/"
#define EXTENSIONS_MAX 32

static struct {
	page_t *page, *home, *extensions;
	int fd, memory, pid; void *shared; uint8_t *pixels; lv_image_dsc_t image;
	lv_obj_t *picture, *spinner, *line, *error;
	bool ready, drawn, frame_held, field, back, forward, resting, failed;
	bool starting, closing;                 /* the pop-up says so: until its first picture; until it has ended, then Home */
	bool minimized;                         /* its page was left for Home: kept until it is closed, and what Browser opens */
	int loading, tabs, zoom;
	char title[STATION_NAME_MAX + 1], address[FWEB_TEXT], wanted[FWEB_TEXT];
	int wanted_file;                        /* a file to open, WANTED its name; -1: WANTED is an address */
	lv_timer_t *keep, *rest, *move;
	int x, y, held; long long held_since, moved_at;
	bool sounds, speaks;                    /* something plays; it has a stream of flip-audiod for it */
	struct web_media media;
} web = {.fd = -1, .memory = -1, .wanted_file = -1, .zoom = 100, .x = FWEB_WIDTH / 2, .y = FWEB_HEIGHT / 3};
static struct extension { int is; char id[128], name[80]; } extensions[EXTENSIONS_MAX];
static int extension_count = -1;               /* -1: not told yet */
static int asking;                            /* the number of the question that is open */
static struct saved_list bookmarks = {.first = "", .full = "Bookmark list full"};

static const char *bookmarks_path(char *out, size_t size)
{
	const char *own = getenv("FLIP_WEB_BOOKMARKS");              /* a test's */
	if (!own) return music_data_path(out, size, "bookmarks", "FLIP_WEB_BOOKMARKS", "/var/lib/flip/web-bookmarks");
	snprintf(out, size, "%s", own); return out;
}
static bool say(uint32_t type, int a, int b, int c, const char *text)
{
	struct fweb_message m = {.magic = FWEB_MAGIC, .type = type, .a = a, .b = b, .c = c};
	if (text) snprintf(m.text, sizeof m.text, "%s", text);
	return web.fd >= 0 && send(web.fd, &m, sizeof m, MSG_NOSIGNAL | MSG_DONTWAIT) == sizeof m;
}
static bool say_with(uint32_t type, const char *text, int given)       /* with a descriptor; it stays the caller's to close */
{
	char room[CMSG_SPACE(sizeof given)] = "";
	struct fweb_message m = {.magic = FWEB_MAGIC, .type = type, .a = 1};
	struct msghdr h = {.msg_iov = &(struct iovec){&m, sizeof m}, .msg_iovlen = 1, .msg_control = room, .msg_controllen = sizeof room};
	struct cmsghdr *c = CMSG_FIRSTHDR(&h);
	if (text) snprintf(m.text, sizeof m.text, "%s", text);
	c->cmsg_level = SOL_SOCKET; c->cmsg_type = SCM_RIGHTS; c->cmsg_len = CMSG_LEN(sizeof given);
	memcpy(CMSG_DATA(c), &given, sizeof given);
	return web.fd >= 0 && sendmsg(web.fd, &h, MSG_NOSIGNAL | MSG_DONTWAIT) == sizeof m;
}
/* What is wanted next: an address or words, a file (FILE, its descriptor, now the browser's), or nothing (NULL). */
static void want(const char *text, int file)
{
	if (web.wanted_file >= 0) close(web.wanted_file);
	web.wanted_file = file; snprintf(web.wanted, sizeof web.wanted, "%s", text ? text : "");
}
static void open_wanted(void)
{
	if (!web.ready || !web.wanted[0]) return;
	if (web.wanted_file >= 0) say_with(FWEB_OPEN_FILE, web.wanted, web.wanted_file); else say(FWEB_OPEN, 0, 0, 0, web.wanted);
	want(NULL, -1);
}
static bool on_file(void) { return !strncmp(web.address, "file:", 5); }          /* the browser's own copy: nothing to keep or send */
/* The page is what is looked at; its extensions and the account are asked for and changed while it is not, and it may be heard */
static bool lit(void) { return plat_screen_on() && !plat_lid_closed(); }
static bool heard(void) { return web.sounds || web.media.state == FWEB_MEDIA_PLAYS; }
static bool needed(void) { return heard() || (lit() && ((web.extensions && page_top() == web.extensions) || web_account_seen())); }
static bool seen(void) { return web.page && page_top() == web.page && lit(); }
bool web_page_seen(void) { return seen(); }

/* ---- the program's life */
static void web_events(int fd, short events, void *user);
static void home_render(void);
static void extensions_render(void);
static void given_up(page_t *p) { (void)p; page_pop(); }
void web_starting(page_t *page, bool so) { page_busy(page, so ? "Starting browser..." : NULL, given_up); }
static void show(void)
{
	if (web.extensions && web.failed) extensions_render();
	if (!web.page) return;
	if ((web.ready && web.drawn) || web.failed) web.starting = false;          /* its first picture is empty and comes before it can be told what to open */
	if (web.closing) page_busy(web.page, "Closing browser...", NULL); else web_starting(web.page, web.starting);
	page_loading_active(web.spinner, !web.drawn && !web.failed && !web.starting && !web.closing);
	(web.drawn || web.closing ? lv_obj_remove_flag : lv_obj_add_flag)(web.picture, LV_OBJ_FLAG_HIDDEN);
	(web.failed ? lv_obj_remove_flag : lv_obj_add_flag)(web.error, LV_OBJ_FLAG_HIDDEN);
	(web.loading && web.drawn ? lv_obj_remove_flag : lv_obj_add_flag)(web.line, LV_OBJ_FLAG_HIDDEN);
	page_progress_set(web.line, web.loading);
	page_set_softkeys(web.page, web.ready ? "Options" : "", web.failed ? "Retry" : web.drawn ? "Select" : "", "Back");
}
static void let_go(void)                       /* of a program that has ended, or is asked to */
{
	timer_once(&web.keep, 0, NULL, NULL); timer_once(&web.rest, 0, NULL, NULL); timer_once(&web.move, 0, NULL, NULL);
	if (web.fd >= 0) { plat_unwatch_fd(web.fd); close(web.fd); web.fd = -1; }
	if (web.shared && web.shared != MAP_FAILED) munmap(web.shared, FWEB_BYTES);
	web.shared = NULL;
	if (web.memory >= 0) { close(web.memory); web.memory = -1; }
	web.ready = web.drawn = web.frame_held = web.field = web.back = web.forward = web.resting = false;
	web.loading = web.tabs = 0; web.title[0] = web.address[0] = 0; web.zoom = 100;
	asking = 0; extension_count = -1;
	web.sounds = web.speaks = false;
	if (web.media.state) { web.media.state = FWEB_NO_MEDIA; music_web_changed(); }
	web_notice_ended(); web_account_ended();
}
static void end(void) { if (web.resting) say(FWEB_REST, 0, 0, 0, NULL); say(FWEB_CLOSE, 0, 0, 0, NULL); let_go(); }
static void failed(void)
{
	if (web.minimized && !web.page && web.address[0]) want(web.address, -1);     /* loaded again when it is opened */
	let_go(); web.failed = true; show();
}
static void start(void);
/* Home, once the browser has ended; a call or a notice over the page is left alone, and the page goes when it is back. */
static void closed_now(void *user) { (void)user; if (web.closing && !web.pid && web.page && page_top() == web.page) shell_home(); }
static void exited(int status, void *user)
{
	(void)status; (void)user; web.pid = 0;
	if (web.fd >= 0) failed();                                   /* it ended by itself */
	else if (web.closing) closed_now(NULL);
	else if ((web.wanted[0] || web.extensions || web_account_seen()) && !web.failed) start();       /* the one before is gone now */
}
static void start(void)
{
	web.failed = false; web.starting = true;
	if (web.pid) return;                                         /* running, or ending: started again when it has */
	char width[8], height[8];
	snprintf(width, sizeof width, "%d", FWEB_WIDTH); snprintf(height, sizeof height, "%d", FWEB_HEIGHT);
	char *const argv[] = {"flip-browser", "3", "4", width, height, NULL};
	const char *own = getenv("FLIPUI_WEB");                      /* a test's own program */
	web.pid = plat_owner_start(own ? own : "/usr/local/sbin/flip-browser", argv, !own, FWEB_BYTES, &web.fd, &web.memory, &web.shared);
	if (web.pid < 0) { web.pid = 0; failed(); return; }
	if (!plat_watch_child(web.pid, exited, NULL)) { kill(web.pid, SIGKILL); waitpid(web.pid, NULL, 0); web.pid = 0; failed(); return; }
	if (!plat_watch_fd(web.fd, web_events, NULL)) failed();
}
static void keep_over(lv_timer_t *timer) { (void)timer; web.keep = NULL; if (web.page) return; if (heard()) timer_once(&web.keep, KEEP_MS, keep_over, NULL); else end(); }
static void rest_over(lv_timer_t *timer)
{
	(void)timer; web.rest = NULL;
	if (!seen() && !needed() && web.fd >= 0 && web.ready) { web.resting = true; say(FWEB_REST, 1, 0, 0, NULL); }
}
static void take_frame(void)
{
	if (!web.shared || !web.pixels) return;
	web.frame_held = false; memcpy(web.pixels, web.shared, FWEB_BYTES);
	say(FWEB_ACK, 0, 0, 0, NULL);
	bool first = !web.drawn; web.drawn = true;
	if (first) show();
	lv_obj_invalidate(web.picture);
}
/* Seen or not: a picture waits unread while it is not, and soon the browser stands still. */
static void sight(void)
{
	if (web.fd < 0) return;
	if (!seen()) { timer_once(&web.move, 0, NULL, NULL); web.held = 0; }
	if (!seen() && !needed()) { if (!web.resting) timer_once(&web.rest, REST_MS, rest_over, NULL); return; }
	timer_once(&web.rest, 0, NULL, NULL);
	if (web.resting) { web.resting = false; say(FWEB_REST, 0, 0, 0, NULL); }
	if (web.frame_held && seen()) take_frame();
}
void web_display(bool on) { (void)on; sight(); }
void web_sight(void) { sight(); }
void web_call(void) { if (!web.page && !web.minimized && !web.media.state) end(); }                        /* its memory and processor are the call's */
bool web_say(uint32_t type, int a, int b, int c, const char *text)
{
	if (web.resting) { web.resting = false; say(FWEB_REST, 0, 0, 0, NULL); }
	bool said = say(type, a, b, c, text);
	sight();
	return said;
}
bool web_start(void) { if (!web.pid && !web.failed) start(); return !web.failed; }

/* ---- sound: what a page plays, in Now playing (music.c). flip-web mixes it; the stream it goes to is opened here, so that
 * the browser cannot ask anything else of the audio service */
static bool silenced, goes_on;          /* by a call, an alarm or an alert; played then: it goes on after */
const struct web_media *web_media(void) { return web.media.state ? &web.media : NULL; }
void web_media_do(int what) { web_say(FWEB_MEDIA_DO, what, 0, 0, NULL); }
static void speaker(void)
{
	int stream = plat_audio_stream(48000, 2);
	if (stream < 0) return;
	web.speaks = say_with(FWEB_SPEAKER, NULL, stream);
	close(stream);
}
/* It gets the loudspeaker unless something else has it. Music gives way to what a page plays, not to a page's beep. */
static void sound_told(int what)
{
	web.sounds = what; web.speaks = false;
	if (what && !silenced) {
		if (!music_playing_own() && !media_playing()) speaker();
		else if (what == 2 && web.media.state == FWEB_MEDIA_PLAYS) web_media_do(FWEB_MEDIA_PAUSE);     /* another has taken it */
	}
	sight();
}
static void media_told(int state, int can, char *text)
{
	bool plays = state == FWEB_MEDIA_PLAYS, begins = plays && web.media.state != FWEB_MEDIA_PLAYS;
	char *rest = text, *title = strsep(&rest, "\t");
	web.media.state = state; web.media.next = can & FWEB_CAN_NEXT; web.media.previous = can & FWEB_CAN_PREVIOUS;
	snprintf(web.media.title, sizeof web.media.title, "%s", title); snprintf(web.media.by, sizeof web.media.by, "%s", rest ? rest : "");
	if (begins && silenced) { goes_on = true; web_media_do(FWEB_MEDIA_PAUSE); }
	else if (begins) media_interrupt();
	music_web_changed();
	if (begins && !silenced && web.sounds && !web.speaks) speaker();
	sight();
}
void web_media_silence(bool active)
{
	if (silenced == active) return;
	silenced = active;
	if (active && web.media.state == FWEB_MEDIA_PLAYS) { goes_on = true; web_media_do(FWEB_MEDIA_PAUSE); }
	else if (!active && goes_on) { goes_on = false; if (web.media.state == FWEB_MEDIA_PAUSED) web_media_do(FWEB_MEDIA_PLAY); }
}

/* ---- typing into the page */
static void typed(void *user, const char *text) { (void)user; char *copy = strdup(text); page_pop(); if (copy) say(FWEB_FILL, 0, 0, 0, copy); free(copy); }
static void field_open(int kind, const char *text)
{
	static const char *const titles[] = {[FWEB_ANY] = "Text", [FWEB_PASSWORD] = "Password", [FWEB_NUMBER] = "Number", [FWEB_MAIL] = "Email", [FWEB_URL] = "Address"};
	const char *title = kind >= 0 && kind <= FWEB_URL ? titles[kind] : titles[0];
	page_text_entry(&(struct page_entry){.title = title, .placeholder = title, .verb = "Done", .initial = text, .max = 1000,
		.address = kind == FWEB_MAIL || kind == FWEB_URL, .secret = kind == FWEB_PASSWORD, .numeric = kind == FWEB_NUMBER}, typed, NULL, NULL);
}
/* ---- extensions: what Firefox asks and tells */
static void answer(void *number, bool yes) { if (asking == (int)(intptr_t)number) { asking = 0; say(FWEB_ANSWER, yes, (int)(intptr_t)number, 0, NULL); } }
static void allowed(void *number) { answer(number, true); }
static void refused(void *number) { answer(number, false); }
static void ask(int number, int kind, char *text)
{
	if (!seen() || asking) { say(FWEB_ANSWER, 0, number, 0, NULL); return; }       /* nobody would know what it is about */
	char *rest = text, *what = strsep(&rest, "\t"), *verb = strsep(&rest, "\t"), body[FWEB_TEXT + 8];
	static char key[24];                                 /* the page keeps the pointer */
	for (char *c = rest; c && *c; c++) if (*c == '\t') *c = '\n';
	snprintf(body, sizeof body, "%s%s%s", what, rest ? "\n\n" : "", rest ? rest : "");
	snprintf(key, sizeof key, "%s", verb && *verb ? verb : "Allow");
	asking = number;
	page_confirm_choice(kind == FWEB_ASKS_NOTIFICATIONS ? "Allow notifications?" : "Allow extension?", body, key, allowed, refused, (void *)(intptr_t)number, true);
}
static void extension_told(int at, int count, int is, char *text)
{
	if (count > EXTENSIONS_MAX) count = EXTENSIONS_MAX;
	if (at < 0 || at > count || (count && at == count)) return;
	if (count) {
		char *rest = text, *id = strsep(&rest, "\t");
		extensions[at].is = is;
		snprintf(extensions[at].id, sizeof extensions[at].id, "%s", id);
		snprintf(extensions[at].name, sizeof extensions[at].name, "%s", rest ? rest : id);
	}
	if (!count || at == count - 1) { extension_count = count; extensions_render(); }
}
static void web_events(int fd, short events, void *user)
{
	(void)user;
	struct fweb_message m; ssize_t n = 0;
	for (int i = 0; i < 16 && web.fd == fd && (n = recv(fd, &m, sizeof m, MSG_DONTWAIT | MSG_TRUNC)) == sizeof m; i++) {
		if (m.magic != FWEB_MAGIC) continue;
		m.text[sizeof m.text - 1] = 0;
		switch (m.type) {
		case FWEB_READY:
			web.ready = true;
			open_wanted();
			say(FWEB_POINT, web.x, web.y, 1, NULL); show();
			say(FWEB_EXTENSION_DO, FWEB_LIST, 0, 0, NULL);
			if (web_account_seen()) say(FWEB_ACCOUNT_DO, FWEB_ACCOUNT_TELL, 0, 0, NULL);
			sight();
			break;
		case FWEB_FRAME:
			if (seen()) take_frame();
			else if (web.ready) web.frame_held = true;
			else say(FWEB_ACK, 0, 0, 0, NULL);          /* Firefox is not ready before it has drawn its first pictures */
			break;
		case FWEB_TITLE: snprintf(web.title, sizeof web.title, "%.*s", STATION_NAME_MAX, m.text); break;
		case FWEB_ADDRESS: snprintf(web.address, sizeof web.address, "%s", m.text); break;
		case FWEB_LOADING: web.loading = m.a; show(); break;
		case FWEB_STATE: web.back = m.a; web.forward = m.b; web.tabs = m.c; break;
		case FWEB_FIELD: web.field = m.a; if (m.a && m.c && seen()) field_open(m.b, m.text); break;
		case FWEB_EXTENSION: extension_told(m.a, m.b, m.c, m.text); break;
		case FWEB_ASK: ask(m.a, m.b, m.text); break;
		case FWEB_NOTICE: shell_toast(m.text); break;
		case FWEB_SOUND: sound_told(m.a); break;
		case FWEB_MEDIA: media_told(m.a, m.b, m.text); break;
		case FWEB_NOTIFICATION: web_notice_told(m.a, m.b, m.text); break;
		case FWEB_ACCOUNT: case FWEB_DEVICE: case FWEB_THEIRS: web_account_told(&m); break;
		case FWEB_ENDED: failed(); return;
		}
	}
	if (web.fd == fd && (!n || (events & (POLLERR | POLLHUP | POLLNVAL)))) failed();
}

/* ---- the pointer */
static void point(int dx, int dy)
{
	int x = web.x + dx, y = web.y + dy, over_x = x < 0 ? x : x >= FWEB_WIDTH ? x - FWEB_WIDTH + 1 : 0, over_y = y < 0 ? y : y >= FWEB_HEIGHT ? y - FWEB_HEIGHT + 1 : 0;
	web.x = x - over_x; web.y = y - over_y;
	say(FWEB_POINT, web.x, web.y, 1, NULL);
	if (over_x || over_y) say(FWEB_SCROLL, over_x, over_y, 0, NULL);
}
static void move_on(int distance)
{
	point(web.held == K_LEFT ? -distance : web.held == K_RIGHT ? distance : 0, web.held == K_UP ? -distance : web.held == K_DOWN ? distance : 0);
}
static void moving(lv_timer_t *timer)
{
	(void)timer;
	long long now = plat_now_ms(), held = now - web.held_since;
	if (!web.held || !seen()) { timer_once(&web.move, 0, NULL, NULL); return; }
	int speed = held < 250 ? 0 : held > 1450 ? 420 : 90 + (int)(held - 250) * 330 / 1200;     /* pixels a second */
	int distance = (int)(speed * (now - web.moved_at) / 1000);
	if (held < 250) web.moved_at = now;
	else if (distance) { web.moved_at = now; move_on(distance > 40 ? 40 : distance); }
}
static void web_released(page_t *p, int code) { (void)p; if (code == web.held) { web.held = 0; timer_once(&web.move, 0, NULL, NULL); } }

/* ---- the page's keys and Options */
static void address_typed(void *user, const char *text);
static void address_entry(const char *text) { page_address_entry("Address", "Search or address", "Open", text, 1000, address_typed); }
static void go(int where) { if (web.ready) say(FWEB_GO, where, 0, 0, NULL); }
static void zoom(int step)
{
	static const int steps[] = {50, 67, 80, 100, 125, 150, 200, 300}; int count = sizeof steps / sizeof *steps, at = 0;
	while (at < count - 1 && steps[at] < web.zoom) at++;
	at += step; if (at < 0 || at >= count) return;
	web.zoom = steps[at]; say(FWEB_ZOOM, web.zoom, 0, 0, NULL);
	char text[16]; snprintf(text, sizeof text, "%d%%", web.zoom); shell_toast(text);
}
static void option_enter(void *user) { (void)user; say(FWEB_KEY, 28, 0, 0, NULL); }
static void option_address(void *user) { (void)user; address_entry(web.address); }
static void option_load(void *user) { (void)user; go(web.loading ? FWEB_STOP : FWEB_RELOAD); }
static void option_forward(void *user) { (void)user; go(FWEB_FORWARD); }
static bool bookmarked(const char *url) { char path[600]; saved_list_read(&bookmarks, bookmarks_path(path, sizeof path)); return stations_find(&bookmarks.list, url) >= 0; }
static bool bookmark(const char *url, const char *name)
{
	char path[600];
	if (strlen(url) > STATION_ADDRESS_MAX) { shell_toast("Address too long"); return false; }
	return saved_list_change(&bookmarks, bookmarks_path(path, sizeof path), url, name, "");
}
static void option_bookmark(void *user)
{
	(void)user; bool was = bookmarked(web.address);
	if (bookmark(web.address, was ? NULL : web.title[0] ? web.title : station_short(web.address))) shell_toast(was ? "Bookmark removed" : "Bookmark added");
}
static void share(const char *name, const char *url) { char text[FWEB_TEXT + STATION_NAME_MAX + 2]; snprintf(text, sizeof text, "%s\n%s", name, url); apps_share_text(text); }
static void option_share(void *user) { (void)user; share(web.title, web.address); }
static void option_new_tab(void *user) { (void)user; go(FWEB_NEW_TAB); address_entry(""); }
static void option_next_tab(void *user) { (void)user; go(FWEB_NEXT_TAB); }
static void option_close_tab(void *user) { (void)user; go(FWEB_CLOSE_TAB); }
static void option_bookmarks(void *user) { (void)user; if (web.home) page_reveal(web.home); else page_pop(); }
static void option_in(void *user) { (void)user; zoom(1); }
static void option_out(void *user) { (void)user; zoom(-1); }
static void option_minimize(void *user) { (void)user; shell_home(); }
static void option_close(void *user) { (void)user; want(NULL, -1); web.closing = true; end(); show(); closed_now(NULL); }
#define LEAVING {LV_SYMBOL_DOWN, "Minimize", option_minimize}, {LV_SYMBOL_CLOSE, "Close browser", option_close}
/* End asks which; End once more is Home as everywhere, the page minimized. */
static bool web_end(page_t *p)
{
	(void)p; static const struct page_option items[] = {LEAVING};
	if (web.drawn) page_options(items, 2, NULL);
	return web.drawn;
}
static void extensions_open(void *user);
static void web_options(page_t *p)
{
	(void)p; struct page_option items[19]; unsigned n = 0;
	static const struct page_option leaving[] = {LEAVING};
	if (!web.ready) return;
	if (web.field) items[n++] = (struct page_option){LV_SYMBOL_NEW_LINE, "Enter", option_enter};
	items[n++] = (struct page_option){LV_SYMBOL_KEYBOARD, "Address", option_address};
	items[n++] = (struct page_option){web.loading ? LV_SYMBOL_CLOSE : LV_SYMBOL_REFRESH, web.loading ? "Stop" : "Reload", option_load};
	if (web.forward) items[n++] = (struct page_option){LV_SYMBOL_RIGHT, "Forward", option_forward};
	if (web.address[0] && !on_file()) {
		bool has = bookmarked(web.address);
		items[n++] = (struct page_option){has ? LV_SYMBOL_MINUS : LV_SYMBOL_PLUS, has ? "Remove bookmark" : "Add bookmark", option_bookmark};
	}
	items[n++] = (struct page_option){LV_SYMBOL_LIST, "Bookmarks", option_bookmarks};
	items[n++] = (struct page_option){LV_SYMBOL_COPY, "New tab", option_new_tab};
	if (web.tabs > 1) {
		items[n++] = (struct page_option){LV_SYMBOL_NEXT, "Next tab", option_next_tab};
		items[n++] = (struct page_option){LV_SYMBOL_CLOSE, "Close tab", option_close_tab};
	}
	items[n++] = (struct page_option){LV_SYMBOL_SETTINGS, "Extensions", extensions_open};
	items[n++] = (struct page_option){LV_SYMBOL_LOOP, "Mozilla account", web_account_open};
	items[n++] = (struct page_option){LV_SYMBOL_PLUS, "Zoom in", option_in};
	items[n++] = (struct page_option){LV_SYMBOL_MINUS, "Zoom out", option_out};
	if (web.address[0] && !on_file()) items[n++] = (struct page_option){LV_SYMBOL_UPLOAD, "Share", option_share};
	if (web.address[0] && !on_file() && web_account_signed_in()) items[n++] = (struct page_option){LV_SYMBOL_UPLOAD, "Send to device", web_account_send};
	items[n++] = leaving[0]; items[n++] = leaving[1];
	page_options(items, n, NULL);
}
static bool web_key(page_t *p, int code)
{
	(void)p;
	if (web.failed && code == K_OK) { start(); show(); return true; }
	if (code == K_BACK || code == K_SOFT_RIGHT) { if (!web.back) return false; go(FWEB_BACK); return true; }
	if (!web.drawn) return code != K_SOFT_LEFT;
	switch (code) {
	case K_UP: case K_DOWN: case K_LEFT: case K_RIGHT:
		if (web.held == code) return true;                   /* the shell's repeats: the timer moves it */
		web.held = code; web.held_since = web.moved_at = plat_now_ms(); move_on(6);
		if (!web.move) web.move = lv_timer_create(moving, MOVE_MS, NULL);
		return true;
	case K_OK: say(FWEB_CLICK, 0, 0, 0, NULL); return true;
	case K_1: zoom(-1); return true;
	case K_1 + 1: say(FWEB_SCROLL, 0, -FWEB_HEIGHT * 4 / 5, 0, NULL); return true;
	case K_1 + 2: zoom(1); return true;
	case K_1 + 3: go(FWEB_BACK); return true;
	case K_1 + 5: go(FWEB_FORWARD); return true;
	case K_1 + 7: say(FWEB_SCROLL, 0, FWEB_HEIGHT * 4 / 5, 0, NULL); return true;
	case K_0: address_entry(web.address); return true;
	}
	return false;
}
static void web_shown(page_t *p) { (void)p; web.minimized = false; timer_once(&web.keep, 0, NULL, NULL); show(); sight(); if (web.closing && !web.pid) lv_async_call(closed_now, NULL); }
static void web_hidden(page_t *p) { (void)p; sight(); }
static void web_closed(page_t *p)
{
	(void)p; web.page = NULL; web.closing = false; web.picture = web.spinner = web.line = web.error = NULL;
	if (web.failed || (!web.address[0] && !heard())) { want(NULL, -1); end(); }
	else if (shell_returning_home()) { web.minimized = true; sight(); }
	else { sight(); timer_once(&web.keep, KEEP_MS, keep_over, NULL); }
	web.failed = false;
	free(web.pixels); web.pixels = NULL;
	if (web.drawn) { web.drawn = false; say(FWEB_POINT, web.x, web.y, 1, NULL); }     /* a new picture for the next page */
}
/* The page, on what is wanted, or as it was. */
static void view(void)
{
	open_wanted();
	if (web.page) { if (page_top() != web.page) page_reveal(web.page); if (web.failed) start(); show(); return; }
	if (!(web.pixels = malloc(FWEB_BYTES))) { shell_toast("Memory unavailable"); return; }
	page_t *p = page_push("Browser");
	if (!p) { free(web.pixels); web.pixels = NULL; return; }
	web.page = p; page_set_untitled(p);
	p->on_key = web_key; p->on_key_release = web_released; p->on_left = web_options; p->on_end = web_end;
	p->on_show = web_shown; p->on_hide = web_hidden; p->on_destroy = web_closed;
	lv_obj_set_layout(p->root, LV_LAYOUT_NONE); lv_obj_remove_flag(p->root, LV_OBJ_FLAG_SCROLLABLE); page_flush(p);
	web.image = (lv_image_dsc_t){.header = {.magic = LV_IMAGE_HEADER_MAGIC, .cf = LV_COLOR_FORMAT_XRGB8888, .w = FWEB_WIDTH, .h = FWEB_HEIGHT, .stride = FWEB_WIDTH * 4},
		.data = web.pixels, .data_size = FWEB_BYTES};
	web.picture = page_picture(p->root, FWEB_WIDTH, FWEB_HEIGHT, &web.image, false);
	web.line = page_progress(p->root, 100); lv_obj_set_size(web.line, FWEB_WIDTH, 3);
	web.spinner = page_loading(p->root); lv_obj_center(web.spinner);
	web.error = page_text_role(page_label(p->root, "Browser stopped", NULL), PAGE_TEXT_CENTRED); lv_obj_center(web.error);
	web.drawn = false; start(); web_shown(p);
}
void web_view(const char *address) { if (address) want(address, -1); view(); }
bool web_shows(const char *name)
{
	static const char *const kinds[] = {"html", "htm", "xhtml", "xht", "pdf", "svg", "xml", "json", "avif", NULL};
	return files_any_extension(name, kinds) && apps_offers(web_open);
}
void web_file(const char *path, const char *name)
{
	int file = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK); const char *last = strrchr(name, '/');
	if (file < 0) { shell_toast("File unavailable"); return; }
	want(last ? last + 1 : name, file); view();
}
static void address_typed(void *user, const char *text)
{
	(void)user; char *copy = strdup(text);
	page_pop();
	if (copy) web_view(copy);
	free(copy);
}

/* ---- the extensions. Their pop-ups and settings are shown on the browser's page */
static struct extension *extension_at(void *user) { int at = (int)(intptr_t)user; return at < extension_count ? &extensions[at] : NULL; }
static void extension_do(void *user, int what)
{
	const struct extension *e = extension_at(user);
	if (!e) return;
	char id[sizeof e->id]; snprintf(id, sizeof id, "%s", e->id);
	if (what == FWEB_PRESS || what == FWEB_SETTINGS) web_view(NULL);
	say(FWEB_EXTENSION_DO, what, 0, 0, id);
}
static void extension_press(void *user) { extension_do(user, FWEB_PRESS); }
static void extension_settings(void *user) { extension_do(user, FWEB_SETTINGS); }
static void extension_turn(void *user) { const struct extension *e = extension_at(user); if (e) extension_do(user, e->is & FWEB_IS_ON ? FWEB_TURN_OFF : FWEB_TURN_ON); }
static void extension_removed(void *user) { say(FWEB_EXTENSION_DO, FWEB_REMOVE, 0, 0, user); free(user); }
static void extension_remove(void *user)
{
	const struct extension *e = extension_at(user); char *id = e ? strdup(e->id) : NULL;
	if (id) page_confirm_choice("Remove extension?", e->name, "Remove", extension_removed, free, id, true);
}
static void extension_options(void *user)
{
	const struct extension *e = extension_at(user); struct page_option items[4]; unsigned n = 0;
	if (!e) return;
	if (e->is & FWEB_HAS_BUTTON) items[n++] = (struct page_option){LV_SYMBOL_PLAY, "Open", extension_press};
	if (e->is & FWEB_HAS_SETTINGS) items[n++] = (struct page_option){LV_SYMBOL_SETTINGS, "Settings", extension_settings};
	items[n++] = (struct page_option){LV_SYMBOL_POWER, e->is & FWEB_IS_ON ? "Turn off" : "Turn on", extension_turn};
	items[n++] = (struct page_option){LV_SYMBOL_TRASH, "Remove", extension_remove};
	page_options(items, n, user);
}
static void extension_open(lv_event_t *event)
{
	void *user = lv_event_get_user_data(event); const struct extension *e = extension_at(user);
	if (!e) return;
	if (e->is & FWEB_IS_ON) extension_press(user); else extension_options(user);        /* one without a button: its settings */
}
static void extension_shop(lv_event_t *event) { (void)event; web_view(SHOP); }
static const struct page_row_keys extension_keys = {extension_options, NULL};
static void extensions_render(void)
{
	page_t *p = web.extensions; lv_obj_t *text, *summary;
	if (!p) return;
	struct page_place place = page_place_note(p);
	lv_obj_t *list = p->list; lv_obj_clean(list); p->search_empty = NULL;
	list_item(p, list, LV_SYMBOL_PLUS, "Add extensions", extension_shop, NULL);
	for (int i = 0; i < extension_count; i++) {
		void *at = (void *)(intptr_t)i;
		lv_obj_t *row = page_setting_row(p, list, LV_SYMBOL_SETTINGS, extensions[i].name, false, &text, &summary, NULL);
		lv_label_set_text(summary, extensions[i].is & FWEB_IS_ON ? "Active" : "Turned off");
		page_row_keys(row, &extension_keys, at);
		page_add_focusable(p, row); lv_obj_add_event_cb(row, extension_open, LV_EVENT_CLICKED, at);
	}
	web_starting(p, !web.failed && extension_count < 0);
	if (web.failed) page_text_role(page_label(list, "Browser stopped", NULL), PAGE_TEXT_CENTRED);
	page_set_softkeys(p, "", "Open", "Back");
	page_place_restore(p, place, NULL);
}
static void extensions_shown(page_t *p)
{
	(void)p;
	if (!web.pid) start();
	sight(); say(FWEB_EXTENSION_DO, FWEB_LIST, 0, 0, NULL); extensions_render();
}
static void extensions_hidden(page_t *p) { (void)p; sight(); }
static void extensions_closed(page_t *p) { (void)p; web.extensions = NULL; sight(); }
static void extensions_open(void *user)
{
	(void)user;
	if (!page_home_open(&web.extensions, "Extensions", extensions_closed)) return;
	web.extensions->on_show = extensions_shown; web.extensions->on_hide = extensions_hidden;
	extensions_shown(web.extensions);
}

/* ---- the start page */
static void open_extensions(lv_event_t *e) { (void)e; extensions_open(NULL); }
static void open_account(lv_event_t *e) { (void)e; web_account_open(NULL); }
static void open_search(lv_event_t *e) { (void)e; address_entry(""); if (!web.pid) start(); }     /* it starts while the address is typed */
static void open_current(lv_event_t *e) { (void)e; web_view(NULL); }
static const struct station *bookmark_at(void *user) { unsigned at = (unsigned)(uintptr_t)user; return at < bookmarks.list.count ? &bookmarks.list.items[at] : NULL; }
static void open_bookmark(lv_event_t *e) { const struct station *s = bookmark_at(lv_event_get_user_data(e)); if (s) web_view(s->url); }
static void bookmark_share(void *user) { const struct station *s = bookmark_at(user); if (s) share(s->name, s->url); }
static void bookmark_renamed(void *user, const char *name) { if (bookmark(user, name)) page_pop(); }
static void bookmark_rename(void *user) { const struct station *s = bookmark_at(user); if (s) saved_list_rename(s->url, s->name, bookmark_renamed); }
static void bookmark_remove(void *user)
{
	const struct station *s = bookmark_at(user); char *url = s ? strdup(s->url) : NULL;
	if (url && bookmark(url, NULL)) { shell_toast("Bookmark removed"); home_render(); }
	free(url);
}
static void bookmark_options(void *user)
{
	static const struct page_option items[] = {{LV_SYMBOL_UPLOAD, "Share", bookmark_share}, {LV_SYMBOL_EDIT, "Rename", bookmark_rename}, {LV_SYMBOL_MINUS, "Remove", bookmark_remove}};
	page_options(items, 3, user);
}
static const struct page_row_keys bookmark_keys = {bookmark_options, NULL};
static void home_render(void)
{
	page_t *p = web.home; char path[600];
	if (!p) return;
	struct page_place place = page_place_note(p);
	lv_obj_t *list = p->list, *text, *summary; lv_obj_clean(list); p->search_empty = NULL;
	saved_list_read(&bookmarks, bookmarks_path(path, sizeof path));
	list_item(p, list, LV_SYMBOL_KEYBOARD, "Search or address", open_search, NULL);
	if (web.address[0]) list_item(p, list, LV_SYMBOL_PLAY, web.title[0] ? web.title : station_short(web.address), open_current, NULL);
	for (unsigned i = 0; i < bookmarks.list.count; i++) {
		const struct station *s = &bookmarks.list.items[i];
		lv_obj_t *row = page_setting_row(p, list, LV_SYMBOL_FILE, s->name, false, &text, &summary, NULL);
		lv_label_set_text(summary, station_short(s->url));
		page_row_keys(row, &bookmark_keys, (void *)(uintptr_t)i);
		page_add_focusable(p, row); lv_obj_add_event_cb(row, open_bookmark, LV_EVENT_CLICKED, (void *)(uintptr_t)i);
	}
	list_item(p, list, LV_SYMBOL_SETTINGS, "Extensions", open_extensions, NULL);
	list_item(p, list, LV_SYMBOL_LOOP, "Mozilla account", open_account, NULL);
	page_set_softkeys(p, "", "Open", "Back");
	page_place_restore(p, place, NULL);
}
static void home_shown(page_t *p)
{
	(void)p;
	if (web.minimized) { web.minimized = false; timer_once(&web.keep, KEEP_MS, keep_over, NULL); }     /* it was left for this page, not for Home */
	home_render();
}
static void home_closed(page_t *p) { (void)p; web.home = NULL; if (!web.page && !web.address[0]) end(); }
void web_open(void)
{
	bool back = web.minimized;
	if (web.page) { page_reveal(web.page); return; }       /* its key, pressed over an open page */
	if (page_home_open(&web.home, "Browser", home_closed)) { web.home->on_show = home_shown; home_render(); }
	if (back && web.home) web_view(NULL);
}

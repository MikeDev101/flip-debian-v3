/* Files over Bluetooth. One sent to the phone: the question, its progress and its end; files sent from it (Share >
 * Bluetooth): their progress and end. The other side, with the messages: tools/platform/bt-receive/flip_bt_receive.c,
 * which connects here once per file received, once per Share. Shown as every notice is: the card, a row in
 * Notifications, the outer display while the lid is closed. Nothing is written before the person's yes. */
#define _GNU_SOURCE
#include "flipui.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

static enum { NONE, ASKING, MOVING, DONE, FAILED } state;
static int connection = -1;
static bool outgoing;                   /* sent from the phone */
static bool unseen;                     /* not yet shown on the main display */
static char device[100], name[260], path[600];
static long long size, arrived;
static page_t *question;                /* "Receive file?" or "Stop receiving?" (sending), while it is open */

static void opened(bool open, unsigned tag);
static bool ongoing(void) { return state == ASKING || state == MOVING; }

static const char *title(void)
{
	if (outgoing) return state == MOVING ? "Sending file" : state == DONE ? "File sent" : "File not sent";
	return state == ASKING ? "Receive file?" : state == MOVING ? "Receiving file" : state == DONE ? "File received" : "File not received";
}
static void detail(char *out, size_t room)
{
	if (lock_hides_content()) snprintf(out, room, "Bluetooth");
	else if (state == MOVING && size > 0) snprintf(out, room, "%d%%  %s", (int)(arrived * 100 / size), name);
	else snprintf(out, room, "%s", name);
}

bool bt_files_moving(void) { return connection >= 0; }
bool bt_file_moving(void) { return state == MOVING; }
static void hang_up(void)
{
	if (connection < 0) return;
	plat_unwatch_fd(connection); close(connection); connection = -1;
}
static void question_shown(page_t *p) { if (p != question) page_pop(); }     /* over while another page covered it */
static void question_close(void)
{
	page_t *p = question;
	question = NULL;
	if (p && page_top() == p) page_pop();
}
static void enter(int next)
{
	shell_notice_dismiss(opened, 0);
	question_close();
	state = next; unseen = next != NONE && next != MOVING;
	if (!ongoing()) hang_up();
	if (unseen && !apps_call_in_progress() && !alerts_foreground()) {
		if (next == ASKING && access("/run/flip-quiet-test", F_OK) && apps_ringer_vibrates("message_vibration")) plat_vibrate(400);
		shell_wake_for_notice();
	}
	apps_notifications_changed();
	bt_receive_tick();
}

static void question_open(const char *asked, const char *what, const char *verb, void (*yes)(void *), void (*no)(void *), bool destructive)
{
	if (question) return;
	page_t *before = page_top();
	page_confirm_choice(asked, what, verb, yes, no, NULL, destructive);
	if (page_top() == before) return;
	question = page_top(); question->on_show = question_shown;
}
/* the page is gone in both: an answer counts only for the question it was asked (question_close clears it first) */
static void accepted(void *user)
{
	(void)user;
	if (!question || state != ASKING) return;
	question = NULL;
	if (send(connection, "yes", 3, MSG_NOSIGNAL) != 3) { enter(FAILED); return; }
	enter(MOVING);
	shell_toast("Receiving file");
}
static void declined(void *user) { (void)user; if (question && state == ASKING) { question = NULL; enter(NONE); } }
static void stopped(void *user) { (void)user; if (question && state == MOVING) { question = NULL; enter(NONE); shell_toast(outgoing ? "Sending stopped" : "Receiving stopped"); } }
static void kept(void *user) { (void)user; question = NULL; }

static void opened(bool open, unsigned tag)
{
	if (!open) return;
	if (state == ASKING) {
		char what[420], bytes[32] = "";
		if (size > 0) { file_size_text(bytes, sizeof bytes, size); strcat(bytes, "\n"); }
		snprintf(what, sizeof what, "%s\n%s%s", name, bytes, device);
		question_open(title(), what, "Accept", accepted, declined, false);
	} else if (state == MOVING) question_open(outgoing ? "Stop sending?" : "Stop receiving?", name, "Stop", stopped, kept, true);
	else if (state == DONE) { enter(NONE); if (!outgoing) file_open(path); }
	else if (state == FAILED) enter(NONE);
}

/* ------------------------------------------------------------------------------- shown with the other notices */
static void row_opened(lv_event_t *e) { (void)e; opened(true, 0); }
void bt_receive_row(page_t *p, lv_obj_t *list)
{
	if (state == NONE) return;
	char text[300]; detail(text, sizeof text);
	page_notice_row(p, list, LV_SYMBOL_BLUETOOTH, title(), text, "", state != MOVING, NULL, row_opened, NULL);
}
bool bt_receive_row_shown(void) { return state != NONE; }
bool bt_receive_row_clearable(void) { return state == DONE || state == FAILED; }
void bt_receive_row_clear(void) { if (bt_receive_row_clearable()) enter(NONE); }
bool bt_receive_unseen(const char **heading, char *text, size_t room)
{
	if (!unseen) return false;
	*heading = title(); detail(text, room);
	return true;
}
void bt_receive_tick(void)
{
	if (!unseen || !page_top() || plat_lid_closed() || !plat_screen_on() || apps_call_in_progress() ||
	    alerts_foreground()) return;
	char text[300]; detail(text, sizeof text);
	unseen = !shell_notice_show(title(), text, opened, 0);
}

/* ------------------------------------------------------------------------------------------- the connection */
static bool field(char **from, char *out, size_t room)     /* the next tab-separated field; false: none, or too long */
{
	char *value = strsep(from, "\t");
	return value && value[0] && snprintf(out, room, "%s", value) < (int)room;
}
static void said(char *text)
{
	char *rest = text, word[8], number[24];
	if (!field(&rest, word, sizeof word)) return;
	if (state == NONE && !strcmp(word, "ask") && field(&rest, number, sizeof number) && field(&rest, device, sizeof device) &&
	    field(&rest, name, sizeof name)) {
		size = strtoll(number, NULL, 10); arrived = 0; outgoing = false;
		enter(ASKING);
	} else if ((state == NONE || (state == MOVING && outgoing)) && !strcmp(word, "send") && field(&rest, number, sizeof number) &&
		   field(&rest, name, sizeof name)) {
		size = strtoll(number, NULL, 10); arrived = 0; outgoing = true;
		if (state == NONE) { enter(MOVING); shell_toast("Sending file"); }
		else apps_notifications_changed();
	} else if (state == MOVING && outgoing && !strcmp(word, "sent") && field(&rest, number, sizeof number)) {
		if (atoi(number) > 1) snprintf(name, sizeof name, "%d files", atoi(number));
		enter(DONE);
	} else if (state == MOVING && !strcmp(word, "got") && field(&rest, number, sizeof number)) {
		long long was = arrived; arrived = strtoll(number, NULL, 10);
		if (size > 0 && arrived > size) arrived = size;
		if (size > 0 && arrived * 20 / size != was * 20 / size) apps_notifications_changed();      /* the row, every 5 % */
	} else if (state == MOVING && !outgoing && !strcmp(word, "saved") && field(&rest, path, sizeof path)) enter(DONE);
	else if (state == MOVING && !strcmp(word, "failed")) enter(FAILED);
}
static void ready(int fd, short events, void *user)
{
	(void)events; (void)user;
	while (connection == fd) {
		char text[1024]; ssize_t n = recv(fd, text, sizeof text - 1, MSG_DONTWAIT);
		if (n < 0 && errno == EINTR) continue;
		if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) return;
		if (n <= 0) {                              /* the sender left, or nobody answered in time */
			hang_up();
			enter(state == MOVING ? FAILED : NONE);
			return;
		}
		text[n] = 0;
		said(text);
	}
}
static void arriving(int fd, short events, void *user)
{
	(void)events; (void)user;
	int next = accept4(fd, NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
	struct ucred peer; socklen_t length = sizeof peer;
	if (next < 0) return;
	if (ongoing() || connection >= 0 || getsockopt(next, SOL_SOCKET, SO_PEERCRED, &peer, &length) || peer.uid != geteuid() ||
	    !plat_watch_fd(next, ready, NULL)) { close(next); return; }
	connection = next;
	if (state != NONE) enter(NONE);                    /* the last file's end gives way to this one */
}
void bt_receive_start(void)
{
	const char *mock = getenv("FLIPUI_MOCK"), *where = mock ? getenv("FLIPUI_BT_RECEIVE_SOCK") : "/run/flip-ui/bt-receive";
	struct sockaddr_un address = {.sun_family = AF_UNIX};
	if (!where || strlen(where) >= sizeof address.sun_path) return;
	strcpy(address.sun_path, where);
	unlink(where);
	int listener = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
	if (listener < 0 || bind(listener, (struct sockaddr *)&address, sizeof address) || chmod(where, 0600) || listen(listener, 4) ||
	    !plat_watch_fd(listener, arriving, NULL)) {
		perror("flip-ui: Bluetooth files cannot be received");
		if (listener >= 0) close(listener);
	}
}

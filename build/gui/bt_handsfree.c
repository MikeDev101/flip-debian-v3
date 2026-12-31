/* Calls on a Bluetooth headset or in a car. The link and the AT dialogue are tools/platform/bt-audio/flip_hfp.c's, which
 * connects here while a headset is there (the messages: its head comment). Here is what the phone decides: the headset is
 * told of every call, a call's sound goes to it by itself until the person or the headset takes it away for that call, and
 * its buttons do what the call screen's keys do (apps_headset_asks). */
#define _GNU_SOURCE
#include "flipui.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

enum { PHONE_MS = 10000, VOLUME_FIRST = 10 };
static int connection = -1;
static char address[18], name[65];      /* address "": no headset */
static int battery, volume;
static bool volume_said;                /* by this headset: what it has is kept, else it gets ours */
static enum { AUDIO_OFF, AUDIO_ASKED, AUDIO_ON } audio;
static bool ending;                     /* the link was asked down because the calls are over */
static bool talking, taken_away;        /* a call past ringing; its sound was taken off the headset on purpose, or could not go there */
static char calls[1024], phone[96], carrier[33];     /* as last told */
static lv_timer_t *phone_timer;

bool bt_handsfree_connected(void) { return address[0] != 0; }
bool bt_handsfree_audio(void) { return audio == AUDIO_ON; }
bool bt_handsfree_audio_coming(void) { return audio != AUDIO_OFF; }
int bt_handsfree_volume(void) { return volume; }
int bt_handsfree_battery(const char *of) { return address[0] && !strcmp(of, address) ? battery : -1; }

static void tell(const char *text)
{
	if (connection >= 0 && send(connection, text, strlen(text), MSG_NOSIGNAL | MSG_DONTWAIT) < 0)
		shutdown(connection, SHUT_RDWR);             /* its end is read in ready() */
}
static void tell_number(const char *word, int value)
{
	char text[32]; snprintf(text, sizeof text, "%s\t%d", word, value); tell(text);
}
static void tell_calls(void) { char text[sizeof calls + 8]; snprintf(text, sizeof text, "calls\n%s", calls); tell(text); }

/* The phone's own state for the car's display: when it changed, looked at every PHONE_MS while a headset is there. */
static void tell_phone(lv_timer_t *timer)
{
	struct plat_modem modem; char text[sizeof phone];
	plat_modem_status(&modem);
	bool service = false; int bars = shell_signal_bars(&modem, &service);        /* 0..4, of 5 */
	int charge = plat_battery();
	snprintf(text, sizeof text, "phone\t%d\t%d\t%d\t%d\t%s", service, bars ? bars + 1 : service, modem.registration == 5,
		 charge < 0 ? 0 : (charge + 10) / 20, service ? carrier : "");
	if (timer && !strcmp(text, phone)) return;
	snprintf(phone, sizeof phone, "%s", text);
	tell(phone);
}

static void carrier_read(int status, const char *output, void *user)
{
	(void)user;
	const char *line = status || !output ? NULL : !strncmp(output, "carrier\t", 8) ? output : strstr(output, "\ncarrier\t");
	if (!line) return;
	line = strchr(line, '\t') + 1;
	snprintf(carrier, sizeof carrier, "%.*s", (int)strcspn(line, "\t\n"), line);
	if (address[0]) tell_phone(phone_timer);
}
static void audio_now(int next)
{
	if ((int)audio == next) return;
	audio = next;
	apps_headset_changed(0);
}
static void route(void)
{
	if (talking && !taken_away && address[0] && audio == AUDIO_OFF) { tell("audio\ton"); audio_now(AUDIO_ASKED); }
	else if (audio != AUDIO_OFF && (taken_away || !calls[0])) { ending = !calls[0]; tell("audio\toff"); }       /* answered so */
}
void bt_handsfree_use(bool on)
{
	taken_away = !on;
	route();
}
void bt_handsfree_volume_set(int value)
{
	volume = value < 0 ? 0 : value > 15 ? 15 : value;
	settings_write_int("bt_call_volume", volume);
	tell_number("volume", volume);
}
void bt_handsfree_calls(const char *list, bool answered)
{
	bool same = !strcmp(list, calls);
	talking = answered;
	if (same) return;
	snprintf(calls, sizeof calls, "%s", list);
	if (!calls[0]) taken_away = false;           /* the next call goes to the headset again */
	tell_calls();
	route();
}
void bt_handsfree_answer(int result) { tell_number("done", result); }

/* ------------------------------------------------------------------------------------------- the connection */
static char *field(char **from) { char *value = strsep(from, "\t"); return value ? value : ""; }
static void said(char *text)
{
	char *rest = text; const char *word = field(&rest);
	if (!strcmp(word, "headset")) {
		bool came = !address[0];
		battery = atoi(field(&rest)); field(&rest);
		snprintf(address, sizeof address, "%s", field(&rest));
		snprintf(name, sizeof name, "%s", field(&rest));
		if (!came || !address[0]) return;
		taken_away = volume_said = false;
		volume = settings_read_int("bt_call_volume", VOLUME_FIRST);
		tell_phone(NULL);
		static const char *const about[] = {"flip-settings-info", NULL};
		job_run_argv(about, carrier_read, NULL, true);
		if (!phone_timer) phone_timer = lv_timer_create(tell_phone, PHONE_MS, NULL);
		tell_calls();
		route();
		apps_headset_changed(0);
	} else if (!strcmp(word, "audio")) {
		const char *how = field(&rest);
		if (!strcmp(how, "on")) {
			if (!calls[0]) { tell("audio\toff"); return; }       /* the call ended while the link came up */
			if (taken_away && audio == AUDIO_OFF) taken_away = false;    /* the headset's own button */
			audio_now(AUDIO_ON);
			if (!volume_said) tell_number("volume", volume);
			route();
		} else {
			bool over = ending; ending = false;
			if (!strcmp(how, "failed") && !over && audio != AUDIO_OFF) shell_toast("Bluetooth audio failed");
			taken_away = !over && calls[0];
			audio_now(AUDIO_OFF);
			route();                     /* a next call, begun meanwhile */
		}
	} else if (!strcmp(word, "volume")) {
		volume = atoi(field(&rest)); volume_said = true;
		settings_write_int("bt_call_volume", volume);
		apps_bt_volume_changed();
	} else if (!strcmp(word, "do")) {
		word = field(&rest);
		int result = apps_headset_asks(word, field(&rest));
		if (result >= 0) bt_handsfree_answer(result);         /* else once it is known */
	}
}
static void gone(void)
{
	plat_unwatch_fd(connection); close(connection); connection = -1;
	if (phone_timer) lv_timer_delete(phone_timer);
	phone_timer = NULL; address[0] = 0;
	taken_away = ending = false; audio = AUDIO_OFF;
	apps_headset_changed(0);
}
static void ready(int fd, short events, void *user)
{
	(void)fd; (void)events; (void)user;
	if (!plat_read_texts(&connection, said)) gone();
}
static void arriving(int fd, short events, void *user)
{
	(void)events; (void)user;
	int next = plat_accept_own(fd);
	if (next < 0) return;
	if (connection >= 0) gone();                 /* the service started again before the end of its last connection was read */
	if (plat_watch_fd(next, ready, NULL)) connection = next; else close(next);
}
void bt_handsfree_start(void) { plat_listen("bt-handsfree", "FLIPUI_BT_HANDSFREE_SOCK", arriving); }

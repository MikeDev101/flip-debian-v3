/* Music as a car or a headset sees it (AVRCP): BlueZ takes a player of us (Media1.RegisterPlayer, an MPRIS one), shows what
 * plays on the car's display and passes on its buttons. The bus connection is bt_status.c's. Nothing here runs unless
 * what plays changes or a button is pressed. */
#include "flipui.h"
#include "../../tools/platform/bt-pairing-agent/dbus_wire.h"
#include <string.h>

#define PLAYER "/org/flip/player"
#define MPRIS "org.mpris.MediaPlayer2.Player"
#define ERRORS "org.freedesktop.DBus.Error."
static struct dbus_conn *bus;           /* NULL: no BlueZ */

static void entry(struct dbus_writer *w, const char *key, const char *signature)
{
	dbus_write_align(w, 8); dbus_write_str(w, key); dbus_write_sig(w, signature);
}
static void text(struct dbus_writer *w, const char *key, const char *value) { entry(w, key, "s"); dbus_write_str(w, value); }
static void time_us(struct dbus_writer *w, const char *key, unsigned ms)
{
	unsigned long long us = ms * 1000ULL;
	entry(w, key, "x"); dbus_write_align(w, 8);
	dbus_write_u32(w, (uint32_t)us); dbus_write_u32(w, (uint32_t)(us >> 32));
}
static void metadata(struct dbus_writer *w, const struct music_now *now)
{
	size_t start, by_start, length = dbus_write_array_begin(w, 8, &start);
	text(w, "xesam:title", now->title);
	entry(w, "xesam:artist", "as");
	size_t by = dbus_write_array_begin(w, 4, &by_start);
	if (now->by[0]) dbus_write_str(w, now->by);
	dbus_write_array_end(w, by, by_start);
	if (now->length_ms) time_us(w, "mpris:length", now->length_ms);
	dbus_write_array_end(w, length, start);
}
/* The a{sv} of the player: all of it, or what changes as it plays */
static void state(struct dbus_writer *w, bool all)
{
	static const char *const can[] = {"CanPlay", "CanPause", "CanGoNext", "CanGoPrevious", "CanControl"};
	struct music_now now; bool any = music_now(&now);
	size_t start, length = dbus_write_array_begin(w, 8, &start);
	text(w, "PlaybackStatus", now.plays ? "Playing" : any ? "Paused" : "Stopped");
	entry(w, "Metadata", "a{sv}"); metadata(w, &now);
	time_us(w, "Position", now.position_ms);
	for (unsigned i = 0; all && i < sizeof can / sizeof *can; i++) { entry(w, can[i], "b"); dbus_write_bool(w, true); }
	if (all) text(w, "Identity", "Music");
	dbus_write_array_end(w, length, start);
}
static void send(struct dbus_writer *w, size_t fields, size_t body) { if (dbus_build_finish(w, fields, body)) dbus_conn_send(bus, w, 200, NULL); }

void bt_player_register(struct dbus_conn *connection)
{
	struct dbus_writer w; size_t fields = 0, body = 0;
	bus = connection;
	if (!bus) return;
	dbus_build_method_call_begin(&w, DBUS_FLAG_NO_REPLY_EXPECTED | DBUS_FLAG_NO_AUTO_START, "org.bluez", "/org/bluez/hci0", "org.bluez.Media1",
				     "RegisterPlayer", "oa{sv}", &fields, &body);
	dbus_write_objpath(&w, PLAYER);
	state(&w, true);
	send(&w, fields, body);
}
void bt_player_changed(void)
{
	struct dbus_writer w; size_t fields = 0, body = 0, start;
	if (!bus || !bt_music_there()) return;
	dbus_build_method_call_begin(&w, DBUS_FLAG_NO_REPLY_EXPECTED, NULL, PLAYER, "org.freedesktop.DBus.Properties", "PropertiesChanged",
				     "sa{sv}as", &fields, &body);
	dbus_write_str(&w, MPRIS);
	state(&w, false);
	size_t gone = dbus_write_array_begin(&w, 4, &start); dbus_write_array_end(&w, gone, start);
	send(&w, fields, body);
}
void bt_player_asked(const struct dbus_msg *message)
{
	struct dbus_writer w; size_t fields = 0, body = 0; const char *what = message->member;
	bool ours = !strcmp(message->path, PLAYER) && !strcmp(message->interface, MPRIS) && !apps_call_in_progress(), known = true;
	if (ours && !strcmp(what, "Next")) music_step(true);
	else if (ours && !strcmp(what, "Previous")) music_step(false);
	else if (ours && !strcmp(what, "PlayPause")) music_media_button();
	else if (ours && !strcmp(what, "Play")) music_step_to(true);
	else if (ours && (!strcmp(what, "Pause") || !strcmp(what, "Stop"))) music_step_to(false);
	else known = false;
	if (known) {
		dbus_build_method_return_begin(&w, message->sender, message->serial, "", &fields, &body);
		send(&w, fields, body);
	} else {
		dbus_build_error_begin(&w, message->sender, message->serial, ERRORS "NotSupported", "");
		dbus_conn_send(bus, &w, 200, NULL);
	}
}

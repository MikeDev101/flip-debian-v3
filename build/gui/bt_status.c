/* Bluetooth for the status bar: off, on, a device connected, or busy (a scan, a pairing, a file on its way); each device's
 * battery; and whether one that plays music is there, which the sound then follows. From BlueZ's own signals on the system bus
 * (Adapter1 Powered and Discovering, Device1 Connected, Battery1, MediaTransport1), asked once when BlueZ appears;
 * nothing is polled. BlueZ gone (stopped, or starting again) is off until it says otherwise, whatever was under way. */
#include "flipui.h"
#include "../../tools/platform/bt-pairing-agent/dbus_wire.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define BLUEZ "org.bluez"
#define BUS "org.freedesktop.DBus"
#define ADAPTER "/org/bluez/hci0"
#define A2DP_SOURCE "0000110a-"           /* the phone's end of a transport that plays its music; its other end is a phone that plays here */
enum { CONNECTED_MAX = 16, RETRY_MS = 5000, RETRY_LONGEST_MS = 60000 };
static struct dbus_conn bus;            /* 128 KiB of buffers: nothing set here, or they are in the file too */
static bool connected_to_bus;
static struct dbus_msg message;
static struct { bool powered, discovering; struct device { char path[64]; int battery; bool music; } devices[CONNECTED_MAX]; } bluez;
static bool music_there;                /* as last told */
static char owner[128];                 /* BlueZ's name on the bus; "" while it is not there */
static uint32_t asked;                  /* the question of BlueZ's whole state still to be answered */
static long long retry_at, retry_ms = RETRY_MS;

enum bt_status bt_status(void)
{
	const char *preview = getenv("FLIPUI_MOCK") ? getenv("FLIPUI_BLUETOOTH") : NULL;       /* off, on, connected or busy */
	if (preview) return !strcmp(preview, "busy") ? BT_STATUS_BUSY : !strcmp(preview, "connected") ? BT_STATUS_CONNECTED : !strcmp(preview, "on") ? BT_STATUS_ON : BT_STATUS_OFF;
	if (!bluez.powered) return BT_STATUS_OFF;
	if (bluez.discovering || bt_operation_active() || bt_file_moving()) return BT_STATUS_BUSY;
	for (unsigned i = 0; i < CONNECTED_MAX; i++) if (bluez.devices[i].path[0]) return BT_STATUS_CONNECTED;
	return BT_STATUS_ON;
}

int bt_battery(const char *address)
{
	int calls = bt_handsfree_battery(address);         /* what a headset says on its call link is the newest */
	for (unsigned i = 0; calls < 0 && i < CONNECTED_MAX; i++) {
		const char *path = bluez.devices[i].path; unsigned same = 0;
		for (path += strlen(path) > 17 ? strlen(path) - 17 : strlen(path); path[same] && (path[same] == address[same] || path[same] == '_'); same++) {}
		if (same == 17) return bluez.devices[i].battery;
	}
	return calls;
}
bool bt_music_there(void) { return music_there; }
/* The connected device whose object, or an object of which, PATH is */
static struct device *device_of(const char *path)
{
	for (unsigned i = 0; i < CONNECTED_MAX; i++) {
		size_t length = strlen(bluez.devices[i].path);
		if (length && !strncmp(path, bluez.devices[i].path, length) && (!path[length] || path[length] == '/')) return &bluez.devices[i];
	}
	return NULL;
}
/* A headset, speaker or car for music came or went: the sound follows (it goes there, or what played is paused). */
static void music_follows(void)
{
	bool there = false;
	for (unsigned i = 0; i < CONNECTED_MAX; i++) there |= bluez.devices[i].path[0] && bluez.devices[i].music;
	if (there == music_there) return;
	music_there = there;
	if (there) { plat_audio_control("media-headset\n"); bt_player_changed(); }
	else { music_headset_changed(false); media_headset_changed(0); }
}
static void device_connected(const char *path, bool connected)
{
	struct device *entry = device_of(path);
	if (entry && !connected) entry->path[0] = 0;
	if (entry || !connected) return;
	for (unsigned i = 0; i < CONNECTED_MAX && !entry; i++) if (!bluez.devices[i].path[0]) entry = &bluez.devices[i];
	if (!entry || strlen(path) >= sizeof entry->path) return;
	*entry = (struct device){.battery = -1};
	strcpy(entry->path, path);
}

/* INTERFACE's a{sv} on PATH, all of its properties or the changed ones; false when it cannot be read */
static bool properties(struct dbus_reader *r, const char *path, const char *interface)
{
	size_t end; const char *key, *signature, *uuid; bool value; uint8_t percent;
	bool adapter = !strcmp(interface, BLUEZ ".Adapter1") && !strcmp(path, ADAPTER), device = !strcmp(interface, BLUEZ ".Device1");
	if (!dbus_read_array_begin(r, 8, &end)) return false;
	while (r->pos < end) {
		if (!dbus_read_align(r, 8) || !dbus_read_str(r, &key, NULL) || !dbus_read_sig(r, &signature)) return false;
		if (!strcmp(signature, "y") && !strcmp(interface, BLUEZ ".Battery1") && !strcmp(key, "Percentage")) {
			if (!dbus_read_u8(r, &percent)) return false;
			if (device_of(path)) device_of(path)->battery = percent;
			continue;
		}
		if (!strcmp(signature, "s") && !strcmp(interface, BLUEZ ".MediaTransport1") && !strcmp(key, "UUID")) {
			if (!dbus_read_str(r, &uuid, NULL)) return false;
			if (device_of(path) && !strncmp(uuid, A2DP_SOURCE, sizeof A2DP_SOURCE - 1)) device_of(path)->music = true;
			continue;
		}
		if (strcmp(signature, "b")) { if (!dbus_skip_signature(r, &signature, 0)) return false; continue; }
		if (!dbus_read_bool(r, &value)) return false;
		if (adapter && !strcmp(key, "Powered")) bluez.powered = value;
		else if (adapter && !strcmp(key, "Discovering")) bluez.discovering = value;
		else if (device && !strcmp(key, "Connected")) device_connected(path, value);
	}
	return true;
}
/* The a{sa{sv}} of an object: its interfaces with their properties */
static bool interfaces(struct dbus_reader *r, const char *path)
{
	size_t end; const char *interface;
	if (!dbus_read_array_begin(r, 8, &end)) return false;
	while (r->pos < end) {
		if (!dbus_read_align(r, 8) || !dbus_read_str(r, &interface, NULL) || !properties(r, path, interface)) return false;
	}
	return true;
}
static void all_objects(void)
{
	struct dbus_reader r; size_t end; const char *path;
	dbus_reader_init_body(&r, &message);
	memset(&bluez, 0, sizeof bluez);
	if (strcmp(message.signature, "a{oa{sa{sv}}}") || !dbus_read_array_begin(&r, 8, &end)) return;
	/* twice: a device's battery and transport may be listed before the device itself */
	for (size_t from = r.pos, pass = 0; pass < 2; pass++)
		for (r.pos = from; r.pos < end;) if (!dbus_read_align(&r, 8) || !dbus_read_objpath(&r, &path) || !interfaces(&r, path)) return;
}
static void removed(void)
{
	struct dbus_reader r; size_t end; const char *path, *interface;
	dbus_reader_init_body(&r, &message);
	if (strcmp(message.signature, "oas") || !dbus_read_objpath(&r, &path) || !dbus_read_array_begin(&r, 4, &end)) return;
	while (r.pos < end && dbus_read_str(&r, &interface, NULL)) {
		if (!strcmp(interface, BLUEZ ".Device1")) device_connected(path, false);
		else if (!strcmp(interface, BLUEZ ".MediaTransport1") && device_of(path)) device_of(path)->music = false;
		else if (!strcmp(interface, BLUEZ ".Battery1") && device_of(path)) device_of(path)->battery = -1;
		else if (!strcmp(interface, BLUEZ ".Adapter1") && !strcmp(path, ADAPTER)) memset(&bluez, 0, sizeof bluez);
	}
}

/* A call whose answer comes as every other message does; nothing here waits for one. */
static uint32_t call(const char *to, const char *path, const char *interface, const char *method, const char *text)
{
	struct dbus_writer w; size_t fields = 0, body = 0; uint32_t serial = 0;
	dbus_build_method_call_begin(&w, DBUS_FLAG_NO_AUTO_START, to, path, interface, method, text ? "s" : "", &fields, &body);
	if (text) dbus_write_str(&w, text);
	return dbus_build_finish(&w, fields, body) && dbus_conn_send(&bus, &w, 200, &serial) >= 0 ? serial : 0;
}
static void ask(void) { asked = call(BLUEZ, "/", BUS ".ObjectManager", "GetManagedObjects", NULL); }

static void handle(void)
{
	struct dbus_reader r; const char *text, *before, *after;
	dbus_reader_init_body(&r, &message);
	if (asked && message.reply_serial == asked) {
		asked = 0;
		if (message.type != DBUS_TYPE_METHOD_RETURN) return;                 /* no BlueZ: its NameOwnerChanged asks again */
		snprintf(owner, sizeof owner, "%s", message.sender);
		all_objects();
		bt_player_register(&bus);
	} else if (message.type == DBUS_TYPE_METHOD_CALL) {
		if (owner[0] && !strcmp(message.sender, owner)) bt_player_asked(&message);
	} else if (message.type != DBUS_TYPE_SIGNAL) return;
	else if (!strcmp(message.sender, BUS)) {
		if (strcmp(message.member, "NameOwnerChanged") || strcmp(message.signature, "sss") || !dbus_read_str(&r, &text, NULL) ||
		    !dbus_read_str(&r, &before, NULL) || !dbus_read_str(&r, &after, NULL) || strcmp(text, BLUEZ)) return;
		memset(&bluez, 0, sizeof bluez); owner[0] = 0; asked = 0;
		bt_player_register(NULL);
		if (after[0]) ask();
	} else if (!owner[0] || strcmp(message.sender, owner)) return;
	else if (!strcmp(message.member, "PropertiesChanged") && !strcmp(message.signature, "sa{sv}as")) {
		if (dbus_read_str(&r, &text, NULL)) properties(&r, message.path, text);
	} else if (!strcmp(message.member, "InterfacesAdded") && !strcmp(message.signature, "oa{sa{sv}}")) {
		if (dbus_read_objpath(&r, &text)) interfaces(&r, text);
	} else if (!strcmp(message.member, "InterfacesRemoved")) removed();
}

static void leave(void)
{
	if (connected_to_bus) { plat_unwatch_fd(bus.fd); dbus_conn_close(&bus); }
	connected_to_bus = false; owner[0] = 0; asked = 0;
	bt_player_register(NULL);
	memset(&bluez, 0, sizeof bluez);
	retry_at = plat_now_ms() + retry_ms;
	retry_ms = retry_ms * 2 < RETRY_LONGEST_MS ? retry_ms * 2 : RETRY_LONGEST_MS;
}
static void ready(int fd, short events, void *user)
{
	(void)fd; (void)events; (void)user;
	enum bt_status before = bt_status();
	int got = dbus_conn_pump_rx(&bus) < 0 ? -1 : 1;
	while (got > 0 && (got = dbus_conn_pop_msg(&bus, &message)) > 0) { retry_ms = RETRY_MS; handle(); }
	if (got < 0) leave();
	music_follows();
	if (bt_status() != before) shell_tick();
}
void bt_status_tick(void)               /* once a second: only to come back to a bus that went away */
{
	static const char *const rules[] = {
		"type='signal',sender='" BUS "',member='NameOwnerChanged',arg0='" BLUEZ "'",
		"type='signal',sender='" BLUEZ "',member='PropertiesChanged',arg0='" BLUEZ ".Adapter1'",
		"type='signal',sender='" BLUEZ "',member='PropertiesChanged',arg0='" BLUEZ ".Device1'",
		"type='signal',sender='" BLUEZ "',member='PropertiesChanged',arg0='" BLUEZ ".Battery1'",
		"type='signal',sender='" BLUEZ "',interface='" BUS ".ObjectManager'",
	};
	if (connected_to_bus || plat_now_ms() < retry_at || (getenv("FLIPUI_MOCK") && !getenv("FLIP_BT_BUS_ADDRESS"))) return;
	connected_to_bus = !dbus_conn_open(&bus, NULL, 500);
	if (!connected_to_bus || !plat_watch_fd(bus.fd, ready, NULL)) { leave(); return; }
	for (unsigned i = 0; i < sizeof rules / sizeof *rules; i++)
		if (!call(BUS, "/org/freedesktop/DBus", BUS, "AddMatch", rules[i])) { leave(); return; }
	ask();
}

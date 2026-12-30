/* Bluetooth for the status bar: off, on, a device connected, or busy (a scan, a pairing, a file on its way). From BlueZ's
 * own signals on the system bus (Adapter1 Powered and Discovering, Device1 Connected), asked once when BlueZ appears;
 * nothing is polled. BlueZ gone (stopped, or starting again) is off until it says otherwise, whatever was under way. */
#include "flipui.h"
#include "../../tools/platform/bt-pairing-agent/dbus_wire.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define BLUEZ "org.bluez"
#define BUS "org.freedesktop.DBus"
#define ADAPTER "/org/bluez/hci0"
enum { CONNECTED_MAX = 16, RETRY_MS = 5000, RETRY_LONGEST_MS = 60000 };
static struct dbus_conn bus;            /* 128 KiB of buffers: nothing set here, or they are in the file too */
static bool connected_to_bus;
static struct dbus_msg message;
static struct { bool powered, discovering; char connected[CONNECTED_MAX][64]; } bluez;
static char owner[128];                 /* BlueZ's name on the bus; "" while it is not there */
static uint32_t asked;                  /* the question of BlueZ's whole state still to be answered */
static long long retry_at, retry_ms = RETRY_MS;

enum bt_status bt_status(void)
{
	const char *preview = getenv("FLIPUI_MOCK") ? getenv("FLIPUI_BLUETOOTH") : NULL;       /* off, on, connected or busy */
	if (preview) return !strcmp(preview, "busy") ? BT_STATUS_BUSY : !strcmp(preview, "connected") ? BT_STATUS_CONNECTED : !strcmp(preview, "on") ? BT_STATUS_ON : BT_STATUS_OFF;
	if (!bluez.powered) return BT_STATUS_OFF;
	if (bluez.discovering || bt_operation_active() || bt_file_moving()) return BT_STATUS_BUSY;
	for (unsigned i = 0; i < CONNECTED_MAX; i++) if (bluez.connected[i][0]) return BT_STATUS_CONNECTED;
	return BT_STATUS_ON;
}

static void device_connected(const char *path, bool connected)
{
	char *entry = NULL;
	for (unsigned i = 0; i < CONNECTED_MAX; i++) {
		if (!strcmp(bluez.connected[i], path)) entry = bluez.connected[i];
		else if (!entry && connected && !bluez.connected[i][0]) entry = bluez.connected[i];
	}
	if (entry && strlen(path) < sizeof bluez.connected[0]) strcpy(entry, connected ? path : "");
}

/* INTERFACE's a{sv} on PATH, all of its properties or the changed ones; false when it cannot be read */
static bool properties(struct dbus_reader *r, const char *path, const char *interface)
{
	size_t end; const char *key, *signature; bool value;
	bool adapter = !strcmp(interface, BLUEZ ".Adapter1") && !strcmp(path, ADAPTER), device = !strcmp(interface, BLUEZ ".Device1");
	if (!dbus_read_array_begin(r, 8, &end)) return false;
	while (r->pos < end) {
		if (!dbus_read_align(r, 8) || !dbus_read_str(r, &key, NULL) || !dbus_read_sig(r, &signature)) return false;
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
	while (r->pos < end)
		if (!dbus_read_align(r, 8) || !dbus_read_str(r, &interface, NULL) || !properties(r, path, interface)) return false;
	return true;
}
static void all_objects(void)
{
	struct dbus_reader r; size_t end; const char *path;
	dbus_reader_init_body(&r, &message);
	memset(&bluez, 0, sizeof bluez);
	if (strcmp(message.signature, "a{oa{sa{sv}}}") || !dbus_read_array_begin(&r, 8, &end)) return;
	while (r.pos < end) if (!dbus_read_align(&r, 8) || !dbus_read_objpath(&r, &path) || !interfaces(&r, path)) return;
}
static void removed(void)
{
	struct dbus_reader r; size_t end; const char *path, *interface;
	dbus_reader_init_body(&r, &message);
	if (strcmp(message.signature, "oas") || !dbus_read_objpath(&r, &path) || !dbus_read_array_begin(&r, 4, &end)) return;
	while (r.pos < end && dbus_read_str(&r, &interface, NULL)) {
		if (!strcmp(interface, BLUEZ ".Device1")) device_connected(path, false);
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
	} else if (message.type != DBUS_TYPE_SIGNAL) return;
	else if (!strcmp(message.sender, BUS)) {
		if (strcmp(message.member, "NameOwnerChanged") || strcmp(message.signature, "sss") || !dbus_read_str(&r, &text, NULL) ||
		    !dbus_read_str(&r, &before, NULL) || !dbus_read_str(&r, &after, NULL) || strcmp(text, BLUEZ)) return;
		memset(&bluez, 0, sizeof bluez); owner[0] = 0; asked = 0;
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
	if (bt_status() != before) shell_tick();
}
void bt_status_tick(void)               /* once a second: only to come back to a bus that went away */
{
	static const char *const rules[] = {
		"type='signal',sender='" BUS "',member='NameOwnerChanged',arg0='" BLUEZ "'",
		"type='signal',sender='" BLUEZ "',member='PropertiesChanged',arg0='" BLUEZ ".Adapter1'",
		"type='signal',sender='" BLUEZ "',member='PropertiesChanged',arg0='" BLUEZ ".Device1'",
		"type='signal',sender='" BLUEZ "',interface='" BUS ".ObjectManager'",
	};
	if (connected_to_bus || plat_now_ms() < retry_at || (getenv("FLIPUI_MOCK") && !getenv("FLIP_BT_BUS_ADDRESS"))) return;
	connected_to_bus = !dbus_conn_open(&bus, NULL, 500);
	if (!connected_to_bus || !plat_watch_fd(bus.fd, ready, NULL)) { leave(); return; }
	for (unsigned i = 0; i < sizeof rules / sizeof *rules; i++)
		if (!call(BUS, "/org/freedesktop/DBus", BUS, "AddMatch", rules[i])) { leave(); return; }
	ask();
}

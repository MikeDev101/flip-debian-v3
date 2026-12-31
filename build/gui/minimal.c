/* Minimal mode (owner, 2026-12-23; docs/ui/minimal-mode.md): a phone without its advanced and internet features. While
 * /etc/flip/minimal_mode is 1 the Radio and Terminal apps, the hotspot, USB networking and tethering, and files over
 * Bluetooth other than contact cards are neither shown (apps.c, settings.c) nor done: flip-hookd refuses to start them
 * for the interface, and flip-bt-receive refuses the files. Here: the choice, and the end of what runs when it is made. */
#include "flipui.h"
#include <string.h>
#include <strings.h>

bool minimal_mode(void) { return settings_read_int("minimal_mode", 0) == 1; }
bool minimal_shares(const char *const *paths, unsigned count)
{
	if (!minimal_mode()) return true;
	for (unsigned i = 0; i < count; i++) {
		const char *dot = strrchr(paths[i], '.');
		if (!dot || strcasecmp(dot, ".vcf")) return false;
	}
	return true;
}
static void ended(int status, const char *output, void *what)
{
	(void)output;
	if (status) shell_toast_outcome(what);
}
static void turn_off(const char *program, const char *const *args, const char *failed)
{
	if (plat_file_exists("FLIPUI_MOCK", "/usr/local/sbin", program)) job_run_argv(args, ended, (void *)failed, true);
}
static void end_all(bool hotspot)
{
	static const char *const stop[] = {"flip-hotspot", "stop", NULL}, *const network[] = {"flip-usb", "set", "networking", "off", NULL},
	                  *const tethering[] = {"flip-usb", "set", "tethering", "off", NULL}, *const bluetooth[] = {"flip-bt-tether", "set", "off", NULL};
	terminal_close_all();
	music_station_end();
	if (hotspot) turn_off("flip-hotspot", stop, "Hotspot still on");
	turn_off("flip-usb", network, "USB networking still on");
	turn_off("flip-usb", tethering, "USB tethering still on");
	turn_off("flip-bt-tether", bluetooth, "Bluetooth tethering still on");
}
void minimal_ask(void (*confirmed)(void *))
{
	page_confirm_choice("Turn on Minimal mode?", "Are you sure you want to turn on minimal mode?\n\nThe following will be unavailable:\n\n"
	                    "\xe2\x80\xa2 Hotspot and tethering\n\xe2\x80\xa2 Internet applications\n\xe2\x80\xa2 Unrestricted file sharing",
	                    "Turn on", confirmed, NULL, NULL, false);
}
bool minimal_set(bool on)
{
	if (!settings_write_int("minimal_mode", on)) return false;
	if (on) end_all(true);
	return true;
}
void minimal_start(void) { if (minimal_mode()) end_all(plat_device_flag("tether")); }

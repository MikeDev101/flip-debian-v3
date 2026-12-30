/* HD Calling's options (flip_calling.h):  cc -Wall -Wextra -Werror -o t test_flip_calling.c && ./t
 * the modem's mode for every combination at home and roaming, the settings before them, and the status word. */
#include "flip_calling.h"

static int failed;
static void is(const char *what, int got, int wanted) { if (got != wanted) { failed++; printf("FAIL %s: %d, wanted %d\n", what, got, wanted); } }
static void says(const char *what, struct flip_calling_facts f, const char *wanted)
{
	const char *got = flip_calling_status(&f);
	if (strcmp(got, wanted)) { failed++; printf("FAIL %s: %s, wanted %s\n", what, got, wanted); }
}
static void put(const char *directory, const char *name, const char *text)
{
	char path[300]; snprintf(path, sizeof path, "%s/%s", directory, name);
	FILE *f = text ? fopen(path, "w") : NULL;
	if (f) { fputs(text, f); fclose(f); } else unlink(path);
}

int main(void)
{
	enum { W = FLIP_CALLING_WIFI, C = FLIP_CALLING_CELLULAR };
	static const struct { struct flip_calling options; int home, roaming; } modes[] = {
		{{true, W, W}, FLIP_MODE_CELLULAR_PREFERRED, FLIP_MODE_WIFI_PREFERRED}, {{true, W, C}, FLIP_MODE_CELLULAR_PREFERRED, FLIP_MODE_WIFI_PREFERRED},
		{{true, C, W}, FLIP_MODE_CELLULAR_PREFERRED, FLIP_MODE_CELLULAR_ONLY}, {{true, C, C}, FLIP_MODE_CELLULAR_PREFERRED, FLIP_MODE_CELLULAR_ONLY},
		{{false, W, W}, FLIP_MODE_WIFI_ONLY, FLIP_MODE_WIFI_ONLY}, {{false, W, C}, FLIP_MODE_CELLULAR_ONLY, FLIP_MODE_WIFI_PREFERRED},
		{{false, C, W}, FLIP_MODE_WIFI_ONLY, FLIP_MODE_CELLULAR_ONLY}, {{false, C, C}, FLIP_MODE_CELLULAR_ONLY, FLIP_MODE_CELLULAR_ONLY}};
	for (unsigned i = 0; i < sizeof modes / sizeof *modes; i++) {
		is("home", flip_calling_mode(modes[i].options, false), modes[i].home);
		is("roaming", flip_calling_mode(modes[i].options, true), modes[i].roaming);
	}

	/* the settings before: calling_preference, wifi_calling -> automatic, roaming, connection */
	static const struct { const char *preference, *old_switch; struct flip_calling options; } before[] = {
		{"0\n", NULL, {true, W, C}}, {"1\n", "1\n", {false, C, C}}, {"2\n", NULL, {false, W, C}}, {"3\n", NULL, {false, W, W}},
		{NULL, "1\n", {true, W, C}}, {NULL, "0\n", {false, C, C}}, {NULL, NULL, {false, C, C}}, {"7\n", NULL, {false, C, C}}, {"x", "1\n", {true, W, C}}};
	char directory[] = "/tmp/flip-calling-XXXXXX";
	if (!mkdtemp(directory)) return 1;
	for (unsigned i = 0; i < sizeof before / sizeof *before; i++) {
		put(directory, "calling_preference", before[i].preference); put(directory, "wifi_calling", before[i].old_switch);
		struct flip_calling c = flip_calling_load(directory);
		is("automatic before", c.automatic, before[i].options.automatic);
		is("roaming before", c.roaming, before[i].options.roaming);
		is("connection before", c.connection, before[i].options.connection);
	}
	put(directory, "calling_preference", "0\n"); put(directory, "calling_automatic", "0\n"); put(directory, "calling_connection", "9\n");
	is("written option wins, a bad one does not", flip_calling_mode_now(directory, directory), FLIP_MODE_CELLULAR_ONLY);
	put(directory, "roaming", "1\n");
	is("the roaming state", flip_calling_mode_now(directory, directory), FLIP_MODE_WIFI_PREFERRED);
	static const char *const names[] = {"calling_preference", "wifi_calling", "calling_automatic", "calling_connection", "roaming"};
	for (unsigned i = 0; i < 5; i++) put(directory, names[i], NULL);
	rmdir(directory);

	/* the status: at NOW 100, a deadline of 200 is still ahead */
#define S(...) (struct flip_calling_facts){.enabled = true, .now = 100, __VA_ARGS__}
	const enum flip_calling_mode ONLY_CELL = FLIP_MODE_CELLULAR_ONLY, AUTO = FLIP_MODE_CELLULAR_PREFERRED,
		WIFI_FIRST = FLIP_MODE_WIFI_PREFERRED, ONLY_WIFI = FLIP_MODE_WIFI_ONLY;
	says("Enable off", (struct flip_calling_facts){.registered = true, .refused = true, .now = 100, .switching = 200}, "Off");
	says("on LTE", S(.mode = AUTO, .registered = true), "On");
	says("on Wi-Fi", S(.mode = AUTO, .registered = true, .over_wifi = true, .wifi = true, .airplane = true), "On");
	says("waiting to register", S(.mode = AUTO, .activating = 200), "Connecting");
	says("the wait ran out", S(.mode = AUTO, .activating = 99), "Problem");
	says("refused", S(.mode = AUTO, .activating = 200, .refused = true), "Problem");
	says("LTE to Wi-Fi in airplane mode", S(.mode = AUTO, .airplane = true, .wifi = true, .switching = 200), "Switching");
	says("... timed out", S(.mode = AUTO, .airplane = true, .wifi = true, .switching = 99), "Problem");
	says("airplane mode without Wi-Fi", S(.mode = AUTO, .airplane = true, .switching = 200, .activating = 200), "Problem");
	says("Wi-Fi to LTE, both waits", S(.mode = AUTO, .switching = 200, .activating = 200), "Switching");
	says("WiFi Only chosen while on LTE", S(.mode = ONLY_WIFI, .wifi = true, .registered = true, .switching = 200), "Switching");
	says("... done", S(.mode = ONLY_WIFI, .wifi = true, .registered = true, .over_wifi = true, .switching = 200), "On");
	says("... timed out, still on LTE", S(.mode = ONLY_WIFI, .wifi = true, .registered = true, .switching = 99), "On");
	says("... refused", S(.mode = ONLY_WIFI, .wifi = true, .registered = true, .switching = 200, .wifi_refused = true), "Problem");
	says("WiFi Only without Wi-Fi", S(.mode = ONLY_WIFI, .activating = 200), "Problem");
	says("Cellular Only chosen while on Wi-Fi", S(.mode = ONLY_CELL, .wifi = true, .registered = true, .over_wifi = true, .switching = 200), "Switching");
	says("roaming, Wi-Fi fails, LTE works", S(.mode = WIFI_FIRST, .wifi = true, .registered = true, .wifi_refused = true), "On");
	says("roaming, no Wi-Fi", S(.mode = WIFI_FIRST, .registered = true), "On");
	says("an old Wi-Fi failure while LTE is awaited", S(.mode = AUTO, .wifi_refused = true, .activating = 200), "Connecting");
	says("the modem's handover", S(.mode = AUTO, .wifi = true, .registered = true, .handover = 200), "Switching");
	says("just enabled", S(.mode = AUTO, .changed = true, .refused = true), "Connecting");
	says("just changed", S(.mode = ONLY_CELL, .registered = true, .over_wifi = true, .wifi = true, .changed = true), "Switching");
	puts(failed ? "failed" : "all passed");
	return failed != 0;
}

/* Exercise the real ARM UI event loop without waiting for its one-second tick. */
#include "../build/gui/apps.c"
#include "../build/gui/shell.c"
#include <assert.h>

static void append_event(const char *path, const char *mode, const char *line)
{
	FILE *file = fopen(path, mode);
	assert(file);
	assert(fputs(line, file) >= 0);
	assert(!fclose(file));
}

static void drain(void)
{
	for (unsigned i = 0; i < 4; i++) plat_poll(10);
}

int main(void)
{
	const char *path = getenv("FLIPUI_EVENTS");
	assert(path && getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK"));
	bool start_without_journal = getenv("FLIPUI_EVENT_START_MISSING") != NULL;
	if (!start_without_journal) append_event(path, "w", "");
	plat_init();
	shell_init();
	/* Open after the old inactivity deadline. The first refresh must keep
	 * the inner display on for a fresh timeout. */
	apps_start();
	shell_key(K_LID, 1);
	last_input = plat_now_ms() - 65000;
	shell_key(K_LID, 0);
	shell_tick();
	assert(plat_screen_on());

	append_event(path, "a", "1 +FLIPCALL: 4,1,1,\"+15550100101");
	drain();
	assert(!call_active);
	plat_backlight(false);
	last_input = plat_now_ms() - 65000;
	append_event(path, "a", "\"\n");
	drain();
	shell_tick();
	assert(plat_screen_on());
	assert(call_active && page_top() == call_page);
	assert(!strcmp(call_number, "+15550100101"));

	char replacement[512];
	assert(snprintf(replacement, sizeof replacement, "%s.next", path) < (int)sizeof replacement);
	char old[512];
	assert(snprintf(old, sizeof old, "%s.previous", path) < (int)sizeof old);
	assert(!link(path, old)); /* Kernel still has the original inode after rename. */
	append_event(replacement, "w", "2 +FLIPCALL: idle\n");
	assert(!rename(replacement, path));
	drain();
	assert(!call_active);
	append_event(path, "a", "3 +FLIPCALL: 4,1,1,\"+15550100102\"\n");
	drain();
	assert(call_active && !strcmp(call_number, "+15550100102"));

	/* Other daemons replace their own files next to the journal many times a second (/run: the radio status
	 * snapshot, the property store). None of that may wake the loop. */
	char neighbour[512], staging[512];
	assert(snprintf(neighbour, sizeof neighbour, "%s.status", path) < (int)sizeof neighbour);
	assert(snprintf(staging, sizeof staging, "%s.status.tmp", path) < (int)sizeof staging);
	for (unsigned i = 0; i < 20; i++) {
		append_event(staging, "w", "1 2 3\n");
		assert(!rename(staging, neighbour));
	}
	long long before = plat_now_ms();
	assert(!plat_poll(300));
	assert(plat_now_ms() - before >= 250);

	/* Rotation: the journal becomes ".1" and the next record starts a new one; both are read. */
	char retired[512];
	assert(snprintf(retired, sizeof retired, "%s.1", path) < (int)sizeof retired);
	append_event(path, "a", "4 +FLIPCALL: idle\n");
	drain();
	assert(!call_active);
	assert(!rename(path, retired));
	drain();
	append_event(path, "a", "5 +FLIPCALL: 4,1,1,\"+15550100103\"\n");
	drain();
	assert(call_active && !strcmp(call_number, "+15550100103"));

	/* The adapter died (flip-call-event announces it): the call is over at once, not when the next adapter starts. */
	append_event(path, "a", "6 +FLIPRADIO: lost\n");
	drain();
	assert(!call_active);                                  /* the call page then says "Call ended", as for a hang-up */
	unlink(neighbour);

	shell_shutdown();
	plat_shutdown();
	puts("Radio event delivery without a UI tick, partial append, journal replacement and rotation, "
	     "no wake for neighbouring files, a lost adapter ends its call: OK");
}

/*
 * Host test for tools/vortex-restart-notice.h: which restarts get a notice, and that the texts fit the display.
 * gcc -Wall -I../tools test-restart-notice.c -lm && ./a.out
 */
#include <assert.h>
#define main ui_main
#include "vortex-recovery-ui.c"
#undef main

static const char *shown(const char *reason, const char *boot_loader_crash)
{
	const struct restart_cause *c = restart_cause_find(reason, boot_loader_crash);

	return c ? c->reason : "nothing";
}

int main(void)
{
	/* Every value of vortex_reset/reason and boot_loader_crash (drivers/power/reset/vortex-v3-reset.c). */
	assert(!strcmp(shown("normal", "none"), "nothing"));
	assert(!strcmp(shown("normal", "old_record"), "nothing"));
	assert(!strcmp(shown("normal", "new"), "boot_loader"));
	assert(!strcmp(shown("power_loss_or_first_boot", "old_record"), "nothing"));
	assert(!strcmp(shown("panic", "old_record"), "panic"));
	assert(!strcmp(shown("watchdog", "none"), "watchdog"));
	assert(!strcmp(shown("long_press", "none"), "long_press"));
	assert(!strcmp(shown("forced_restart", "none"), "forced_restart"));
	assert(!strcmp(shown("unknown_forced", "none"), "unknown_forced"));
	/* A hang ends in a restart without a record: not somebody's hand. */
	assert(!restart_cause_find("unknown_forced", "none")->forced);
	assert(restart_cause_find("forced_restart", "none")->forced);
	/* The power key held is somebody's hand, and the notice says which. */
	assert(restart_cause_find("long_press", "none")->forced);
	assert(!strcmp(restart_cause_find("long_press", "none")->cause, "Power key held"));
	assert(!strcmp(shown("panic", "new"), "panic"));	/* the kernel's own record comes first */
	assert(!strcmp(shown("", ""), "nothing"));		/* an older kernel */

	for (size_t i = 0; i < sizeof(restart_causes) / sizeof(restart_causes[0]); i++) {
		const struct restart_cause *c = &restart_causes[i];

		assert(text_width_small(c->line1) <= 220 && text_width_small(c->line2) <= 220);
		assert(text_width_small(c->label) <= 204 && text_width(c->cause) <= 204);
	}
	puts("PASS: restart notice");
	return 0;
}

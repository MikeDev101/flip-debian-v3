/* A dark main display is not drawn: after an event's tick no frame is due, and it is redrawn whole
 * as soon as it is lit. Real ARM GUI objects, fake framebuffers (tools/ui-dark-draw-test.sh). */
#include "../build/gui/apps.c"
#include "../build/gui/shell.c"
#include <assert.h>

int main(void)
{
	assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK"));
	plat_init();
	shell_init();
	apps_start();
	lv_timer_t *refresh = lv_display_get_refr_timer(plat_main_display());
	plat_draw_lit();
	lv_timer_handler();
	assert(plat_screen_on());

	/* Dark right after a whole-screen change that was never drawn: lighting must still ask for a frame, although
	 * invalidating an area LVGL already holds asks for none. */
	lv_obj_invalidate(lv_display_get_screen_active(plat_main_display()));
	plat_backlight(false);
	plat_draw_lit();
	lv_timer_handler();
	for (unsigned event = 0; event < 3; event++) {   /* what the loop does after each event while dark */
		shell_tick();
		apps_tick();
		plat_draw_lit();
		assert(lv_timer_get_paused(refresh));
		lv_timer_handler();                          /* other timers may change text: still nothing due */
		assert(lv_timer_get_paused(refresh));
	}

	/* Blank the fake panel while dark; lighting must put a whole new frame on it. */
	int panel = open(getenv("FLIPUI_FAKEFB"), O_RDWR);
	assert(panel >= 0);
	static char frame[1024 * 320];                   /* the fake panel: 1024-byte lines, 240 visible pixels */
	assert(pwrite(panel, frame, sizeof frame, 0) == (ssize_t)sizeof frame);
	plat_backlight(true);
	plat_draw_lit();
	assert(!lv_timer_get_paused(refresh));
	for (unsigned i = 0; i < 40 && !lv_timer_get_paused(refresh); i++) { usleep(5000); lv_timer_handler(); }
	assert(pread(panel, frame, sizeof frame, 0) == (ssize_t)sizeof frame);
	size_t lit = 0;
	for (size_t y = 0; y < 320; y++)
		for (size_t x = 0; x < 240 * 4; x += 4) lit += (unsigned char)frame[y * 1024 + x + 3] == 0xff;
	assert(lit == 240 * 320);                        /* every pixel (its opaque alpha), by the first refresh when lit */
	close(panel);

	shell_shutdown();
	plat_shutdown();
	puts("Nothing drawn or due while the main display is dark; redrawn at once when lit: OK");
}

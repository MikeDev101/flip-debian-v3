/* Exercise the shared notice with a real ARM/LVGL call page and mock jobs. */
#include "../build/gui/apps.c"
#include <assert.h>

int main(void)
{
	assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK"));
	plat_init();
	shell_init();
	apps_start();
	shell_key(K_LID, 0);

	call_active = true;
	call_state = 0;
	show_call();
	assert(page_top() == call_page);
	low_battery_tick(15, "Discharging");
	assert(low_battery_unseen() && !shell_notice_visible());

	call_active = false;
	call_state = -1;
	page_pop();
	shell_notice_show("New message", "Synthetic preview", NULL, 0);
	assert(shell_notice_visible());
	low_battery_tick(5, "Discharging");
	assert(low_battery_unseen() && shell_notice_visible());
	low_battery_tick(-1, "Charging");
	assert(!low_battery_unseen() && shell_notice_visible());

	low_battery_tick(5, "Discharging");
	assert(low_battery_unseen() && shell_notice_visible());
	shell_notice_hide();
	low_battery_tick(5, "Discharging");
	assert(!low_battery_unseen() && shell_notice_visible());
	low_battery_tick(-1, "Charging");
	assert(!low_battery_unseen() && !shell_notice_visible());

	shell_shutdown();
	plat_shutdown();
	puts("Low battery waits for calls and notices, preserves another notice, and clears its own: OK");
}

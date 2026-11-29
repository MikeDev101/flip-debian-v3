/* Exercise Settings job admission through the real ARM page code. */
#include "../build/gui/flipui.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned collections(void)
{
    FILE *log = fopen(getenv("FLIPUI_JOB_LOG"), "r");
    assert(log);
    unsigned count = 0;
    char line[256];
    while (fgets(line, sizeof line, log))
        if (!strcmp(line, "flip-settings-info\n")) count++;
    fclose(log);
    return count;
}

static void key(int symbol)
{
    shell_key(symbol, 1);
    shell_key(symbol, 0);
}

static void drain_for(int milliseconds)
{
    long long until = plat_now_ms() + milliseconds;
    while (plat_now_ms() < until) {
        lv_timer_handler();
        plat_poll(20);
    }
}

int main(void)
{
    assert(getenv("FLIPUI_MOCK") && getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_JOB_LOG"));
    plat_init();
    shell_init();
    apps_start();
    shell_key(K_LID, 0);

    /* Battery draws from the platform, independent of Wi-Fi, SIM and storage. */
    settings_open_battery();
    assert(!strcmp(page_top()->title, "Battery"));
    settings_tick();
    assert(collections() == 0);
    key(K_BACK);

    settings_open();
    assert(collections() == 1);
    drain_for(120);
    key(K_OK);
    assert(!strcmp(page_top()->title, "Network"));
    assert(collections() == 2);
    drain_for(120);

    /* An already due collection does not start on a non-display wake. */
    plat_backlight(false);
    assert(!plat_screen_on());
    drain_for(5100);
    settings_tick();
    assert(collections() == 2);
    plat_backlight(true);
    settings_tick();
    assert(collections() == 3);
    drain_for(120);

    key(K_BACK);
    assert(!strcmp(page_top()->title, "Settings"));
    key(K_DOWN);
    key(K_DOWN);
    key(K_OK);
    assert(!strcmp(page_top()->title, "Notifications"));
    settings_tick();
    assert(collections() == 3);
    shell_shutdown();
    plat_shutdown();
    puts("Settings facts: Battery and Notifications skip collection, Network refreshes only while lit");
    return 0;
}

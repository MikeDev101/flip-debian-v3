/* Exercise Settings job admission through the real ARM page code. */
#include "../build/gui/flipui.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned logged(const char *command)
{
    FILE *log = fopen(getenv("FLIPUI_JOB_LOG"), "r");
    assert(log);
    unsigned count = 0;
    char line[256];
    while (fgets(line, sizeof line, log))
        if (!strncmp(line, command, strlen(command)) && line[strlen(command)] == '\n') count++;
    fclose(log);
    return count;
}

static unsigned collections(void) { return logged("flip-settings-info"); }

static void bluetooth(const char *enabled, const char *visible)
{
    char path[512];
    snprintf(path, sizeof path, "%s/flip-settings-info", getenv("FLIPUI_MOCK"));
    FILE *mock = fopen(path, "w");
    assert(mock);
    fprintf(mock, "bluetooth_enabled\t%s\nbluetooth_visible\t%s\n", enabled, visible);
    fclose(mock);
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
    for (int i = 0; i < 4; i++) key(K_DOWN);
    key(K_OK);
    assert(!strcmp(page_top()->title, "Notifications"));
    settings_tick();
    assert(collections() == 3);
    /* Bluetooth & USB: visibility and the saved devices wait for Bluetooth; the switch follows what the phone says. */
    key(K_BACK);
    for (int i = 0; i < 3; i++) key(K_UP);
    bluetooth("0", "0");
    key(K_OK);
    drain_for(200);
    assert(!strcmp(page_top()->title, "Bluetooth & USB"));
    lv_obj_t *visible = lv_group_get_obj_by_index(page_top()->group, 3), *saved = lv_group_get_obj_by_index(page_top()->group, 2);
    assert(lv_obj_has_state(visible, LV_STATE_DISABLED) && lv_obj_has_state(saved, LV_STATE_DISABLED));
    lv_obj_send_event(visible, LV_EVENT_CLICKED, NULL);
    assert(!logged("flip-bt-peers visible on"));
    for (int on = 0; on < 2; on++) {
        bluetooth("1", on ? "1" : "0");
        page_top()->on_show(page_top());
        settings_tick();
        drain_for(200);
        assert(!lv_obj_has_state(visible, LV_STATE_DISABLED) && !lv_obj_has_state(saved, LV_STATE_DISABLED));
        lv_obj_send_event(visible, LV_EVENT_CLICKED, NULL);
        lv_obj_send_event(visible, LV_EVENT_CLICKED, NULL);         /* once at a time */
        assert(logged("flip-bt-peers visible on") == 1 && logged("flip-bt-peers visible off") == (unsigned)on);
        drain_for(200);
    }
    shell_shutdown();
    plat_shutdown();
    puts("Settings facts: Battery and Notifications skip collection, Network refreshes only while lit; Bluetooth visibility follows the phone");
    return 0;
}

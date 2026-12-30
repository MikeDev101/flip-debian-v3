/* Real page stack and app entry points, with failing page allocations. */
#include "../build/gui/flipui.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static enum { NO_FAULT, PAGE_FAULT, GROUP_FAULT, ROOT_FAULT } fault;
void *__real_calloc(size_t count, size_t size);
lv_group_t *__real_lv_group_create(void);
lv_obj_t *__real_lv_obj_create(lv_obj_t *parent);
int shell_state_roles(const lv_obj_t *objects[7]);

void *__wrap_calloc(size_t count, size_t size)
{
    if (fault == PAGE_FAULT && count == 1 && size == sizeof(page_t)) {
        fault = NO_FAULT;
        return NULL;
    }
    return __real_calloc(count, size);
}

lv_group_t *__wrap_lv_group_create(void)
{
    if (fault == GROUP_FAULT) { fault = NO_FAULT; return NULL; }
    return __real_lv_group_create();
}

lv_obj_t *__wrap_lv_obj_create(lv_obj_t *parent)
{
    if (fault == ROOT_FAULT) { fault = NO_FAULT; return NULL; }
    return __real_lv_obj_create(parent);
}

static void key(int code)
{
    shell_key(code, 1);
    shell_key(code, 0);
}

int main(void)
{
    assert(getenv("FLIPUI_MOCK") && getenv("FLIPUI_FAKEFB"));
    plat_init();
    shell_init();
    if (getenv("FLIP_PAGE_PUSH_STARTUP_FAILURE")) {
        fault = PAGE_FAULT;
        apps_start();
        assert(!page_top() && plat_exit_code > 0);
        goto done;
    }
    apps_start();
    shell_key(K_LID, 0);
    page_t *home = page_top();
    assert(home && !home->title[0]);

    fault = PAGE_FAULT;
    key(K_OK);
    assert(page_top() == home && fault == NO_FAULT);
    const lv_obj_t *roles[7];
    shell_state_roles(roles);
    assert(!strcmp(lv_label_get_text(roles[4]), "Unavailable"));
    if (getenv("FLIP_PAGE_PUSH_PREVIEW")) goto done;

    fault = GROUP_FAULT;
    key(K_SOFT_LEFT);
    assert(page_top() == home && fault == NO_FAULT);
    fault = ROOT_FAULT;
    key(K_SOFT_RIGHT);
    assert(page_top() == home && fault == NO_FAULT);
    key(K_SOFT_RIGHT);
    page_t *shortcuts = page_top();
    assert(!strcmp(shortcuts->title, "Shortcuts"));
    fault = PAGE_FAULT;
    key(shortcuts->on_left ? K_SOFT_LEFT : K_OK);
    assert(page_top() == shortcuts && fault == NO_FAULT);

    page_t *top = shortcuts;
    for (unsigned n = 2; n < 16; n++) {
        top = page_push("Test page");
        assert(top);
    }
    lv_obj_t *field = page_textarea(top, top->root, "", false, false, true);
    lv_group_focus_obj(field);
    lv_textarea_set_text(field, "Preserved");
    shell_notice_show("Battery is low", "15%", NULL, 0);
    assert(!page_push("Unavailable page"));
    assert(page_top() == top && lv_group_get_focused(top->group) == field);
    assert(!strcmp(lv_textarea_get_text(field), "Preserved") && shell_notice_visible());

    page_t *call = page_push_urgent("Incoming call");
    assert(call && page_top() == call);
    page_t *alert = page_push_urgent("Emergency alert");
    assert(alert && page_top() == alert && !page_push_urgent("No more room"));
    page_pop();
    assert(page_top() == call);
    page_pop();
    assert(page_top() == top && lv_group_get_focused(top->group) == field);

done:
    lv_timer_handler();
    shell_shutdown();
    plat_shutdown();
    puts("Page admission and urgent capacity: OK");
    return 0;
}

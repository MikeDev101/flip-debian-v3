/* Real ARM keypad and Settings with an isolated configuration directory. */
#include "../build/gui/flipui.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void key(int code)
{
    shell_key(code,1);
    shell_key(code,0);
    lv_timer_handler();
}

static page_t *open_ringtones(void)
{
    settings_open();
    key(K_DOWN);key(K_DOWN);key(K_DOWN);key(K_OK);
    assert(!strcmp(page_top()->title,"Sound & vibration"));        /* Volume, then Ringtone */
    key(K_DOWN);key(K_OK);
    assert(!strcmp(page_top()->title,"Ringtone"));
    return page_top();
}

int main(void)
{
    assert(getenv("FLIPUI_MOCK") && getenv("FLIP_SETTINGS_DIR") && getenv("FLIPUI_JOB_LOG"));
    plat_init();shell_init();apps_start();shell_key(K_LID,0);
    page_t *page=open_ringtones();
    const char *preview=getenv("RINGTONE_PREVIEW");
    if(preview) {
        if(!strcmp(preview,"rotary"))key(K_SOFT_LEFT);
        if(!strcmp(preview,"kitchen")){key(K_DOWN);key(K_SOFT_LEFT);}
        if(!strcmp(preview,"off"))key(K_UP);
        if(!strcmp(preview,"failure")){
            key(K_DOWN);setenv("FLIPUI_WRITE_FAIL","1",1);key(K_OK);
        }
        while(plat_exit_code<0) {
            uint32_t wait=lv_timer_handler();
            plat_poll(wait>50 ? 50 : (int)wait);
        }
        lv_timer_handler();
        shell_shutdown();plat_shutdown();
        return 0;
    }
    assert(settings_read_int("call_sound",-1)==-1);
    assert(!strcmp(page->sk_left,"Play") && !strcmp(page->sk_mid,"Select") && !strcmp(page->sk_right,"Back"));
    key(K_SOFT_LEFT);
    assert(apps_sound_preview_active(page) && !strcmp(page->sk_left,"Stop"));
    key(K_DOWN);
    assert(!apps_sound_preview_active(page) && !strcmp(page->sk_left,"Play"));
    key(K_SOFT_LEFT);
    assert(apps_sound_preview_active(page));
    key(K_SOFT_LEFT);
    assert(!apps_sound_preview_active(page));
    key(K_OK);
    assert(settings_read_int("call_sound",-1)==2);
    assert(!strcmp(page_top()->title,"Sound & vibration"));
    key(K_OK);
    assert(!strcmp(page_top()->title,"Ringtone"));
    page=page_top();
    assert(lv_group_get_focused(page->group)==lv_group_get_obj_by_index(page->group,2));
    key(K_UP);key(K_UP);
    assert(!page->sk_left[0]);
    key(K_SOFT_LEFT);
    assert(!apps_sound_preview_active(page));
    setenv("FLIPUI_WRITE_FAIL","1",1);
    key(K_OK);
    assert(page_top()==page && settings_read_int("call_sound",-1)==2);
    unsetenv("FLIPUI_WRITE_FAIL");
    key(K_OK);
    assert(settings_read_int("call_sound",-1)==0);
    key(K_OK);
    page=page_top();
    assert(!strcmp(page->title,"Ringtone") && !page->sk_left[0]);
    key(K_DOWN);key(K_SOFT_LEFT);
    assert(apps_sound_preview_active(page));
    key(K_BACK);
    assert(!apps_sound_preview_active(page) && settings_read_int("call_sound",-1)==0);
    assert(!strcmp(page_top()->title,"Sound & vibration"));
    FILE *trace=fopen(getenv("FLIPUI_JOB_LOG"),"r");
    assert(trace);
    char line[256]; unsigned rotary=0,kitchen=0;
    while(fgets(line,sizeof line,trace)) {
        if(!strcmp(line,"flip-audio-native preview /usr/share/flip/ringtones/1.wav\n"))rotary++;
        if(!strcmp(line,"flip-audio-native preview /usr/share/flip/ringtones/2.wav\n"))kitchen++;
    }
    fclose(trace);
    assert(rotary==2 && kitchen==1);
    shell_shutdown();plat_shutdown();
    puts("Ringtone: real keypad, preview cancellation, saved selection, Off and failed write: OK");
    return 0;
}

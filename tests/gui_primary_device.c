/* All actions are isolated by mock commands, private contacts and fake FBs. */
#define time fixture_wall_time
#include "../build/gui/apps.c"
#include "../build/gui/media.c"
#undef time
#include <assert.h>
static time_t fixture_wall=1794879000;
time_t fixture_wall_time(time_t *result) {if(result)*result=fixture_wall;return fixture_wall;}
static void settle(void) {for(unsigned i=0;i<15;i++){lv_timer_handler();plat_poll(20);}}
static void press(int key) {shell_key(key,1);shell_key(key,0);settle();}
static char attached[512];
static void selected(const char *path,void *user) {(void)user;snprintf(attached,sizeof attached,"%s",path);}
int main(void)
{
    assert(getenv("FLIPUI_FAKEFB") && getenv("FLIPUI_MOCK") && getenv("FLIP_CONTACTS"));
    plat_init();shell_init();apps_start();shell_key(K_LID,0);settle();
    update_call(4,"+15550100100", NULL);assert(!strcmp(call_page->sk_mid,"Answer") && !strcmp(call_page->sk_right,"Silence"));
    assert(!lv_label_get_text(call_state_label)[0]);
    press(K_SOFT_RIGHT);assert(ring_silenced && call_state==4);
    shell_key(K_OK,1);assert(call_pending==2);shell_key(K_OK,0);settle();
    update_call(0,"+15550100100", NULL);assert(!strcmp(call_page->title,"Call") && !strcmp(call_page->sk_mid,"Speaker"));
    apps_tick();settle();lv_area_t before,after;lv_obj_get_coords(call_number_label,&before);
    press(K_SOFT_LEFT);assert(!strcmp(page_top()->title,"Options"));press(K_OK);assert(page_top()==call_page && call_muted);apps_tick();settle();lv_obj_get_coords(call_number_label,&after);assert(before.y1==after.y1);
    press(K_OK);assert(call_speaker);apps_tick();settle();lv_obj_get_coords(call_number_label,&after);assert(before.y1==after.y1);
    assert(!strchr(lv_label_get_text(call_state_label),'\n') && strstr(lv_label_get_text(call_state_label),"Speaker"));
    fixture_wall+=500000000;apps_tick();assert(!strncmp(lv_label_get_text(call_state_label),"0:",2));
    fixture_wall-=1000000000;apps_tick();assert(!strncmp(lv_label_get_text(call_state_label),"0:",2));
    call_finished();page_t *ended=call_page;
    long long close_deadline=plat_now_ms()+3200;
    while(plat_now_ms()<close_deadline){plat_poll(20);lv_timer_handler();}
    apps_tick();assert(page_top()!=ended);press(K_POWER);open_shortcuts(page_top());
    if(!shortcut_mask()){assert(!strcmp(page_top()->sk_mid,"Add"));press(K_OK);assert(!strcmp(page_top()->title,"Add shortcuts"));}
    press(K_POWER);
    contacts_open();settle();assert(!strcmp(page_top()->sk_left,"Options") && !strcmp(page_top()->sk_right,"Back"));
    /* a contact's Options: Send message, Share, Edit, Set ringtone, Route to voicemail, Delete */
    press(K_OK);press(K_SOFT_LEFT);press(K_DOWN);press(K_DOWN);press(K_OK);assert(!strcmp(page_top()->sk_mid,"Save"));
    press(K_OK);assert(!strcmp(page_top()->title,"Contact"));
    press(K_SOFT_LEFT);press(K_DOWN);press(K_DOWN);press(K_DOWN);press(K_DOWN);press(K_DOWN);press(K_OK);page_t *confirm=page_top();
    assert(!strcmp(confirm->title,"Delete contact?") && !strcmp(confirm->sk_mid,"") && !strcmp(confirm->sk_right,"Cancel"));
    press(K_OK);assert(page_top()==confirm);press(K_SOFT_RIGHT);press(K_POWER);
    apps_open_sound();assert(!strcmp(page_top()->sk_mid,"Test") && !page_top()->sk_left[0]);press(K_OK);settle();press(K_POWER);
    page_t *under_recorder=page_top();
    media_voice(selected,NULL);
    press(K_BACK);
    assert(page_top()==under_recorder);
    for (unsigned phase=0;phase<3;phase++) {
        media_voice(selected,NULL);
        page_t *recorder=page_top();
        struct media *note=recorder->ctx;
        note->recording=phase==0;
        note->saving=phase==1;
        note->ready=phase==2;
        press(phase==1 ? K_SOFT_RIGHT : K_BACK);
        page_t *discard=page_top();
        assert(discard!=recorder && !strcmp(discard->sk_left,"Discard"));
        assert(!discard->sk_mid[0] && !strcmp(discard->sk_right,"Cancel"));
        press(K_OK);
        assert(page_top()==discard);
        press(K_SOFT_RIGHT);
        assert(page_top()==recorder);
        assert(note->recording==(phase==0) && note->saving==(phase==1) && note->ready==(phase==2));
        press(K_BACK);
        press(K_SOFT_LEFT);
        assert(page_top()==under_recorder && !attached[0]);
    }
    media_voice(selected,NULL);struct media *recording=page_top()->ctx;
    snprintf(recording->record_path,sizeof recording->record_path,"/run/synthetic-voice.m4a");recording->ready=true;
    page_set_softkeys(recording->page,"Options","Attach","Back");press(K_SOFT_LEFT);assert(!strcmp(page_top()->title,"Options"));press(K_BACK);
    press(K_OK);assert(!strcmp(attached,"/run/synthetic-voice.m4a"));
    /* Failed persistence cannot leave selectors/sliders displaying an unapplied value. */
    press(K_POWER);setenv("FLIPUI_WRITE_FAIL","1",1);apps_open_display();settle();page_t *display=page_top();
    lv_obj_t *brightness=lv_group_get_obj_by_index(display->group,0);int original=lv_slider_get_value(brightness);
    lv_slider_set_value(brightness,original==255?254:original+1,LV_ANIM_OFF);lv_obj_send_event(brightness,LV_EVENT_VALUE_CHANGED,NULL);
    assert(lv_slider_get_value(brightness)==original);
    lv_obj_t *timeout=lv_group_get_obj_by_index(display->group,1);unsigned selected_timeout=lv_dropdown_get_selected(timeout);
    lv_dropdown_set_selected(timeout,(selected_timeout+1)%6);lv_obj_send_event(timeout,LV_EVENT_VALUE_CHANGED,NULL);
    assert(lv_dropdown_get_selected(timeout)==selected_timeout);
    lv_obj_t *appearance=lv_group_get_obj_by_index(display->group,2);bool dark=shell_dark_mode();
    lv_dropdown_set_selected(appearance,dark?0:1);lv_obj_send_event(appearance,LV_EVENT_VALUE_CHANGED,NULL);
    assert(shell_dark_mode()==dark && lv_dropdown_get_selected(appearance)==(dark?1u:0u));press(K_POWER);
    settings_open_time();lv_obj_t *format=lv_group_get_obj_by_index(page_top()->group,5);bool format24=shell_24_hour_time();
    lv_obj_send_event(format,LV_EVENT_CLICKED,NULL);
    assert(shell_24_hour_time()==format24 && lv_obj_has_state(lv_obj_get_child(format,-1),LV_STATE_CHECKED)==format24);press(K_POWER);
    apps_open_sound();lv_obj_t *volume=lv_group_get_obj_by_index(page_top()->group,0);original=lv_slider_get_value(volume);
    lv_slider_set_value(volume,original==100?99:original+1,LV_ANIM_OFF);lv_obj_send_event(volume,LV_EVENT_VALUE_CHANGED,NULL);
    assert(lv_slider_get_value(volume)==original && !volume_pending);unsetenv("FLIPUI_WRITE_FAIL");
    shell_shutdown();plat_shutdown();puts("Incoming/active calls, contact save/cancel, Wi-Fi connect, sound and voice-note primary actions: OK");return 0;
}

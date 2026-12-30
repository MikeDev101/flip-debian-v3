/* Volume keys and the Sound slider (build/gui/apps.c, real LVGL and shell): stock's fifteen media steps, the seven
 * levels of the stock call volume during a voice call, one stored value, and a screen that never shows a level
 * the audio service did not take. Settings and the audio command are stand-ins inside this file: nothing of
 * the host is read or written.   tools/ui-volume-test.sh builds and runs it; CAMERA-style preview with VOLUME_PREVIEW. */
#define _GNU_SOURCE
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#define shell_toast volume_test_toast
#define shell_toast_outcome volume_test_toast
#define job_run_argv volume_test_job
#define job_run volume_test_shell
#define settings_read_int volume_test_read
#define settings_write_int volume_test_write
#define page_volume_panel volume_test_panel
#include "../build/gui/apps.c"
#undef shell_toast
#undef shell_toast_outcome
#undef page_volume_panel
#include <assert.h>

static int stored=70,mode=2;static bool stored_exists=true,mode_exists,write_fails,preview;
static unsigned writes;
int volume_test_read(const char *name,int fallback)
{
    if(!strcmp(name,"volume"))return stored_exists?stored:fallback;
    if(!strcmp(name,"ringer_mode"))return mode_exists?mode:fallback;
    if(!strcmp(name,"call_vibration") || !strcmp(name,"message_vibration"))return 0;
    return fallback;
}
bool volume_test_write(const char *name,int value)
{
    bool ringer=!strcmp(name,"ringer_mode");
    assert(ringer || !strcmp(name,"volume"));writes++;
    if(write_fails)return false;
    if(ringer){mode=value;mode_exists=true;return true;}
    stored=value;stored_exists=true;return true;
}
static char toasts[96][32];static unsigned toast_count;
void shell_toast(const char *text);
void volume_test_toast(const char *text)
{
    assert(toast_count<96);snprintf(toasts[toast_count++],sizeof toasts[0],"%s",text);
    if(preview)shell_toast(text);
}
static char panels[8][40];static unsigned panel_count;   /* the newest eight */
void page_volume_panel(const char *title,int level,int levels,const lv_image_dsc_t *mode_mark,const char *mode);
void volume_test_panel(const char *title,int level,int levels,const lv_image_dsc_t *mode_mark,const char *mode)
{
    assert(!mode==!mode_mark);assert(levels>=1 && level>=0 && level<=levels);
    char *line=panels[panel_count++%8];
    if(mode)snprintf(line,sizeof panels[0],"%s",mode);
    else snprintf(line,sizeof panels[0],"%s %d / %d",title,level,levels);
    page_volume_panel(title,level,levels,mode_mark,mode);
}
static char sent[96][8];static unsigned jobs;static job_cb waiting;
static unsigned tests_started;
static job_cb preview_done;
static void *preview_page;
void volume_test_job(const char *const argv[],job_cb cb,void *user,bool finish_on_home)
{
    if(!strcmp(argv[0],"flip-audio-native") && argv[1] && !strcmp(argv[1],"preview")) {
        /* the chosen ringtone (call_sound), or the built-in tone (no path) when it is Off */
        assert(!call_active && !finish_on_home && (!argv[2] || (!strncmp(argv[2],"/usr/share/flip/ringtones/",26) && !argv[3])));
        tests_started++;
        preview_done=cb;preview_page=user;
        return;
    }
    if(strcmp(argv[0],"flip-audio-native") || !argv[1] || strcmp(argv[1],"volume"))return;   /* other jobs of the app: not run here */
    assert(argv[2] && !argv[3] && !waiting && jobs<96 && finish_on_home);
    snprintf(sent[jobs++],sizeof sent[0],"%s",argv[2]);waiting=cb;
}
void volume_test_shell(const char *command,job_cb cb,void *user)
{
    (void)command;(void)cb;(void)user;
    assert(strcmp(command,"flip-audio speaker && flip-audio test"));
}
static void preview_answer(int status,const char *output)
{
    assert(preview_done);
    job_cb cb=preview_done;
    preview_done=NULL;
    cb(status,output,preview_page);
}
static void answer(int status) {assert(waiting);job_cb cb=waiting;waiting=NULL;cb(status,"",NULL);}
#define TOAST(text) do {if(!toast_count || strcmp(toasts[toast_count-1],text)){fprintf(stderr,"%s:%d: last toast \"%s\", expected \"%s\"\n",__FILE__,__LINE__,toast_count?toasts[toast_count-1]:"",text);abort();}} while(0)
#define PANEL(text) do {if(!panel_count || strcmp(panels[(panel_count-1)%8],text)){fprintf(stderr,"%s:%d: last panel \"%s\", expected \"%s\"\n",__FILE__,__LINE__,panel_count?panels[(panel_count-1)%8]:"",text);abort();}} while(0)
static void settle(long long ms) {for(long long end=plat_now_ms()+ms;plat_now_ms()<end;){lv_timer_handler();plat_poll(5);}}
#define SENT(text) do {if(!jobs || strcmp(sent[jobs-1],text)){fprintf(stderr,"%s:%d: last sent \"%s\", expected \"%s\"\n",__FILE__,__LINE__,jobs?sent[jobs-1]:"",text);abort();}} while(0)
static void call(int state) {char line[64];if(state<0)snprintf(line,sizeof line,"+FLIPCALL: idle");else snprintf(line,sizeof line,"+FLIPCALL: %d,0,1,\"+15550100100\"",state);call_event(line);}
static const char *label(void) {return lv_label_get_text(volume_label);}
static void slide(int value) {lv_slider_set_value(volume_slider,value,LV_ANIM_OFF);lv_obj_send_event(volume_slider,LV_EVENT_VALUE_CHANGED,NULL);}

int main(void)
{
    assert(getenv("FLIPUI_FAKEFB") || getenv("FLIPUI_MOCK"));
    const char *state=getenv("VOLUME_PREVIEW");preview=state!=NULL;
    plat_init();shell_init();apps_start();shell_key(K_LID,0);
    for(long long end=plat_now_ms()+300;plat_now_ms()<end;){lv_timer_handler();plat_poll(5);}
    if(preview) {
        stored=60;
        if(!strcmp(state,"sound-call")){call(0);apps_open_sound();}
        else if(!strcmp(state,"sound-invalid-call")){stored=250;call(0);apps_open_sound();}
        else if(!strcmp(state,"key-call")){call(0);apps_volume_key(K_VOLUP);}
        else if(!strcmp(state,"key-alert"))apps_volume_key(K_VOLUP);
        else if(!strcmp(state,"sound-media"))apps_open_sound();
        else if(!strcmp(state,"sound-invalid-media")){stored=250;apps_open_sound();}
        else if(!strcmp(state,"sound-preview") || !strcmp(state,"sound-muted")) {
            apps_open_sound();sound_key(sound_page,K_OK);
            if(!strcmp(state,"sound-muted")) {
                stored=0;preview_answer(2,"SKIPPED volume muted\n");
            }
        }
        else assert(!"state");
        while(plat_exit_code<0){lv_timer_handler();plat_poll(10);}
        lv_timer_handler();shell_shutdown();plat_shutdown();return 0;
    }

    /* The very first change is refused: back to the value the service started with. */
    apps_volume_key(K_VOLUP);assert(stored==80);SENT("80");answer(1);TOAST("Audio unavailable");assert(stored==70);

    /* Media: stock's fifteen steps (0..15, one per press, the step shown), limits; the service is told each value. */
    apps_volume_key(K_VOLUP);assert(stored==80);PANEL("Alert sounds 12 / 15");SENT("80");answer(0);
    apps_volume_key(K_VOLDOWN);assert(stored==73);PANEL("Alert sounds 11 / 15");SENT("73");answer(0);
    stored=98;apps_volume_key(K_VOLUP);assert(stored==100);PANEL("Alert sounds 15 / 15");answer(0);
    apps_volume_key(K_VOLUP);assert(stored==100);PANEL("Alert sounds 15 / 15");answer(0);
    stored=13;apps_volume_key(K_VOLDOWN);assert(stored==7);PANEL("Alert sounds 1 / 15");answer(0);
    apps_volume_key(K_VOLDOWN);assert(stored==0 && !mode_exists);PANEL("Alert sounds 0 / 15");answer(0);   /* the lowest level is still Normal */
    stored_exists=false;apps_volume_key(K_VOLUP);assert(stored==80);PANEL("Alert sounds 12 / 15");answer(0);   /* never set: 70, step 11 */
    /* Every media step is one press from its neighbours, and each of the sixteen positions is stable. */
    for(int position=0;position<=VOLUME_MEDIA_STEPS;position++) {
        assert(volume_position(volume_of_position(position))==position);
        stored=volume_of_position(position);apps_volume_key(K_VOLUP);answer(0);
        assert(volume_position(stored)==(position<VOLUME_MEDIA_STEPS?position+1:position));
        stored=volume_of_position(position);apps_volume_key(K_VOLDOWN);
        if(position){answer(0);assert(volume_position(stored)==position-1 && !mode_exists);}
        else {assert(!waiting && stored==0 && mode==1);mode_exists=false;mode=2;}   /* below the lowest level: Vibrate, the volume untouched */
    }
    assert(volume_of_position(0)==0 && volume_of_position(VOLUME_MEDIA_STEPS)==100);
    for(int value=1;value<=100;value++)assert(volume_position(value)>=volume_position(value-1));

    /* The ringer modes below the lowest level (docs/ui/sound-profile.md): Vibrate, Silent, and back through Vibrate to
     * level 1; stock's numbers are stored; the audio service is told nothing until a level is set again. */
    stored=0;unsigned sent_before=jobs;
    apps_volume_key(K_VOLDOWN);assert(mode==1 && stored==0 && jobs==sent_before);PANEL("Vibrate");
    apps_volume_key(K_VOLDOWN);assert(mode==0 && jobs==sent_before);PANEL("Silent");
    unsigned said=panel_count;apps_volume_key(K_VOLDOWN);assert(mode==0 && panel_count>said && jobs==sent_before);PANEL("Silent");   /* nothing below */
    write_fails=true;said=toast_count;apps_volume_key(K_VOLUP);assert(mode==0 && toast_count==said);PANEL("Silent");write_fails=false;   /* not saved: not claimed */
    apps_volume_key(K_VOLUP);assert(mode==1 && stored==0 && jobs==sent_before);PANEL("Vibrate");
    apps_volume_key(K_VOLUP);assert(mode==2 && stored==7);PANEL("Alert sounds 1 / 15");SENT("7");answer(0);
    /* A stored value below the first step shows as the lowest level and goes to Vibrate from there, kept as it is. */
    stored=3;apps_volume_key(K_VOLDOWN);assert(mode==1 && stored==3);PANEL("Vibrate");
    /* A call in Vibrate: the keys are the call volume's, the level is shown, the mode stays; so does a level set
     * meanwhile when Up leaves the mode afterwards. */
    call(0);apps_volume_key(K_VOLUP);assert(mode==1 && stored==17);PANEL("Call 2 / 7");answer(0);
    apps_volume_key(K_VOLDOWN);assert(mode==1 && stored==0);PANEL("Call 1 / 7");answer(0);
    apps_volume_key(K_VOLDOWN);assert(mode==1 && stored==0);PANEL("Call 1 / 7");answer(0);    /* the lowest call level: no mode below it */
    apps_volume_key(K_VOLUP);apps_volume_key(K_VOLUP);answer(0);answer(0);assert(stored==33);
    call(-1);if(call_page){assert(page_top()==call_page);page_pop();}
    apps_volume_key(K_VOLUP);assert(mode==2 && stored==33);PANEL("Alert sounds 5 / 15");answer(0);
    /* The Sound page shows the mode in the level's place and steps it with Left and Right. */
    stored=0;mode=1;apps_open_sound();assert(!strcmp(label(),"Vibrate") && lv_slider_get_value(volume_slider)==0);
    assert(sound_key(page_top(),K_LEFT) && mode==0 && !strcmp(label(),"Silent"));
    assert(sound_key(page_top(),K_LEFT) && mode==0 && !strcmp(label(),"Silent"));
    call(0);assert(!strcmp(label(),"1 / 7"));call(-1);                    /* a call shows its level, then the mode again */
    while(page_top()!=sound_page)page_pop();
    assert(!strcmp(label(),"Silent"));
    assert(sound_key(sound_page,K_RIGHT) && mode==1 && !strcmp(label(),"Vibrate"));
    assert(sound_key(sound_page,K_RIGHT) && mode==2 && stored==7 && !strcmp(label(),"1 / 15"));SENT("7");answer(0);
    assert(sound_key(sound_page,K_RIGHT) && stored==13 && !strcmp(label(),"2 / 15"));answer(0);
    assert(sound_key(sound_page,K_LEFT) && sound_key(sound_page,K_LEFT) && stored==0 && mode==2 && !strcmp(label(),"0 / 15"));answer(0);answer(0);
    page_pop();mode_exists=false;mode=2;

    /* A call: every press is one real step, shown as a step; the stored value is the same single setting. */
    stored=57;call(2);                                    /* dialing: the speech route is already open; 57 is level 4 */
    static const struct {int key,value;const char *panel;} presses[]={
        {K_VOLUP,67,"Call 5 / 7"},{K_VOLUP,83,"Call 6 / 7"},{K_VOLUP,100,"Call 7 / 7"},{K_VOLUP,100,"Call 7 / 7"},
        {K_VOLDOWN,83,"Call 6 / 7"},{K_VOLDOWN,67,"Call 5 / 7"},{K_VOLDOWN,50,"Call 4 / 7"},{K_VOLDOWN,33,"Call 3 / 7"},
        {K_VOLDOWN,17,"Call 2 / 7"},{K_VOLDOWN,0,"Call 1 / 7"},{K_VOLDOWN,0,"Call 1 / 7"},{K_VOLUP,17,"Call 2 / 7"}};
    for(unsigned i=0;i<sizeof presses/sizeof presses[0];i++) {
        unsigned before=jobs;apps_volume_key(presses[i].key);
        assert(stored==presses[i].value);PANEL(presses[i].panel);
        char value[8];snprintf(value,sizeof value,"%d",presses[i].value);
        assert(jobs==before+1);SENT(value);answer(0);
        /* The level the audio service derives from what was sent (its call_level: floor) is the level that was shown,
         * and the analog index the stock library derives from it stays inside its table (1..6). */
        int level=presses[i].value*7/100+1,shown=0;if(level>7)level=7;
        assert(sscanf(presses[i].panel,"Call %d",&shown)==1 && shown==level);
        int analog=(int)((float)presses[i].value/100.0f*5.0f)+1;assert(analog>=1 && analog<=6);
    }
    call(0);stored=59;apps_volume_key(K_VOLUP);assert(stored==83);PANEL("Call 6 / 7");answer(0);   /* 59 is level 5 */
    stored=59;apps_volume_key(K_VOLDOWN);assert(stored==50);PANEL("Call 4 / 7");answer(0);
    stored=10;apps_volume_key(K_VOLDOWN);assert(stored==0);PANEL("Call 1 / 7");answer(0);          /* a low setting is the lowest level */
    for(int step=1;step<=7;step++)assert(volume_step(volume_of_step(step))==step);                    /* the seven positions are stable */
    for(int value=0;value<=100;value++)assert(volume_step(value)>=1 && volume_step(value)<=7 && (!value || volume_step(value)>=volume_step(value-1)));
    assert(volume_step(10)==1 && volume_step(14)==1 && volume_step(15)==2 && volume_step(100)==7);
    /* Nothing stored yet: a call is at the stock default 4, media at 70 %; the first press starts from there. */
    stored_exists=false;apps_volume_key(K_VOLUP);assert(stored_exists && stored==67);PANEL("Call 5 / 7");answer(0);
    stored_exists=false;apps_volume_key(K_VOLDOWN);assert(stored==33);PANEL("Call 3 / 7");answer(0);
    /* Ringing: the keys silence the ring and leave the volume alone. */
    call(-1);call(4);unsigned before=jobs,told=toast_count,shown=panel_count;stored=60;apps_volume_key(K_VOLUP);
    assert(stored==60 && jobs==before && toast_count==told && panel_count==shown);
    apps_open_sound();assert(lv_slider_get_max_value(volume_slider)==15 && !strcmp(label(),"9 / 15"));page_pop();   /* no speech yet: media steps */
    call(-1);apps_volume_key(K_VOLUP);assert(stored==67);PANEL("Alert sounds 10 / 15");answer(0);   /* after the call: media again */
    if(call_page){assert(page_top()==call_page);page_pop();}   /* the ended call's page (the shell closes it after 3 s) */

    /* The Sound page: fifteen media steps, seven positions in a call, switching while it is open. */
    assert(page_volume_panel_shown());settle(3200);assert(!page_volume_panel_shown());   /* gone 3 s after the last change */
    stored=60;apps_open_sound();page_t *sound=page_top();
    assert(volume_slider && lv_slider_get_min_value(volume_slider)==0 && lv_slider_get_max_value(volume_slider)==15);
    assert(lv_slider_get_value(volume_slider)==9 && !strcmp(label(),"9 / 15"));
    slide(10);assert(stored==67 && !strcmp(label(),"10 / 15"));SENT("67");answer(0);
    apps_volume_key(K_VOLUP);assert(lv_slider_get_value(volume_slider)==11 && !strcmp(label(),"11 / 15") && stored==73);answer(0);   /* keys move the open slider */
    assert(!page_volume_panel_shown());                   /* the page shows the level itself: no panel over it */
    call(0);                                              /* a call starts under the open page */
    assert(lv_slider_get_min_value(volume_slider)==1 && lv_slider_get_max_value(volume_slider)==7);
    assert(lv_slider_get_value(volume_slider)==6 && !strcmp(label(),"6 / 7") && stored==73);   /* shown, not rewritten */
    assert(page_top()==call_page && volume_slider);       /* the call screen covers it; it is still the same page */
    slide(6);assert(stored==83 && !strcmp(label(),"6 / 7"));SENT("83");answer(0);
    slide(1);assert(stored==0 && !strcmp(label(),"1 / 7"));SENT("0");answer(0);
    apps_volume_key(K_VOLUP);assert(stored==17 && lv_slider_get_value(volume_slider)==2 && !strcmp(label(),"2 / 7"));answer(0);
    assert(page_volume_panel_shown());PANEL("Call 2 / 7");   /* over the call screen the key opens the panel */
    call(-1);                                             /* the call ends under the open page */
    PANEL("Alert sounds 3 / 15");                         /* the panel still up follows the scale */
    assert(lv_slider_get_max_value(volume_slider)==15 && lv_slider_get_value(volume_slider)==3 && !strcmp(label(),"3 / 15"));
    /* The page with nothing stored: 70 (media step 11), level 4 as soon as a call is up, nothing written by looking. */
    stored=250;writes=0;volume_show();assert(lv_slider_get_value(volume_slider)==11 && !strcmp(label(),"11 / 15"));
    call(0);assert(lv_slider_get_value(volume_slider)==4 && !strcmp(label(),"4 / 7") && stored==250 && !writes);
    call(-1);
    stored_exists=false;volume_show();assert(lv_slider_get_value(volume_slider)==11 && !strcmp(label(),"11 / 15"));
    call(0);assert(!sound->sk_mid[0]);sound_key(sound,K_OK);assert(!tests_started);assert(lv_slider_get_value(volume_slider)==4 && !strcmp(label(),"4 / 7") && !writes && !stored_exists);
    call(-1);
    while(page_top()!=sound)page_pop();
    assert(!strcmp(sound->sk_mid,"Test"));
    unsigned toasts_before=toast_count;
    sound_key(sound,K_OK);
    assert(tests_started==1 && !strcmp(sound->sk_mid,"Stop"));
    apps_sound_preview_play(sound,NULL,sound_test_changed);assert(tests_started==1);
    preview_answer(0,"OK\n");
    assert(toast_count==toasts_before && !strcmp(sound->sk_mid,"Test"));
    sound_key(sound,K_OK);preview_answer(2,"SKIPPED audio busy\n");TOAST("Audio busy");
    sound_key(sound,K_OK);preview_answer(2,"SKIPPED volume muted\n");TOAST("Volume muted");
    sound_key(sound,K_OK);preview_answer(1,"ERROR playback failed\n");TOAST("Audio unavailable");
    toasts_before=toast_count;
    sound_key(sound,K_OK);
    sound_key(sound,K_OK);  /* The visible Stop key cancels, rather than starting another test. */
    preview_answer(1,"ERROR playback cancelled\n");
    assert(toast_count==toasts_before && !strcmp(sound->sk_mid,"Test"));
    assert(!strcmp(label(),"11 / 15") && !writes);stored_exists=true;stored=17;volume_show();

    /* A call that could not be placed: the scale goes back with it. */
    call_active=true;call_state=2;volume_show();assert(lv_slider_get_max_value(volume_slider)==7);
    call_pending=1;call_action_done(1,"",(void*)call_generation);
    assert(volume_slider && lv_slider_get_max_value(volume_slider)==15 && !strcmp(label(),"3 / 15"));
    while(page_top()!=sound)page_pop();

    /* Presses faster than the service: one job at a time, the last value wins, nothing is skipped silently. */
    before=jobs;slide(4);slide(6);slide(8);assert(jobs==before+1 && stored==53);SENT("27");
    answer(0);assert(jobs==before+2);SENT("53");answer(0);assert(jobs==before+2 && !waiting);

    /* The service refuses: the stored value and the screen go back to what it last took. */
    slide(13);assert(stored==87);SENT("87");answer(1);TOAST("Audio unavailable");
    assert(stored==53 && lv_slider_get_value(volume_slider)==8 && !strcmp(label(),"8 / 15"));
    slide(11);SENT("73");slide(12);answer(1);            /* a change queued behind a refused one is dropped with it */
    assert(stored==53 && !waiting && lv_slider_get_value(volume_slider)==8);
    call(0);before=jobs;apps_volume_key(K_VOLUP);assert(stored==67);PANEL("Call 5 / 7");answer(1);TOAST("Audio unavailable");
    assert(stored==53 && lv_slider_get_value(volume_slider)==4 && !strcmp(label(),"4 / 7"));PANEL("Call 4 / 7");call(-1);

    /* The setting cannot be saved: nothing is sent, nothing is claimed. */
    write_fails=true;before=jobs;told=toast_count;slide(2);
    assert(stored==53 && jobs==before && lv_slider_get_value(volume_slider)==8 && !strcmp(label(),"8 / 15"));
    apps_volume_key(K_VOLUP);assert(stored==53 && jobs==before && toast_count==told);PANEL("Alert sounds 8 / 15");write_fails=false;

    /* Leaving the page: nothing dangling; keys and calls still work. */
    while(page_top()!=sound)page_pop();
    page_pop();assert(!volume_slider && !volume_label);
    call(0);apps_volume_key(K_VOLUP);assert(stored==67);answer(0);call(-1);apps_volume_key(K_VOLDOWN);assert(stored==60);answer(0);
    shell_shutdown();plat_shutdown();
    puts("Volume: fifteen stock media steps, seven call levels on keys and slider, the keys' panel (name, level, modes, 3 s), open page follows calls, coalescing, refused and unsaved changes: OK");return 0;
}

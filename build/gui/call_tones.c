/* The call page owns keypad input. The modem owns the lifetime of each
 * started tone, with a handle and an independent release deadline. */
#include "flipui.h"
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { IDLE, STARTING, PLAYING, STOPPING };
struct tone_key {
    int key;
    unsigned index;
    unsigned generation;    /* the call-ownership generation the key was pressed in */
    char digit;
    bool released;
    bool remote;            /* asked for by a headset or a car: a tone of REMOTE_MS */
};
enum { REMOTE_MS = 150 };
static struct tone_key queue[16];
static unsigned count, phase, active_index, handle;
/* Advances on every change of the selected call, idle included, so a late result of an earlier call is never
 * taken for the current one even when the new call reuses the same CLCC slot (3 -> idle -> 3, 3 -> 4 -> 3). */
static unsigned generation;
static lv_obj_t *digit_label;
static bool visible;
static char digits[17];
static void pump(void);
static int local_key;       /* the key whose tone the person hears, from its press to its release; 0: none */

/* The person's own copy of the tone, while the key is held (stock Telecom DtmfLocalTonePlayer, under "Dial pad
 * tones"): the modem sends it to the far end only. */
static void local_tone(int key,char digit)
{
    if (key) {
        if (key_tone(digit)) local_key=key;
    } else if (local_key) {
        local_key=0;
        plat_audio_control("key off\n");
    }
}

static void draw_digits(void)
{
    if (!digit_label) return;
    lv_label_set_text(digit_label,digits);
    if (digits[0]) lv_obj_remove_flag(digit_label,LV_OBJ_FLAG_HIDDEN);
    else lv_obj_add_flag(digit_label,LV_OBJ_FLAG_HIDDEN);
}

/* The in-flight item (queue[0]) is finished: the next key may start. */
static void settle(void)
{
    phase=IDLE;handle=0;
    if (count) memmove(queue,queue+1,--count*sizeof queue[0]);
    pump();
}

/* Delivery of the in-flight item is refused or unconfirmed (any adapter error, "tone ended" included: after an
 * adapter restart it does not prove delivery). For the current call nothing after it may be sent (an IVR must
 * never receive 1-3 for 1-2-3): the rest is dropped and the person is told. A late result of an earlier call
 * concerns only that item: the current call's keys are neither dropped nor blamed. */
static void failed(void)
{
    if (!count || queue[0].generation!=generation) {settle();return;}
    count=phase=handle=0;
    if (visible && active_index) shell_toast("Tone not confirmed");
}

static unsigned response_handle(const char *output)
{
    const char prefix[]="+FLIPDTMF: ";
    if (strncmp(output,prefix,sizeof prefix-1)) return 0;
    output+=sizeof prefix-1;
    if (*output<'1' || *output>'9') return 0;
    char *end;
    unsigned long result=strtoul(output,&end,10);
    return result<=INT_MAX && *end=='\n' ? (unsigned)result:0;
}

static lv_timer_t *remote_timer;
static void remote_release(lv_timer_t *timer)
{
    (void)timer;remote_timer=NULL;
    if (count && queue[0].remote) queue[0].released=true;
    pump();
}
static void started(int status,const char *output,void *user)
{
    (void)user;
    handle=status?0:response_handle(output);
    if (!handle) {failed();return;}
    phase=PLAYING;
    if (queue[0].remote && !queue[0].released) timer_once(&remote_timer,REMOTE_MS,remote_release,NULL);
    pump();
}

static void stopped(int status,const char *output,void *user)
{
    (void)output;(void)user;
    if (status) {failed();return;}
    settle();
}

static void pump(void)
{
    if (!count) return;
    const char *argv[]={"flip-modemd","-c-",NULL};
    char command[64];
    int length;
    if (phase==PLAYING && queue[0].released) {
        phase=STOPPING;
        length=snprintf(command,sizeof command,"AT+FLIPDTMFSTOP=%u\n",handle);
        job_run_argv_input(argv,command,(size_t)length,stopped,NULL,true);
    } else if (phase==IDLE) {
        if ((!visible && !queue[0].remote) || !active_index || queue[0].generation!=generation) {count=0;return;}
        phase=STARTING;
        length=snprintf(command,sizeof command,"AT+FLIPDTMFSTART=%u,%c\n",queue[0].index,queue[0].digit);
        job_run_argv_input(argv,command,(size_t)length,started,NULL,true);
    }
}

void call_tones_interrupt(void)
{
    local_tone(0,0);
    if (phase==IDLE) count=0;
    else {
        /* Retain the owner's in-flight item. EVEN if release beat its start
         * reply, it must still receive a matching stop when the handle arrives. */
        count=1;
        queue[0].released=true;
    }
    pump();
}

void call_tones_index(unsigned index)
{
    if (active_index==index) return;
    active_index=index;
    generation++;
    digits[0]=0;
    call_tones_interrupt();
    draw_digits();
}

void call_tones_visible(bool show)
{
    visible=show;
    if (!show) call_tones_interrupt();
}

void call_tones_label(lv_obj_t *label)
{
    digit_label=label;
    if (label) lv_obj_set_width(label,LV_SIZE_CONTENT);
    call_tones_visible(label!=NULL);
    if (!label) digits[0]=0;
    draw_digits();
}

static void add(struct tone_key key)
{
    key.index=active_index;key.generation=generation;
    queue[count++]=key;
    size_t length=strlen(digits);
    if (length==sizeof digits-1) memmove(digits,digits+1,length--);
    digits[length]=key.digit;digits[length+1]=0;
    draw_digits();
}
bool call_tones_send(char digit)
{
    if (!active_index || !digit || !strchr("0123456789*#",digit) || count==sizeof queue/sizeof queue[0]) return false;
    add((struct tone_key){.digit=digit,.remote=true});
    pump();
    return true;
}
bool call_tones_key(int key,bool pressed)
{
    char digit=key>=K_1 && key<K_0?'1'+key-K_1:key==K_0?'0':key==K_STAR?'*':key==K_POUND?'#':0;
    if (!digit) return false;
    if (!pressed) {
        if (key==local_key) local_tone(0,0);
        for (unsigned i=0;i<count;i++)
            if (queue[i].key==key && !queue[i].released) {queue[i].released=true;break;}
        pump();
        return true;
    }
    if (!active_index || !visible) return true;
    if (count==sizeof queue/sizeof queue[0]) {
        shell_toast("Tone queue full");
        return true;
    }
    for (unsigned i=0;i<count;i++) {
        if (!queue[i].released) return true; /* one physical key at a time */
    }
    add((struct tone_key){.key=key,.digit=digit});
    local_tone(key,digit);
    pump();
    return true;
}

/* Separate wireless emergency alerts: bounded one-shot reads, no idle worker. */
#include "flipui.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

struct warning { char id[65], category[64], title[64], stamp[64], text[24001]; bool unread; };
struct alert_page { struct alert_page *next; page_t *page; uintptr_t serial;
    bool detail, unread; char id[65]; lv_obj_t *list; };
static struct alert_page *pages;
static uintptr_t serial;
static struct warning pending;
static unsigned unread;
static struct job_once snapshot;            /* flip-alert snapshot-ui, one at a time */
static char announced[65];
static page_t *popup;
bool alerts_foreground(void){return popup && popup==page_top();}
static lv_timer_t *vibration;
static unsigned vibration_step;
static bool sound_started;
static int sound_job;
static char alert_session[33];
static const unsigned cadence[]={0,2000,500,1000,500,1000,500,2000,500,1000,500,1000};

static void signal_stop(void)
{
    if (vibration) {lv_timer_delete(vibration);vibration=NULL;plat_vibrate(0);}
    if (sound_started) {
        char session[33]; memcpy(session,alert_session,sizeof session);
        alert_session[0]=0;
        job_cancel_user(&sound_job);sound_started=false;
        if (session[0]) plat_audio_control_session(session,"alert-stop\n",NULL,NULL);
        music_interruption(MUSIC_BY_ALERT,false);         /* stock CellBroadcastAlertAudio: transient focus ends */
    }
}
static void vibration_next(lv_timer_t *timer)
{
    if (apps_call_in_progress() || ++vibration_step>=sizeof cadence/sizeof cadence[0]) {signal_stop();return;}
    plat_vibrate(vibration_step%2 ? cadence[vibration_step]:0);
    lv_timer_set_period(timer,cadence[vibration_step]);
}
static void sounded(int status,const char *output,void *user)
{
    (void)output;(void)user;sound_started=false;alert_session[0]=0;
    music_interruption(MUSIC_BY_ALERT,false);             /* the alert's sound is over: music resumes */
    if (status && status!=130) fprintf(stderr,"flip-ui: alert sound unavailable\n");
}
static void signal_start(const struct warning *w)
{
    signal_stop();
    if (apps_call_in_progress() || !access("/run/flip-quiet-test",F_OK)) return;
    bool ring=settings_read_int("call_sound",1),vibrate=settings_read_int("call_vibration",1);
    if (settings_read_int("alert_vibration",1) && (ring || vibrate)) {
        vibration_step=1;plat_vibrate(cadence[1]);
        vibration=lv_timer_create(vibration_next,cadence[1],NULL);
    }
    if (ring) {
        const char *tone=!strcmp(w->category,"etws_earthquake")?"etws_earthquake":
            !strcmp(w->category,"etws_tsunami")?"etws_tsunami":
            !strcmp(w->category,"etws_other_disaster")?"etws_other_disaster":
            !strncmp(w->category,"etws_",5)?"etws_default":"default_tone";
        char path[512];const char *directory=getenv("FLIP_ALERT_TONES");
        snprintf(path,sizeof path,"%s/%s.wav",directory?directory:"/opt/android/media/alerts",tone);
        if (access(path,R_OK)) {fprintf(stderr,"flip-ui: stock alert tone missing\n");return;}
        if (!plat_random_token(alert_session)) {fprintf(stderr,"flip-ui: alert sound unavailable\n");return;}
        const char *args[]={"flip-audio-native","--session",alert_session,"alert",path,NULL};sound_started=true;
        music_interruption(MUSIC_BY_ALERT,true);              /* stock: AUDIOFOCUS_GAIN_TRANSIENT (.line 570) */
        job_run_argv(args,sounded,&sound_job,true);
    }
}

/* The shared record format (page_fields); an alert's first field is its 64-hex id, as written. */
static bool fields(char *row, char **f) { return strspn(row,"abcdef0123456789")==64 && row[64]=='\t' && page_fields(row,f,false); }
static bool warning_parse(char *row,struct warning *w)
{
    char *f[6];if (!fields(row,f) || strlen(f[5])>=sizeof w->text) return false;
    snprintf(w->id,sizeof w->id,"%s",f[0]);snprintf(w->title,sizeof w->title,"%s",f[2]);
    snprintf(w->category,sizeof w->category,"%s",f[1]);
    snprintf(w->stamp,sizeof w->stamp,"%s",f[3]);snprintf(w->text,sizeof w->text,"%s",f[5]);
    w->unread=atoi(f[4])!=0;return true;
}
unsigned alerts_unread(void) {return unread;}
const char *alerts_outer_title(void) {return unread ? pending.title : "";}
static void snapshot_done(int status,const char *output,void *user)
{
    (void)user;bool again=job_once_done(&snapshot);
    if (!status) {
        char *end;unsigned long count=strtoul(output,&end,10);
        if (end!=output && *end=='\n' && count<=200) {
            struct warning *w=calloc(1,sizeof *w);
            char *row=strdup(end+1);
            if (w && row) {
                row[strcspn(row,"\r\n")]=0;
                if (!count || warning_parse(row,w)) {unread=(unsigned)count;pending=*w;outer_draw();apps_notifications_changed();}
            }
            free(row);free(w);
        }
    }
    if (again) alerts_refresh();
}
void alerts_refresh(void)
{
    if (!job_once_start(&snapshot)) return;
    const char *args[]={"flip-alert","snapshot-ui",NULL};
    job_run_argv(args,snapshot_done,NULL,true);
}
static void read_done(int status,const char *out,void *user)
{
    (void)out;(void)user;
    if (status) shell_toast_outcome("Alert not acknowledged");
    alerts_refresh();
}
void alerts_clear(void)
{
    const char *args[]={"flip-alert","read-all",NULL};job_run_argv(args,read_done,NULL,true);
}
static struct alert_page *find(void *user)
{
    for (struct alert_page *c=pages;c;c=c->next) if (c->serial==(uintptr_t)user) return c;
    return NULL;
}
static void destroyed(page_t *p)
{
    struct alert_page *c=p->ctx,**cursor=&pages;
    if (popup==p) {signal_stop();popup=NULL;}
    while (*cursor && *cursor!=c) cursor=&(*cursor)->next;
    if (*cursor) *cursor=c->next;
    free(c);
}
void alerts_ack_visible(void)
{
    for (struct alert_page *c=pages;c;c=c->next) if (c->page==page_top() && c->detail && c->unread && c->id[0]) {
        const char *args[]={"flip-alert","read",c->id,NULL};job_run_argv(args,read_done,NULL,true);
        c->unread=false;return;
    }
}
static bool detail_key(page_t *p,int code)
{
    struct alert_page *c=p->ctx;
    if (code==K_UP || code==K_DOWN) {page_scroll_step(c->list,code==K_UP?-64:64);return true;}
    if (code==K_OK || code==K_BACK || code==K_SOFT_RIGHT) {alerts_ack_visible();page_pop();return true;}
    /* No reply, dial or global shortcut can reinterpret the warning text. */
    return true;
}
static struct alert_page *new_page(const char *title,bool detail,bool urgent)
{
    struct alert_page *c=calloc(1,sizeof *c);if (!c) return NULL;
    page_t *p=urgent ? page_push_urgent(title) : page_push(title);
    if (!p) {free(c);return NULL;}
    c->page=p;c->serial=++serial;c->detail=detail;c->next=pages;pages=c;
    p->ctx=c;p->on_destroy=destroyed;c->list=page_list(p);
    if (detail) {p->on_key=detail_key;page_set_softkeys(p,"","OK","");page_title_warning(p);}
    else page_set_softkeys(p,"","Open","Back");
    return c;
}
static void render(struct alert_page *c,const struct warning *w)
{
    c->unread=w->unread;snprintf(c->id,sizeof c->id,"%s",w->id);
    lv_obj_clean(c->list);
    if (strcmp(c->page->title,w->title)) page_label(c->list,w->title,&lv_font_montserrat_16);
    page_text_role(page_label(c->list,w->stamp,&lv_font_montserrat_12),PAGE_TEXT_MUTED);
    lv_obj_t *body=page_label(c->list,w->text,&lv_font_montserrat_16);
    lv_obj_set_width(body,lv_pct(100));lv_label_set_long_mode(body,LV_LABEL_LONG_WRAP);
    page_set_pending(c->page,false);
}
static void detail_loaded(int status,const char *output,void *user)
{
    struct alert_page *c=find(user);if (!c) return;
    struct warning *w=calloc(1,sizeof *w);char *row=strdup(output);
    bool valid=false;
    if (w && row && !status) {row[strcspn(row,"\r\n")]=0;valid=warning_parse(row,w);}
    if (valid) render(c,w);
    else {page_set_pending(c->page,false);page_empty(c->list, "Alert unavailable");}
    free(row);free(w);
}
static void clicked(lv_event_t *event)
{
    const char *id=lv_event_get_user_data(event);
    struct alert_page *c=new_page("Emergency alert",true,false);if (!c) return;
    page_set_pending(c->page,true);
    const char *args[]={"flip-alert","show-ui",id,NULL};job_run_argv(args,detail_loaded,(void *)c->serial,true);
}
static void row_deleted(lv_event_t *event) {free(lv_event_get_user_data(event));}
static void history_shown(page_t *p);
/* Options on an alert (stock FPWea history menu: Delete, Delete all), each after the shared confirmation. The menu
 * owns a copy: the list reloads under it. */
struct alert_pick {uintptr_t serial;bool all;char id[72];};
static void alert_changed(int status,const char *output,void *user)
{
    (void)output;if (status) shell_toast("Could not delete");
    struct alert_page *c=find(user);if (c) history_shown(c->page);
}
static void alert_delete_confirmed(void *user)
{
    struct alert_pick *a=user;
    const char *args[]={"flip-alert",a->all?"delete-all":"delete",a->all?NULL:a->id,NULL};
    job_run_argv(args,alert_changed,(void *)a->serial,true);free(a);
}
static void alert_option_delete(void *user,bool all)
{
    struct alert_pick *a=malloc(sizeof *a);if (!a) {shell_toast("Memory unavailable");return;}
    *a=*(struct alert_pick *)user;a->all=all;
    page_confirm_choice(all?"Delete all alerts?":"Delete alert?",all?"Alert history":"Emergency alert","Delete",
                        alert_delete_confirmed,free,a,true);
}
static void alert_option_one(void *user) {alert_option_delete(user,false);}
static void alert_option_all(void *user) {alert_option_delete(user,true);}
static void alert_options(void *user)
{
    struct alert_page *c=pages;while (c && !(c->page==page_top() && !c->detail)) c=c->next;
    if (!c) return;
    struct alert_pick *a=calloc(1,sizeof *a);if (!a) {shell_toast("Memory unavailable");return;}
    a->serial=c->serial;snprintf(a->id,sizeof a->id,"%s",(const char *)user);
    static const struct page_option items[]={{LV_SYMBOL_TRASH,"Delete",alert_option_one},{LV_SYMBOL_TRASH,"Delete all",alert_option_all}};
    page_options_owned(items,2,a,free);
}
static const struct page_row_keys alert_keys={.options=alert_options};
static void history_loaded(int status,const char *output,void *user)
{
    struct alert_page *c=find(user);if (!c) return;
    page_set_pending(c->page,false);lv_obj_clean(c->list);
    unsigned count=0;
    while (!status && *output && count<200) {
        const char *end=strchr(output,'\n');if (!end) break;
        char *row=strndup(output,(size_t)(end-output)),*f[6];
        if (row && fields(row,f)) {
            char label[200];snprintf(label,sizeof label,"%s\n%s",f[2],f[3]);
            char *id=strdup(f[0]);
            if (id) {lv_obj_t *button=list_item(c->page,c->list,LV_SYMBOL_BELL,label,clicked,id);
                lv_obj_add_event_cb(button,row_deleted,LV_EVENT_DELETE,id);page_row_keys(button,&alert_keys,id);count++;}
        }
        free(row);output=end+1;
    }
    if (!count) {page_empty(c->list, status?"History unavailable":"No alerts");c->page->sk_mid="";}
    page_refresh_softkeys();
}
static void history_shown(page_t *p)
{
    struct alert_page *c=p->ctx;page_set_pending(p,true);
    const char *args[]={"flip-alert","list-ui",NULL};job_run_argv(args,history_loaded,(void *)c->serial,true);
}
void alerts_open(void)
{
    struct alert_page *c=new_page("Alert history",false,false);if (!c) return;
    c->page->on_show=history_shown;history_shown(c->page);
}
void alerts_tick(void)
{
    if (apps_call_in_progress()) signal_stop();
    if (!unread || !pending.id[0] || !strcmp(announced,pending.id)) return;
    if (apps_call_in_progress()) {
        /* Stock posts a notification during a call, without later hijacking
         * the screen when the call ends. History remains unread and available. */
        snprintf(announced,sizeof announced,"%s",pending.id);outer_draw();return;
    }
    if (popup) return;
    struct alert_page *c=new_page(pending.title,true,true);if (!c) return;
    popup=c->page;render(c,&pending);snprintf(announced,sizeof announced,"%s",pending.id);
    media_interrupt();
    signal_start(&pending);
    shell_wake_for_notice();
}

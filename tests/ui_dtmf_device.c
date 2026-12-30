/* Real call page and shell on ARM. Only the tone transport is intercepted. */
#include "../build/gui/flipui.h"
static void tone_fixture_job(const char *const argv[],const void *,size_t,job_cb,void *,bool);
static bool tone_fixture_audio(const char *);
static bool tone_fixture_key(char);
#define job_run_argv_input tone_fixture_job
#define plat_audio_control tone_fixture_audio
#define key_tone tone_fixture_key
#include "../build/gui/call_tones.c"
#undef job_run_argv_input
#undef plat_audio_control
#undef key_tone
#include "../build/gui/apps.c"
#include <assert.h>

struct sent_tone { char request[64]; job_cb done; void *user; };
static struct sent_tone sent[64];
static unsigned sent_count, completed_count;

static void tone_fixture_job(const char *const argv[],const void *input,size_t size,job_cb done,void *user,bool finish)
{
    assert(finish && argv && !strcmp(argv[0],"flip-modemd") && !strcmp(argv[1],"-c-") && !argv[2]);
    assert(sent_count<64 && size>0 && size<sizeof sent[0].request);
    struct sent_tone *slot=&sent[sent_count++];
    memcpy(slot->request,input,size);
    slot->done=done;
    slot->user=user;
}

/* The person's own copy of the tones: the audio service's last command */
static char heard[16];
static bool tone_fixture_audio(const char *command)
{
    snprintf(heard,sizeof heard,"%s",command);
    return true;
}

static bool tone_fixture_key(char symbol)
{
    char command[]="key ?\n";command[4]=symbol;
    return tone_fixture_audio(command);
}

static void answer(const char *command,int result,const char *reply)
{
    assert(completed_count+1==sent_count);
    struct sent_tone *slot=&sent[completed_count++];
    if(strcmp(slot->request,command)) {
        fprintf(stderr,"Unexpected request at fixture step %u\n",completed_count);
        abort();
    }
    slot->done(result,reply,slot->user);
}

static void tap_tone(int key)
{
    shell_key(key,1);
    shell_key(key,0);
}

static void connect_call(void)
{
    call_event("+FLIPCALL: 0,0,3,\"+15550100100\"");
    assert(!strcmp(page_top()->title,"Call"));
}

int main(void)
{
    assert(getenv("FLIPUI_MOCK"));
    plat_init();shell_init();apps_start();shell_key(K_LID,0);
    if(getenv("FLIPUI_CALL_TONES_PREVIEW")) {
        connect_call();
        for(int i=0;i<4;i++) {
            char command[64], *reply="+FLIPDTMF: 314\nOK\n";
            tap_tone(i==3?K_POUND:K_1+i);
            snprintf(command,sizeof command,"AT+FLIPDTMFSTART=3,%c\n",i==3?'#':'1'+i);
            answer(command,0,reply);
            answer("AT+FLIPDTMFSTOP=314\n",0,"OK\n");
        }
        apps_tick();
        while(plat_exit_code<0){lv_timer_handler();plat_poll(10);}
    } else {
        call_event("+FLIPCALL: 3,0,3,\"+15550100100\"");
        tap_tone(K_1);assert(!sent_count);
        connect_call();
        /* Quick down/up before start ACK. Each of ten digits must still
         * receive a distinct start and stop in the same order. */
        for(int i=0;i<10;i++)tap_tone(K_1+i);
        for(int i=0;i<10;i++) {
            char expected[64];
            snprintf(expected,sizeof expected,"AT+FLIPDTMFSTART=3,%c\n",i==9?'0':'1'+i);
            answer(expected,0,"+FLIPDTMF: 312\nOK\n");
            answer("AT+FLIPDTMFSTOP=312\n",0,"OK\n");
        }
        assert(!strcmp(lv_label_get_text(digit_label),"1234567890"));
        lv_obj_update_layout(digit_label);
        lv_area_t area;lv_obj_get_coords(digit_label,&area);
        assert(abs(area.x1+area.x2-SCR_W)<=3);

        /* A sustained key emits no repeated starts or premature stop. */
        shell_key(K_STAR,1);
        assert(!strcmp(heard,"key *\n"));      /* heard from the press, before the modem confirms */
        answer("AT+FLIPDTMFSTART=3,*\n",0,"+FLIPDTMF: 313\nOK\n");
        for(unsigned i=0;i<20;i++)shell_key(K_STAR,2);
        assert(sent_count==completed_count && !strcmp(heard,"key *\n"));
        shell_key(K_STAR,0);
        assert(!strcmp(heard,"key off\n"));
        answer("AT+FLIPDTMFSTOP=313\n",0,"OK\n");

        /* A cover before ACK releases the outstanding tone and drops any
         * queued digits. The returning page can use its keypad again. */
        tap_tone(K_POUND);tap_tone(K_1);
        page_push("Cover");
        answer("AT+FLIPDTMFSTART=3,#\n",0,"+FLIPDTMF: 314\nOK\n");
        answer("AT+FLIPDTMFSTOP=314\n",0,"OK\n");
        assert(sent_count==completed_count);
        show_call();  /* uses page_reveal, which skips intermediate on_show */
        shell_key(K_1,1);
        answer("AT+FLIPDTMFSTART=3,1\n",0,"+FLIPDTMF: 315\nOK\n");
        call_event("+FLIPCALL: idle");
        answer("AT+FLIPDTMFSTOP=315\n",0,"OK\n");
        shell_key(K_1,0);tap_tone(K_1);
        assert(sent_count==completed_count && !digits[0]);

        connect_call();tap_tone(K_1);tap_tone(K_POUND);
        answer("AT+FLIPDTMFSTART=3,1\n",3,"ERROR tone unconfirmed\n");
        assert(sent_count==completed_count); /* no replay into an IVR after uncertainty */

        shell_key(K_POUND,1);
        assert(!strcmp(heard,"key #\n"));
        answer("AT+FLIPDTMFSTART=3,#\n",0,"+FLIPDTMF: 316\nOK\n");
        shell_key(K_LID,1);
        assert(!strcmp(heard,"key off\n"));    /* closed while held: the tone ends with the call screen */
        answer("AT+FLIPDTMFSTOP=316\n",0,"OK\n");
        shell_key(K_POUND,0);
        assert(sent_count==completed_count);
        puts("Call keypad: ten quick digits in order, hold, early release, cover, call end, refusal and lid: OK");
    }
    shell_shutdown();plat_shutdown();return 0;
}

/* Queue 26: the real call page and shell on ARM; only the tone transport (flip-modemd) and the tone toasts are
 * intercepted. Every adapter outcome of build/tools/rild-dtmf.h is answered by hand, in order, and the fixture
 * asserts exactly which requests the page sends next. Synthetic digits only; nothing is logged on a handset.
 * Built like tests/ui_dtmf_device.c (tools/build-ui-fixture.sh ... apps call_tones). Prints one line per case
 * and exits 0 only when every case holds. */
#include "../build/gui/flipui.h"
static void tone_fixture_job(const char *const argv[],const void *,size_t,job_cb,void *,bool);
static void tone_fixture_toast(const char *text);
#define job_run_argv_input tone_fixture_job
#define shell_toast tone_fixture_toast
#include "../build/gui/call_tones.c"
#undef shell_toast
#undef job_run_argv_input
#include "../build/gui/apps.c"
#include <stdio.h>

struct sent_tone { char request[64]; job_cb done; void *user; };
static struct sent_tone sent[256];
static unsigned sent_count, completed_count, failures;
static char last_toast[64];

static void tone_fixture_toast(const char *text) { snprintf(last_toast,sizeof last_toast,"%s",text); }

static void tone_fixture_job(const char *const argv[],const void *input,size_t size,job_cb done,void *user,bool finish)
{
    if (!finish || !argv || strcmp(argv[0],"flip-modemd") || strcmp(argv[1],"-c-") || argv[2] || sent_count==256 ||
        !size || size>=sizeof sent[0].request) { fprintf(stderr,"unexpected job\n"); abort(); }
    struct sent_tone *slot=&sent[sent_count++];
    memcpy(slot->request,input,size); slot->request[size]=0;
    slot->done=done; slot->user=user;
}

/* The oldest outstanding request must be COMMAND; it is completed with RESULT and REPLY. */
static bool answer(const char *command,int result,const char *reply)
{
    if (completed_count==sent_count) { printf("    expected %s    but nothing was sent\n",command); return false; }
    struct sent_tone *slot=&sent[completed_count++];
    if (strcmp(slot->request,command)) { printf("    expected %s    but the page sent %s",command,slot->request); return false; }
    slot->done(result,reply,slot->user);
    return true;
}

static bool idle(void) { return sent_count==completed_count; }
static void tap(int key) { shell_key(key,1); shell_key(key,0); }
static void call_connected(int index) { char e[64]; snprintf(e,sizeof e,"+FLIPCALL: 0,0,%d,\"+15550100101\"",index); call_event(e); }
static void end_all(void)
{
    call_event("+FLIPCALL: idle");
    while (completed_count<sent_count) {                         /* settle anything left from a failed case */
        struct sent_tone *slot=&sent[completed_count++];
        slot->done(1,"ERROR tone ended\n",slot->user);
    }
    last_toast[0]=0;
}
static void report(const char *name,bool ok)
{
    printf("%s %s\n",ok?"ok  ":"FAIL",name);
    failures+=!ok;
    end_all();
}

static const int KEY[]={K_1,K_1+1,K_1+2,K_1+3,K_1+4,K_1+5,K_1+6,K_1+7,K_1+8,K_STAR,K_0,K_POUND};
static const char SYM[]="123456789*0#";

int main(void)
{
    if (!getenv("FLIPUI_MOCK")) { fprintf(stderr,"needs FLIPUI_MOCK\n"); return 2; }
    plat_init();shell_init();apps_start();shell_key(K_LID,0);
    bool ok;

    /* 1. Twelve keys tapped faster than the modem answers: each gets its own start and stop, in order. */
    call_connected(3);
    for (int i=0;i<12;i++) tap(KEY[i]);
    ok=true;
    for (int i=0;i<12 && ok;i++) {
        char start[64]; snprintf(start,sizeof start,"AT+FLIPDTMFSTART=3,%c\n",SYM[i]);
        ok=answer(start,0,"+FLIPDTMF: 401\nOK\n") && answer("AT+FLIPDTMFSTOP=401\n",0,"OK\n");
    }
    report("twelve quick keys: twelve starts and stops in order",ok && idle());

    /* 2. "tone ended" for the CURRENT call: after an adapter restart it is an unknown handle and proves no
     *    delivery, so it aborts like any other refusal (the normal auto-stop path replies OK, tested in test_rild). */
    call_connected(3);
    tap(K_1);tap(K_1+1);
    ok=answer("AT+FLIPDTMFSTART=3,1\n",0,"+FLIPDTMF: 402\nOK\n") && answer("AT+FLIPDTMFSTOP=402\n",1,"ERROR tone ended\n");
    report("stop 'tone ended' on the current call: abort the rest, toast",ok && idle() && !strcmp(last_toast,"Tone not confirmed"));
    call_connected(3);
    tap(K_1);tap(K_1+1);
    ok=answer("AT+FLIPDTMFSTART=3,1\n",0,"+FLIPDTMF: 403\nOK\n") && answer("AT+FLIPDTMFSTOP=403\n",0,"OK\n") &&
       answer("AT+FLIPDTMFSTART=3,2\n",0,"+FLIPDTMF: 404\nOK\n") && answer("AT+FLIPDTMFSTOP=404\n",0,"OK\n");
    report("stop OK after the adapter's own release: later keys sent",ok && idle() && !last_toast[0]);

    /* 3. Uncertain delivery keeps the IVR-safe abort: nothing after it is sent, and the person is told. */
    call_connected(3);
    tap(K_1);tap(K_1+1);
    ok=answer("AT+FLIPDTMFSTART=3,1\n",0,"+FLIPDTMF: 405\nOK\n") && answer("AT+FLIPDTMFSTOP=405\n",1,"ERROR tone stop unconfirmed\n");
    report("stop unconfirmed: abort the rest, toast",ok && idle() && !strcmp(last_toast,"Tone not confirmed"));
    call_connected(3);
    tap(K_1);tap(K_1+1);
    ok=answer("AT+FLIPDTMFSTART=3,1\n",1,"ERROR tone unconfirmed\n");
    report("start unconfirmed: abort the rest, toast",ok && idle() && !strcmp(last_toast,"Tone not confirmed"));
    call_connected(3);
    tap(K_1);tap(K_1+1);
    ok=answer("AT+FLIPDTMFSTART=3,1\n",1,"ERROR tone rejected\n");
    report("start rejected by the modem: abort the rest, toast",ok && idle() && !strcmp(last_toast,"Tone not confirmed"));
    call_connected(3);
    tap(K_1);tap(K_1+1);
    ok=answer("AT+FLIPDTMFSTART=3,1\n",1,"ERROR tone busy\n");
    report("start refused, tone busy: abort the rest, toast",ok && idle() && !strcmp(last_toast,"Tone not confirmed"));

    /* 4. A second call takes over (swap to index 4) while the first call's start is in flight. Whatever the late
     *    answer, it must neither drop nor send keys of the new call, and must not toast during it. */
    static const char *late[][2]={{"1","ERROR no connected call\n"},{"1","ERROR tone unconfirmed\n"},{"0","+FLIPDTMF: 406\nOK\n"}};
    for (unsigned v=0;v<3;v++) {
        call_connected(3);
        tap(K_1);                                           /* start for call 3 in flight */
        call_connected(4);                                         /* the other call becomes active */
        tap(K_1+4);tap(K_1+5);
        ok=answer("AT+FLIPDTMFSTART=3,1\n",atoi(late[v][0]),late[v][1]);
        if (ok && !atoi(late[v][0])) ok=answer("AT+FLIPDTMFSTOP=406\n",0,"OK\n");   /* a late handle is still released */
        ok=ok && answer("AT+FLIPDTMFSTART=4,5\n",0,"+FLIPDTMF: 407\nOK\n") && answer("AT+FLIPDTMFSTOP=407\n",0,"OK\n") &&
                 answer("AT+FLIPDTMFSTART=4,6\n",0,"+FLIPDTMF: 408\nOK\n") && answer("AT+FLIPDTMFSTOP=408\n",0,"OK\n");
        char name[96]; snprintf(name,sizeof name,"new call while the old start is in flight, late answer %u: new keys sent, no toast",v+1);
        report(name,ok && idle() && !last_toast[0]);
    }

    /* 5. The same with the old call's STOP in flight and refused late. */
    call_connected(3);
    tap(K_1);
    ok=answer("AT+FLIPDTMFSTART=3,1\n",0,"+FLIPDTMF: 409\nOK\n");
    call_connected(4);
    tap(K_1+6);
    ok=ok && answer("AT+FLIPDTMFSTOP=409\n",1,"ERROR tone stop unconfirmed\n") &&
         answer("AT+FLIPDTMFSTART=4,7\n",0,"+FLIPDTMF: 410\nOK\n") && answer("AT+FLIPDTMFSTOP=410\n",0,"OK\n");
    report("new call while the old stop is in flight and refused: new key sent, no toast",ok && idle() && !last_toast[0]);

    /* 5b. The same CLCC slot is reused: 3 -> idle -> 3 and 3 -> 4 -> 3, the first call's result still pending.
     *     Its late failure must settle only its own item; the new call 3's keys are sent, without a toast. */
    static const char *const route[2][2]={{"idle",NULL},{"4",NULL}};
    for (unsigned v=0;v<2;v++) {
        for (unsigned stage=0;stage<2;stage++) {           /* stage 0: START pending; stage 1: STOP pending */
            call_connected(3);
            tap(K_1);
            ok=true;
            if (stage==1) ok=answer("AT+FLIPDTMFSTART=3,1\n",0,"+FLIPDTMF: 420\nOK\n");
            if (v==0) call_event("+FLIPCALL: idle"); else call_connected(4);
            call_connected(3);
            tap(K_1+7);tap(K_1+8);
            ok=ok && (stage==0 ? answer("AT+FLIPDTMFSTART=3,1\n",1,"ERROR tone unconfirmed\n")
                               : answer("AT+FLIPDTMFSTOP=420\n",1,"ERROR tone ended\n"));
            ok=ok && answer("AT+FLIPDTMFSTART=3,8\n",0,"+FLIPDTMF: 421\nOK\n") && answer("AT+FLIPDTMFSTOP=421\n",0,"OK\n") &&
                     answer("AT+FLIPDTMFSTART=3,9\n",0,"+FLIPDTMF: 422\nOK\n") && answer("AT+FLIPDTMFSTOP=422\n",0,"OK\n");
            char name[120]; snprintf(name,sizeof name,"slot reuse 3 -> %s -> 3, old %s refused late: new keys sent, no toast",
                                     route[v][0],stage?"STOP":"START");
            report(name,ok && idle() && !last_toast[0]);
        }
    }

    /* 6. A late answer after the call ended sends nothing at all. */
    call_connected(3);
    tap(K_1);tap(K_1+1);
    call_event("+FLIPCALL: idle");
    ok=answer("AT+FLIPDTMFSTART=3,1\n",0,"+FLIPDTMF: 411\nOK\n") && answer("AT+FLIPDTMFSTOP=411\n",0,"OK\n");
    report("call ended with keys queued: only the in-flight tone is released",ok && idle() && !last_toast[0]);

    printf("failures: %u\n",failures);
    shell_shutdown();plat_shutdown();
    return failures?1:0;
}

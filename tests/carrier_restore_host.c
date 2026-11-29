#include <assert.h>
#include <pthread.h>
#include <stdio.h>
#include <sys/wait.h>
#include <unistd.h>
static pthread_mutex_t mutex=PTHREAD_MUTEX_INITIALIZER;
static int calls_active,shutting_down,wakeup[2]={-1,-1};
static int starts,wakes,fail_spawn,errors;
static void (*completion)(int);
static void request_refresh(unsigned flags) {assert(flags==4096);wakes++;}
static void event(const char *text) {(void)text;errors++;}
static int spawn_hook_done(const char *path,void (*done)(int)) {
    (void)path;starts++;completion=done;return !fail_spawn;
}
#include "../build/tools/rild-carrier-restore.h"
static void calls(int active) {
    pthread_mutex_lock(&mutex);calls_active=active;carrier_restore_calls_locked();pthread_mutex_unlock(&mutex);
}
int main(void) {
    assert(!pipe(wakeup));
    calls(1);carrier_restore_request();carrier_restore_pump();assert(!starts);
    calls(0);carrier_restore_pump();assert(starts==1);
    carrier_restore_request();carrier_restore_pump();assert(starts==1);
    int before=wakes;completion(75<<8);assert(carrier_restore_pending);
    for(int i=0;i<100;i++)carrier_restore_pump();
    assert(starts==1&&wakes==before); /* Unrelated events cannot hot-loop a busy result. */
    calls(1);carrier_restore_pump();assert(starts==1);
    calls(0);carrier_restore_pump();assert(starts==2);
    completion(0);assert(!carrier_restore_pending&&!carrier_restore_running);
    carrier_restore_request();carrier_restore_pump();assert(starts==3);
    calls(1);calls(0);before=wakes;completion(75<<8);assert(wakes==before+1);
    carrier_restore_pump();assert(starts==4);completion(78<<8);
    assert(!carrier_restore_pending&&errors==1);
    shutting_down=1;carrier_restore_request();carrier_restore_pump();assert(starts==4);
    shutting_down=0;fail_spawn=1;carrier_restore_pump();assert(starts==5&&errors==2&&!carrier_restore_running);
    /* Queue 54: a request during a running restore starts exactly one more after a success. */
    fail_spawn=0;completion=NULL;carrier_restore_request();carrier_restore_pump();assert(starts==6);
    carrier_restore_request();carrier_restore_request();carrier_restore_pump();assert(starts==6);
    completion(0);carrier_restore_pump();assert(starts==7&&!carrier_restore_again);
    completion(0);carrier_restore_pump();assert(starts==7&&!carrier_restore_pending);
    /* A ready card: the first READY, or READY after a change (1019, removal, PIN), requests;
     * READY again for the same card, a locked or removed card request nothing. */
    pthread_mutex_lock(&mutex);
    carrier_restore_sim_locked(1,1);assert(!carrier_restore_pending);
    carrier_restore_sim_locked(1,2);assert(!carrier_restore_pending);       /* PIN: nothing yet */
    carrier_restore_sim_locked(2,0);assert(!carrier_restore_pending);       /* removed */
    carrier_restore_sim_locked(0,1);assert(carrier_restore_pending&&carrier_restore_due);
    pthread_mutex_unlock(&mutex);
    carrier_restore_pump();assert(starts==8);completion(0);
    pthread_mutex_lock(&mutex);
    carrier_restore_sim_locked(1,1);assert(!carrier_restore_pending);
    carrier_sim_changed=1;carrier_restore_sim_locked(1,1);assert(carrier_restore_pending); /* 1019, still READY */
    carrier_restore_sim_locked(-1,1);                                        /* repeated: stays one request */
    pthread_mutex_unlock(&mutex);
    carrier_restore_pump();assert(starts==9);
    pthread_mutex_lock(&mutex);carrier_restore_sim_locked(0,1);pthread_mutex_unlock(&mutex);   /* while running */
    assert(carrier_restore_again);completion(0);carrier_restore_pump();assert(starts==10);completion(0);
    calls(1);pthread_mutex_lock(&mutex);carrier_restore_sim_locked(0,1);pthread_mutex_unlock(&mutex);
    carrier_restore_pump();assert(starts==10);                               /* in a call: waits */
    calls(0);carrier_restore_pump();assert(starts==11);completion(0);
    close(wakeup[0]);close(wakeup[1]);puts("carrier restore transitions pass");
    return 0;
}

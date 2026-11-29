/* One foreground restore at a time; retry a busy result only on a later idle
 * call transition. Uses the adapter's existing mutex and wakeup descriptor.
 * A request that arrives while a restore runs is kept (again) and starts one more
 * restore after it: a SIM changed during a slow restore is never dropped. The
 * restore itself compares the selected SIM and pack with the last applied one, so
 * a repeated or irrelevant request reads the SIM and writes nothing. */
static int carrier_restore_pending, carrier_restore_running, carrier_restore_due, carrier_restore_again;
static unsigned long carrier_call_epoch, carrier_restore_epoch;
static int carrier_sim_changed;            /* 1019 seen: the next READY may be another card */

static void carrier_restore_mark_locked(void)
{
    if(carrier_restore_running)carrier_restore_again=1;
    else carrier_restore_pending=carrier_restore_due=1;
}

static void carrier_restore_request(void)
{
    pthread_mutex_lock(&mutex);
    carrier_restore_mark_locked();
    pthread_mutex_unlock(&mutex);
    request_refresh(4096);
}

/* Under mutex (radio_line): a ready SIM that may differ from the configured one.
 * Removal, PIN/PUK or an unreadable state never requests anything. */
static void carrier_restore_sim_locked(int previous, int state)
{
    if(state!=1){if(previous==1)carrier_sim_changed=1;return;}
    if(previous==1&&!carrier_sim_changed)return;
    carrier_sim_changed=0;
    carrier_restore_mark_locked();
    if(wakeup[1]>=0){char byte=1;if(write(wakeup[1],&byte,1)<0){}}
}

/* publish_calls runs under mutex. No nested request_refresh lock here. */
static void carrier_restore_calls_locked(void)
{
    carrier_call_epoch++;
    if(carrier_restore_pending && !__atomic_load_n(&calls_active,__ATOMIC_RELAXED) && wakeup[1]>=0) {
        carrier_restore_due=1;char byte=1;if(write(wakeup[1],&byte,1)<0) {}
    }
}

static void carrier_restore_done(int status)
{
    int pending=status>=0&&WIFEXITED(status)&&WEXITSTATUS(status)==75;
    pthread_mutex_lock(&mutex);
    int again=carrier_restore_again;
    carrier_restore_running=0;carrier_restore_again=0;carrier_restore_pending=pending||again;
    /* A busy result still waits for a call's idle transition, even with a newer request:
     * that retry restores whatever is selected then. */
    int retry=(again&&!pending)||(pending&&carrier_call_epoch!=carrier_restore_epoch&&!__atomic_load_n(&calls_active,__ATOMIC_RELAXED));
    carrier_restore_due=retry;
    pthread_mutex_unlock(&mutex);
    if(retry)request_refresh(4096);
    if(!pending && status)event("ERROR carrier restore failed; see restore log");
}

static void carrier_restore_pump(void)
{
    pthread_mutex_lock(&mutex);
    int start=carrier_restore_pending&&carrier_restore_due&&!carrier_restore_running &&
        !__atomic_load_n(&calls_active,__ATOMIC_RELAXED)&&!__atomic_load_n(&shutting_down,__ATOMIC_RELAXED);
    if(start) {
        carrier_restore_pending=carrier_restore_due=0;carrier_restore_running=1;carrier_restore_epoch=carrier_call_epoch;
    }
    pthread_mutex_unlock(&mutex);
    if(start&&!spawn_hook_done("/usr/local/sbin/flip-radio-restore",carrier_restore_done))carrier_restore_done(-1);
}

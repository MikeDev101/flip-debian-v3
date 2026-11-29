/* DTMF press/release for CS and IMS. All state is protected by mutex. The
 * start and stop tokens live independently until their vendor callbacks. */
static unsigned dtmf_active_calls; /* CLCC indexes 1..32 */
static unsigned dtmf_index;
static struct request dtmf_start, dtmf_stop;
static bool dtmf_submitting, dtmf_start_waiter, dtmf_stop_waiter;
static unsigned dtmf_stop_attempts;
static long long dtmf_due, dtmf_earliest;
static int wait_deadline(struct request *,long long);
static void request_refresh(unsigned flags);
static bool voice_action_busy;

#ifdef FLIP_RILD_HOST_TEST
enum { DTMF_WAIT_MS=250, DTMF_MAX_MS=700, DTMF_MIN_MS=30 };
#else
enum { DTMF_WAIT_MS=2500, DTMF_MAX_MS=5000, DTMF_MIN_MS=90 };
#endif

static int dtmf_error(int fd,const char *error)
{
    flip_write_all(fd,error,strlen(error));
    return 1;
}

static bool dtmf_connected(void)
{
    return dtmf_index && (dtmf_active_calls & (1u << (dtmf_index-1)));
}

static void dtmf_retire(void)
{
    if (!dtmf_index || dtmf_start_waiter || dtmf_stop_waiter || dtmf_submitting ||
        !dtmf_start.completed || !dtmf_stop.completed) return;
    if (!dtmf_stop.error || !dtmf_connected() || dtmf_start.error) dtmf_index=0;
}

/* Called by the server and by the releasing client. Claim under the lock,
 * then dispatch outside it because RIL is allowed to answer synchronously. */
static void dtmf_pump(void)
{
    pthread_mutex_lock(&mutex);
    dtmf_retire();
    bool retry = dtmf_stop.completed && dtmf_stop.error && !dtmf_stop_waiter && dtmf_stop_attempts==1;
    if (!dtmf_index || dtmf_submitting || milliseconds()<dtmf_due ||
        (dtmf_stop.serial && !retry)) {
        pthread_mutex_unlock(&mutex);
        return;
    }
    dtmf_stop=(struct request){.kind=DTMF,.fd=-1,
        .serial=(int)__atomic_fetch_add(&next_serial,1,__ATOMIC_RELAXED)};
    dtmf_stop_attempts++;
    pthread_mutex_unlock(&mutex);
    ril->request(50,NULL,0,&dtmf_stop,0);
}

static int dtmf_timeout(int timeout)
{
    pthread_mutex_lock(&mutex);
    bool retry = dtmf_stop.completed && dtmf_stop.error && !dtmf_stop_waiter && dtmf_stop_attempts==1;
    if (dtmf_index && !dtmf_submitting && (!dtmf_stop.serial || retry)) {
        long long remaining=dtmf_due-milliseconds();
        if (remaining<0) remaining=0;
        if (timeout<0 || remaining<timeout) timeout=(int)remaining;
    }
    pthread_mutex_unlock(&mutex);
    return timeout;
}

static int dtmf_start_command(const char *argument,int fd)
{
    size_t prefix=strspn(argument,"0123456789");
    if (!prefix || prefix>2 || argument[0]=='0' || argument[prefix]!=',' ||
        !argument[prefix+1] || argument[prefix+2] || !strchr("0123456789*#",argument[prefix+1]))
        return dtmf_error(fd,"ERROR invalid tone\n");
    unsigned index=(unsigned)atoi(argument);
    if (index>32) return dtmf_error(fd,"ERROR invalid tone\n");

    pthread_mutex_lock(&mutex);
    dtmf_retire();
    if (!(dtmf_active_calls & (1u << (index-1))) || __atomic_load_n(&shutting_down,__ATOMIC_RELAXED)) {
        pthread_mutex_unlock(&mutex);
        return dtmf_error(fd,"ERROR no connected call\n");
    }
    if (dtmf_index || voice_action_busy) {
        pthread_mutex_unlock(&mutex);
        return dtmf_error(fd,"ERROR tone busy\n");
    }
    int serial=(int)__atomic_fetch_add(&next_serial,1,__ATOMIC_RELAXED);
    dtmf_index=index;
    dtmf_start=(struct request){.kind=DTMF,.fd=-1,.serial=serial,.command={argument[prefix+1],0}};
    dtmf_stop=(struct request){0};
    dtmf_stop_attempts=0;
    dtmf_submitting=dtmf_start_waiter=true;
    dtmf_due=milliseconds()+DTMF_MAX_MS;
    dtmf_earliest=0;
    pthread_mutex_unlock(&mutex);

    ril->request(49,dtmf_start.command,sizeof(char *),&dtmf_start,0);
    pthread_mutex_lock(&mutex);
    dtmf_submitting=false;
    pthread_mutex_unlock(&mutex);
    request_refresh(0);
    int status=wait_deadline(&dtmf_start,milliseconds()+DTMF_WAIT_MS);
    pthread_mutex_lock(&mutex);
    dtmf_start_waiter=false;
    if (status || !dtmf_connected()) {
        dtmf_due=milliseconds();
        if (!status) status=EPIPE;
    } else dtmf_earliest=milliseconds()+DTMF_MIN_MS;
    pthread_mutex_unlock(&mutex);
    request_refresh(0);

    if (status==ETIMEDOUT) return dtmf_error(fd,"ERROR tone unconfirmed\n");
    if (status) return dtmf_error(fd,"ERROR tone rejected\n");
    char reply[48];
    snprintf(reply,sizeof reply,"+FLIPDTMF: %d\nOK\n",serial);
    return flip_write_all(fd,reply,strlen(reply));
}

static int dtmf_stop_command(const char *argument,int fd)
{
    size_t n=strlen(argument);
    if (!n || n>10 || strspn(argument,"0123456789")!=n)
        return dtmf_error(fd,"ERROR invalid tone handle\n");
    long long handle=strtoll(argument,NULL,10);
    pthread_mutex_lock(&mutex);
    if (!dtmf_index && handle==dtmf_start.serial && dtmf_stop.completed && !dtmf_stop.error) {
        pthread_mutex_unlock(&mutex);
        return flip_write_all(fd,"OK\n",3);
    }
    if (!dtmf_index || handle!=dtmf_start.serial) {
        pthread_mutex_unlock(&mutex);
        return dtmf_error(fd,"ERROR tone ended\n");
    }
    if (dtmf_stop_waiter) {
        pthread_mutex_unlock(&mutex);
        return dtmf_error(fd,"ERROR tone busy\n");
    }
    dtmf_stop_waiter=true;
    long long due=milliseconds();
    if (dtmf_connected() && due<dtmf_earliest) due=dtmf_earliest;
    if (due<dtmf_due) dtmf_due=due;
    pthread_mutex_unlock(&mutex);
    request_refresh(0);
    dtmf_pump();
    int status=wait_deadline(&dtmf_stop,milliseconds()+DTMF_WAIT_MS);
    pthread_mutex_lock(&mutex);
    dtmf_stop_waiter=false;
    dtmf_retire();
    pthread_mutex_unlock(&mutex);
    request_refresh(0);
    if (status) return dtmf_error(fd,"ERROR tone stop unconfirmed\n");
    return flip_write_all(fd,"OK\n",3);
}

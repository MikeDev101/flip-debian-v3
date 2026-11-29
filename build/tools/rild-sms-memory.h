/* Stock SmsStorageMonitor request102, including recovery after a durable-save
 * failure. Healthy: stock DeviceStorageMonitorService's check (usable space of
 * the spool's filesystem at most 1 MiB is full) every 30 s of CLOCK_MONOTONIC,
 * which stops in suspend like stock's uptime Handler; nothing is sent unless
 * the state changes. Blocked: the fault retry below proves a write. */
#include <sys/statvfs.h>
static int memory_blocked,memory_full_pending;
static int memory_probe_inflight;
static unsigned memory_epoch;
static long long memory_probe_due=LLONG_MAX;
static const char *memory_directory(void)
{
    const char *p=getenv("FLIP_SMS_INBOX");return p ? p:"/var/lib/flip/messages";
}
static long long memory_retry_ms(void)
{
#ifdef FLIP_RILD_HOST_TEST
    if (getenv("FLIP_TEST_MEMORY_FAST")) return 100;
#endif
    return 30000;
}
static long long memory_check_ms(void)
{
#ifdef FLIP_RILD_HOST_TEST
    if (getenv("FLIP_TEST_MEMORY_CHECK_MS")) return atoll(getenv("FLIP_TEST_MEMORY_CHECK_MS"));
#endif
    return 30000;   /* DeviceStorageMonitorService DEFAULT_CHECK_INTERVAL 0x7530 */
}
static int memory_available(int prove_write)
{
    const char *directory=memory_directory();struct statvfs fs;struct stat st;
    mkdir(directory,0700);
    if (stat(directory,&st) || !S_ISDIR(st.st_mode) || statvfs(directory,&fs) ||
        (fs.f_flag&ST_RDONLY) || !fs.f_frsize || fs.f_bavail<=(1024*1024ULL)/fs.f_frsize || access(directory,W_OK)) return 0;
    if (!prove_write) return 1;
    char path[512];if (snprintf(path,sizeof path,"%s/.memory-check-XXXXXX",directory)>=(int)sizeof path) return 0;
    int fd=mkostemp(path,O_CLOEXEC);if (fd<0) return 0;
    char bytes[8192]={0};int failed=flip_write_all(fd,bytes,sizeof bytes) || fsync(fd);
    if (close(fd)) failed=1;
    if (unlink(path)) failed=1;
    int dir=open(directory,O_RDONLY|O_DIRECTORY|O_CLOEXEC);
    if (dir<0 || fsync(dir)) failed=1;
    if (dir>=0) close(dir);
    return !failed;
}
static void memory_initialize(void)
{
    int available=memory_available(0);
    memory_blocked=1;memory_full_pending=!available;
    device_policies[7].desired=available;
    memory_probe_due=milliseconds()+memory_retry_ms();
}
static void memory_failed(void)
{
    pthread_mutex_lock(&mutex);
    memory_blocked=1;
    memory_full_pending=device_policies[7].applied!=0 || device_policies[7].inflight;
    memory_probe_due=memory_probe_inflight ? LLONG_MAX:milliseconds()+memory_retry_ms();
    memory_epoch++;
    device_policies[7].desired=0;device_policies[7].failures=0;device_policies[7].due=0;
    pthread_mutex_unlock(&mutex);request_refresh(64);
}
static void *memory_probe_work(void *argument)
{
    unsigned epoch=*(unsigned *)argument;free(argument);
#ifdef FLIP_RILD_HOST_TEST
    if (getenv("FLIP_TEST_MEMORY_DELAY")) usleep(200000);
#endif
    int available=memory_available(1);
    pthread_mutex_lock(&mutex);
    memory_probe_inflight=0;
    /* A concurrent failed receive must not be undone by the earlier probe. */
    if (available && !memory_full_pending && epoch==memory_epoch) {
        device_policies[7].desired=1;device_policies[7].failures=0;device_policies[7].due=0;
    }
    if (!available && epoch==memory_epoch) {
        memory_blocked=1;
        memory_full_pending=device_policies[7].applied!=0 || device_policies[7].inflight;
        if (device_policies[7].desired!=0) {device_policies[7].failures=0;device_policies[7].due=0;}
        device_policies[7].desired=0;
    }
    memory_probe_due=milliseconds()+(memory_blocked ? memory_retry_ms():memory_check_ms());
    pthread_mutex_unlock(&mutex);request_refresh(64);return NULL;
}
static void memory_probe(void)
{
    pthread_mutex_lock(&mutex);
    if (memory_probe_inflight || milliseconds()<memory_probe_due) {pthread_mutex_unlock(&mutex);return;}
    if (!memory_blocked) {
        /* statvfs only, no write: entering FULL takes the failed-save path. */
        memory_probe_due=milliseconds()+memory_check_ms();pthread_mutex_unlock(&mutex);
        if (!memory_available(0)) {event("+FLIPSMS: storage at the full threshold");memory_failed();}
        return;
    }
    memory_probe_due=milliseconds()+memory_retry_ms();
    if (memory_full_pending) {
        if (device_policies[7].failures>=4) {device_policies[7].failures=0;device_policies[7].due=0;}
        pthread_mutex_unlock(&mutex);return;
    }
    unsigned *epoch=malloc(sizeof *epoch);
    if (!epoch) {pthread_mutex_unlock(&mutex);return;}
    *epoch=memory_epoch;memory_probe_inflight=1;memory_probe_due=LLONG_MAX;
    pthread_mutex_unlock(&mutex);
    pthread_t worker;
    if (!pthread_create(&worker,NULL,memory_probe_work,epoch)) pthread_detach(worker);
    else {
        free(epoch);pthread_mutex_lock(&mutex);memory_probe_inflight=0;
        memory_probe_due=milliseconds()+memory_retry_ms();pthread_mutex_unlock(&mutex);
    }
}
static int memory_query(int fd)
{
    char line[256];pthread_mutex_lock(&mutex);
    int n=snprintf(line,sizeof line,"{\"blocked\":%d,\"desired\":%d,\"applied\":%d,\"inflight\":%d,\"errors\":%d,\"recovery_pending\":%d,\"probe_inflight\":%d}\nOK\n",
        memory_blocked,device_policies[7].desired,device_policies[7].applied,
        device_policies[7].inflight,device_policies[7].failures,memory_full_pending,memory_probe_inflight);
    pthread_mutex_unlock(&mutex);return fd<0 || flip_write_all(fd,line,(size_t)n);
}

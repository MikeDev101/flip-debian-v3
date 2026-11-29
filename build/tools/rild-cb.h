/* Emergency alerts (cell broadcast: WEA/CMAS, EU-Alert, ETWS). Stock sequence from
 * docs/telephony/D-emergency-alerts.md: RIL 90 (channel ranges) then 91 (activate), on
 * AT+FLIPCB from SIM setup; every received page (URC 1021) is made durable before the
 * alert handler runs, like incoming SMS. Channel ranges come from the per-network file
 * written by carrier_runtime (tools/telephony/cellbroadcast). */
#define CB_URC 1021
#define CB_RANGES_MAX 64
#define CB_PAGE_MAX 2048
struct cb_config { int from, to, from_scheme, to_scheme; unsigned char selected; };
_Static_assert(sizeof(struct cb_config) == 20, "stock RIL_GSM_BroadcastSmsConfigInfo");
static pthread_mutex_t cb_apply_lock=PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t cb_config_lock=PTHREAD_MUTEX_INITIALIZER;
static int cb_registered,cb_config_running,cb_config_dirty=1,cb_config_failures;
static int cb_sms_ready;
static unsigned cb_config_generation=1,cb_config_applied,cb_config_started;

static const char *cb_channel_path(void)
{
    const char *path=getenv("FLIP_CB_CHANNELS");return path?path:"/run/flip/cb-channels";
}
static void cb_config_changed(void)
{
    pthread_mutex_lock(&cb_config_lock);cb_config_dirty=1;cb_config_generation++;
    cb_config_failures=0;pthread_mutex_unlock(&cb_config_lock);
    if (wakeup[1]>=0) {char byte=1;if (write(wakeup[1],&byte,1)<0) {}}
}
static void cb_network_state(int registered)
{
    int before=__atomic_exchange_n(&cb_registered,registered,__ATOMIC_RELAXED);
    if (registered && !before) cb_config_changed();
}

static int cb_read(struct cb_config *out)
{
    const char *path = cb_channel_path();
    FILE *file = fopen(path, "re");
    if (!file && errno==ENOENT) {
        const char *fallback=getenv("FLIP_CB_DEFAULT_CHANNELS");
        file=fopen(fallback?fallback:"/usr/share/flip/cb-default-channels","re");
    }
    if (!file) return -1;
    char line[64]; int count = 0, bad = 0;
    while (fgets(line, sizeof line, file)) {
        int from, to; char extra;
        if (line[0] == '\n' || line[0] == '#') continue;
        if (sscanf(line, "%d %d %c", &from, &to, &extra) != 2 || from < 0 || to > 65535 || from > to ||
            count == CB_RANGES_MAX) { bad = 1; break; }
        out[count++] = (struct cb_config){from, to, 0, 255, 1};
    }
    if (ferror(file)) bad=1;
    fclose(file);
    return bad ? -1 : count;
}

static int wait_response(struct request *r, int timeout);

static int cb_apply(int fd)
{
    if (!__atomic_load_n(&cb_sms_ready,__ATOMIC_RELAXED)) {
        const char error[]="ERROR SMS modem not ready\n";
        if (fd>=0) flip_write_all(fd,error,sizeof error-1);
        return 1;
    }
    pthread_mutex_lock(&cb_apply_lock);
    struct cb_config configs[CB_RANGES_MAX], *pointers[CB_RANGES_MAX];
    int count = cb_read(configs);
    if (count <= 0) {
        /* Never deactivate or narrow what the modem has because our input is missing. */
        const char error[] = "ERROR no alert channel table\n";
        if (fd>=0) flip_write_all(fd,error,sizeof error-1);
        pthread_mutex_unlock(&cb_apply_lock);return 1;
    }
    for (int i = 0; i < count; i++) pointers[i] = &configs[i];
    struct request set = {.kind = STATUS, .fd = -1}, activate = {.kind = STATUS, .fd = -1};
    set.serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
    ril->request(90, pointers, (size_t)count * sizeof pointers[0], &set, 0);
    int error = wait_response(&set, 70);
    if (!error) {
        activate.serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
        activate.integers[0] = 0;               /* 0 = activate */
        ril->request(91, activate.integers, sizeof(int), &activate, 0);
        error = wait_response(&activate, 70);
    }
    char reply[64];
    if (error) snprintf(reply, sizeof reply, "ERROR alert channels %d\n", error);
    else snprintf(reply, sizeof reply, "+FLIPCB: %d\nOK\n", count);
    if (fd>=0) flip_write_all(fd, reply, strlen(reply));
    event(error ? "ERROR alert channels not enabled" : "+FLIPALERT: channels enabled");
    pthread_mutex_unlock(&cb_apply_lock);
    return error;
}

static void *cb_config_work(void *unused)
{
    (void)unused;int error=cb_apply(-1);
    pthread_mutex_lock(&cb_config_lock);cb_config_running=0;
    if (!error) {cb_config_applied=cb_config_started;cb_config_failures=0;}
    else if (cb_config_started==cb_config_generation && ++cb_config_failures<4) cb_config_dirty=1;
    pthread_mutex_unlock(&cb_config_lock);
    if (wakeup[1]>=0) {char byte=1;if (write(wakeup[1],&byte,1)<0) {}}
    return NULL;
}
static void cb_config_pump(void)
{
    if (__atomic_load_n(&shutting_down,__ATOMIC_RELAXED) || !__atomic_load_n(&cb_sms_ready,__ATOMIC_RELAXED) || !ril->state || ril->state(0)!=10) return;
    pthread_mutex_lock(&cb_config_lock);
    if (!cb_config_dirty || cb_config_running) {pthread_mutex_unlock(&cb_config_lock);return;}
    cb_config_dirty=0;cb_config_running=1;cb_config_started=cb_config_generation;
    pthread_t worker;pthread_attr_t attr;pthread_attr_init(&attr);pthread_attr_setstacksize(&attr,128*1024);
    int error=pthread_create(&worker,&attr,cb_config_work,NULL);pthread_attr_destroy(&attr);
    if (!error) pthread_detach(worker);
    else {cb_config_running=0;cb_config_failures++;if (cb_config_failures<4) cb_config_dirty=1;}
    pthread_mutex_unlock(&cb_config_lock);
    if (error && wakeup[1]>=0) {char byte=1;if (write(wakeup[1],&byte,1)<0) {}}
}
static int cb_query(int fd)
{
    char line[256];pthread_mutex_lock(&cb_config_lock);
    int size=snprintf(line,sizeof line,"{\"generation\":%u,\"applied\":%u,\"running\":%d,\"pending\":%d,\"failures\":%d}\nOK\n",
        cb_config_generation,cb_config_applied,cb_config_running,cb_config_dirty,cb_config_failures);
    pthread_mutex_unlock(&cb_config_lock);return flip_write_all(fd,line,(size_t)size);
}

static int cb_save(const void *data, size_t size)
{
    static unsigned sequence;
    const unsigned char *bytes = data;
    if (!bytes || size < 6 || size > CB_PAGE_MAX) return 0;
    const char *directory = getenv("FLIP_CB_INBOX");
    if (!directory) directory = "/var/lib/flip/alerts";
    mkdir("/var/lib/flip", 0700);
    if (mkdir(directory, 0700) && errno != EEXIST) return 0;
    char path[512], temporary[512], hex[2 * CB_PAGE_MAX + 2];
    for (size_t i = 0; i < size; i++) snprintf(hex + 2 * i, 3, "%02X", bytes[i]);
    hex[2 * size] = '\n';
    if (snprintf(temporary, sizeof temporary, "%s/.page-XXXXXX", directory) >= (int)sizeof temporary ||
        snprintf(path, sizeof path, "%s/%ld-%lld-%u.cb", directory, (long)time(NULL), milliseconds(),
                 __atomic_fetch_add(&sequence, 1, __ATOMIC_RELAXED)) >= (int)sizeof path) return 0;
    int fd = mkostemp(temporary, O_CLOEXEC);
    if (fd < 0) return 0;
    int durable = !flip_write_all(fd, hex, 2 * size + 1) && !fsync(fd);
    close(fd);
    if (!durable || rename(temporary, path)) { unlink(temporary); return 0; }
    int directory_fd = open(directory, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    int ok=directory_fd>=0 && !fsync(directory_fd);
    if (directory_fd>=0) close(directory_fd);
    return ok;
}

static pthread_mutex_t cb_mutex=PTHREAD_MUTEX_INITIALIZER;
static int cb_running,cb_dirty,cb_failures;
static void cb_kick(void);
static void cb_finished(int status)
{
    pthread_mutex_lock(&cb_mutex);cb_running=0;
    if (!status) cb_failures=0;else cb_failures++;
    int again=cb_dirty || (status && cb_failures<4);
    pthread_mutex_unlock(&cb_mutex);
    if (status) event("ERROR alert processor failed; pages retained");
    else event("+FLIPALERT: processed");
    if (again) cb_kick();
}
static void cb_kick(void)
{
    pthread_mutex_lock(&cb_mutex);cb_dirty=1;
    if (cb_running) {pthread_mutex_unlock(&cb_mutex);return;}
    cb_running=1;cb_dirty=0;pthread_mutex_unlock(&cb_mutex);
    if (!spawn_hook_done("/usr/local/sbin/flip-alert-event",cb_finished)) cb_finished(-1);
}
static void cb_resume(void)
{
    const char *path=getenv("FLIP_CB_INBOX");if (!path) path="/var/lib/flip/alerts";
    DIR *directory=opendir(path);if (!directory) return;
    struct dirent *entry;int pending=0;
    while ((entry=readdir(directory))) {
        size_t n=strlen(entry->d_name);
        if (n>3 && !strcmp(entry->d_name+n-3,".cb")) {pending=1;break;}
    }
    closedir(directory);if (pending) cb_kick();
}
static void cb_received(const void *data, size_t size)
{
    if (!cb_save(data, size)) { event("ERROR alert page could not be saved"); return; }
    event("+FLIPALERT: page stored");
    cb_kick();
}

/* A data context the modem dropped or changed (URC 1010, RIL_UNSOL_DATA_CALL_LIST_CHANGED) is published by the one
 * owner of the context state files: `flip-data reconcile` (data_connection.reconcile) removes or rewrites
 * /run/flip-data-<role>.json, which flip-hotspotd and the other readers watch. Started only while such a file
 * exists (nothing to say otherwise); one run at a time, and changes during a run give exactly one more run. */
static pthread_mutex_t reconcile_lock = PTHREAD_MUTEX_INITIALIZER;
static int reconcile_running, reconcile_pending;
static void reconcile_start(void);

static void reconcile_done(int status)
{
    (void)status;                            /* a failed run leaves the files; the next change runs it again */
    pthread_mutex_lock(&reconcile_lock);
    int again = reconcile_pending;
    reconcile_pending = 0; reconcile_running = again;
    pthread_mutex_unlock(&reconcile_lock);
    if (again) reconcile_start();
}

#ifdef FLIP_RILD_HOST_TEST
static void *reconcile_gate(void *unused)    /* the child "runs" while FLIP_TEST_RECONCILE_GATE exists */
{
    (void)unused;
    const char *gate = getenv("FLIP_TEST_RECONCILE_GATE");
    while (gate && access(gate, F_OK) == 0) usleep(1000);
    reconcile_done(0);
    return NULL;
}
#endif

static void reconcile_start(void)
{
#ifdef FLIP_RILD_HOST_TEST
    event("TEST data reconcile started");
    pthread_t thread;
    if (!pthread_create(&thread, NULL, reconcile_gate, NULL)) { pthread_detach(thread); return; }
    reconcile_done(1);
#else
    char *const arguments[] = {"/usr/local/sbin/flip-data", "reconcile", NULL};
    if (!spawn_arguments_done(arguments, reconcile_done)) {
        event("ERROR data reconcile not started");
        pthread_mutex_lock(&reconcile_lock); reconcile_running = reconcile_pending = 0; pthread_mutex_unlock(&reconcile_lock);
    }
#endif
}

static int data_state_published(void)
{
    static const char *const roles[] = {"default", "mms", "dun"};
    char path[160];
    for (unsigned i = 0; i < sizeof roles / sizeof roles[0]; i++) {
#ifdef FLIP_RILD_HOST_TEST
        snprintf(path, sizeof path, "%s.data-%s.json", socket_path, roles[i]);
#else
        snprintf(path, sizeof path, "/run/flip-data-%s.json", roles[i]);
#endif
        if (access(path, F_OK) == 0) return 1;
    }
    return 0;
}

static void data_list_changed(void)
{
    if (!data_state_published()) return;
    pthread_mutex_lock(&reconcile_lock);
    int start = !reconcile_running;
    if (start) reconcile_running = 1; else reconcile_pending = 1;
    pthread_mutex_unlock(&reconcile_lock);
    if (start) reconcile_start();
}

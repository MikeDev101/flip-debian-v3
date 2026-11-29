/* SMS callback mode (text-to-911: after an emergency text the network keeps the phone
 * reachable for replies). Stock, in the operator library libmtk-rilop.so: modem
 * "+CIEV: 103,3" / "+CIEV: 103,0" -> URC 12004 enter / 12005 exit (no payload); user
 * exit is request 11013 (no payload) -> AT+SMEMEXIT=1. Only present when the operator
 * library is loaded (persist.vendor.operator.optr != "0", e.g. OP12).
 * Same shape as rild-ecbm.h; key "scbm". docs/telephony/N-sms-callback-mode.md */
static int scbm_active;

/* A fresh backend knows nothing about an earlier mode; the modem repeats the indication. */
__attribute__((constructor)) static void scbm_reset(void) { flip_device_publish("scbm", 0); flip_device_publish_number("scbm-ends", 0); }

static void scbm_changed(int active)
{
    pthread_mutex_lock(&mutex);
    int changed = scbm_active != active;
    scbm_active = active;
    /* stock Op12SCBMManager.handleEnterSCBM: every entry starts the 300 000 ms again (callback_timers) */
#ifdef FLIP_RILD_HOST_TEST
    long long exit_ms = getenv("FLIP_TEST_SCM_EXIT_MS") ? atoll(getenv("FLIP_TEST_SCM_EXIT_MS")) : 300000;
#else
    long long exit_ms = 300000;                   /* Op12SCBMManager DEFAULT_SCM_EXIT_TIMER_VALUE, no property */
#endif
    callback_set_locked(SCBM_TIMER, active ? milliseconds() + exit_ms : LLONG_MAX);
    pthread_mutex_unlock(&mutex);
    if (!changed) return;
    flip_device_publish("scbm", active);
    event(active ? "+FLIPSCBM: entered" : "+FLIPSCBM: exited");
}

/* AT+FLIPSCBM? -> state; AT+FLIPSCBM=0 -> ask the modem to leave (state changes on its URC). */
static int scbm_command(const char *argument, int fd)
{
    char reply[48];
    if (!strcmp(argument, "?")) {
        pthread_mutex_lock(&mutex); int active = scbm_active; pthread_mutex_unlock(&mutex);
        snprintf(reply, sizeof reply, "+FLIPSCBM: %d\nOK\n", active);
        flip_write_all(fd, reply, strlen(reply)); return 0;
    }
    if (strcmp(argument, "=0")) { const char e[] = "ERROR invalid callback mode request\n"; flip_write_all(fd, e, sizeof e - 1); return 1; }
    struct request r = {.kind = STATUS, .fd = -1};
    r.serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
    ril->request(11013, NULL, 0, &r, 0);
    int error = wait_response(&r, 70);
    if (error) snprintf(reply, sizeof reply, "ERROR callback mode %d\n", error); else snprintf(reply, sizeof reply, "OK\n");
    flip_write_all(fd, reply, strlen(reply));
    return error;
}

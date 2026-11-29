/* Emergency callback mode (after an emergency call the network may hold the phone
 * reachable for the dispatcher): stock URC 1024 enter / 1033 exit, request 99 to leave.
 * State is published like the other device inputs (key "ecbm") for the UI and for
 * policies that must not disturb it. docs/telephony/J-emergency-dial-abi.md */
#include "flip-device-state.h"
static int ecbm_active;
/* The phone leaves a callback mode itself, as stock does: ImsPhone for the emergency-call one (mExitEcmRunnable after
 * ecm_exit_timer, ro.cdma.ecmexittimer, default 300000 ms, the time stopped while a call is up and started again
 * when the calls end) and OP12's Op12SCBMManager for the SMS one (mExitScmRunnable 300000 ms after each entry, calls
 * or not). A wake lock is held while the time runs; when it runs out the lock is released and the exit asked once
 * (no retry in either stock manager); the mode stays published until the modem says it ended. The end is published
 * for the screen's countdown (/run/flip-device/<mode>-ends, wall-clock seconds; 0 while none runs). Main loop:
 * callback_timeout bounds the wait, callback_pump asks. */
struct callback_timer { long long due, published; const char *wake, *ends, *timed_out; int request; };
static struct callback_timer callback_timers[2] = {      /* guarded by mutex */
    {LLONG_MAX, -1, "flip-ecbm", "ecbm-ends", "+FLIPECBM: timed out", 99},
    {LLONG_MAX, -1, "flip-scbm", "scbm-ends", "+FLIPSCBM: timed out", 11013},
};
#define ECBM_TIMER (&callback_timers[0])
#define SCBM_TIMER (&callback_timers[1])
static long long ecbm_exit_ms(void)
{
#ifdef FLIP_RILD_HOST_TEST
    const char *value = getenv("FLIP_TEST_ECM_EXIT_MS");
#else
    extern int __system_property_get(const char *, char *);
    char buffer[92] = ""; const char *value = __system_property_get("ro.cdma.ecmexittimer", buffer) > 0 ? buffer : NULL;
#endif
    long long ms = value ? atoll(value) : 0;
    return ms > 0 && ms <= 86400000 ? ms : 300000;
}
static void callback_wake_lock(const struct callback_timer *t, int hold)
{
#ifdef FLIP_RILD_HOST_TEST
    char line[64]; snprintf(line, sizeof line, "TEST wake lock %s %s", t->wake, hold ? "on" : "off"); event(line);
#else
    int fd = open(hold ? "/sys/power/wake_lock" : "/sys/power/wake_unlock", O_WRONLY | O_CLOEXEC);
    if (fd >= 0) { if (write(fd, t->wake, strlen(t->wake)) != (ssize_t)strlen(t->wake)) event("ERROR callback mode wake lock"); close(fd); }
#endif
}
/* Mutex held. DUE: when to ask (LLONG_MAX: not running). The wake lock follows whether the time runs. */
static void callback_set_locked(struct callback_timer *t, long long due)
{
    int held = t->due != LLONG_MAX, hold = due != LLONG_MAX;
    t->due = due;
    if (held != hold) callback_wake_lock(t, hold);
    long long ends = hold ? (long long)time(NULL) + (due - milliseconds() + 999) / 1000 : 0;
    if (ends != t->published && !flip_device_publish_number(t->ends, ends)) t->published = ends;
}
/* Called with mutex held, whenever the mode or the call list changes: the time runs only in the mode, without calls. */
static void ecbm_timer_locked(int restart)
{
    if (!ecbm_active || __atomic_load_n(&calls_active, __ATOMIC_RELAXED)) callback_set_locked(ECBM_TIMER, LLONG_MAX);
    else if (restart || ECBM_TIMER->due == LLONG_MAX) callback_set_locked(ECBM_TIMER, milliseconds() + ecbm_exit_ms());
}
static int callback_timeout(int timeout)
{
    pthread_mutex_lock(&mutex);
    long long due = callback_timers[0].due < callback_timers[1].due ? callback_timers[0].due : callback_timers[1].due;
    pthread_mutex_unlock(&mutex);
    if (due == LLONG_MAX) return timeout;
    long long left = due - milliseconds(); if (left < 0) left = 0;
    return timeout < 0 || left < timeout ? (int)(left > INT_MAX ? INT_MAX : left) : timeout;
}
static void callback_pump(void)
{
    for (size_t i = 0; i < sizeof callback_timers / sizeof callback_timers[0]; i++) {
        struct callback_timer *t = &callback_timers[i];
        pthread_mutex_lock(&mutex);
        int now = t->due != LLONG_MAX && milliseconds() >= t->due;
        if (now) callback_set_locked(t, LLONG_MAX);     /* the lock released first, as stock */
        pthread_mutex_unlock(&mutex);
        if (!now || !ril) continue;
        struct request *r = calloc(1, sizeof *r);
        if (!r) { event("ERROR callback mode exit unavailable"); continue; }
        r->serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
        r->kind = CALLBACK_EXIT; r->fd = -1;
        event(t->timed_out);
        ril->request(t->request, NULL, 0, r, 0);
    }
}

/* A fresh backend (boot, RIL or modem restart, SIM change) knows nothing about an earlier
 * callback mode: the published state must not survive it. The modem repeats 1024 if the
 * mode is still active. */
__attribute__((constructor)) static void ecbm_reset(void) { flip_device_publish("ecbm", 0); flip_device_publish_number("ecbm-ends", 0); }

static void ecbm_changed(int active)
{
    pthread_mutex_lock(&mutex);
    int changed = ecbm_active != active;
    ecbm_active = active;
    if (changed) ecbm_timer_locked(1);
    pthread_mutex_unlock(&mutex);
    if (!changed) return;
    flip_device_publish("ecbm", active);
    event(active ? "+FLIPECBM: entered" : "+FLIPECBM: exited");
}

static int wait_response(struct request *r, int timeout);

/* AT+FLIPECBM? -> state; AT+FLIPECBM=0 -> ask the modem to leave (state changes on its URC). */
static int ecbm_command(const char *argument, int fd)
{
    char reply[48];
    if (!strcmp(argument, "?")) {
        pthread_mutex_lock(&mutex); int active = ecbm_active; pthread_mutex_unlock(&mutex);
        snprintf(reply, sizeof reply, "+FLIPECBM: %d\nOK\n", active);
        flip_write_all(fd, reply, strlen(reply)); return 0;
    }
    if (strcmp(argument, "=0")) { const char e[] = "ERROR invalid callback mode request\n"; flip_write_all(fd, e, sizeof e - 1); return 1; }
    struct request r = {.kind = STATUS, .fd = -1};
    r.serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
    ril->request(99, NULL, 0, &r, 0);
    int error = wait_response(&r, 70);
    if (error) snprintf(reply, sizeof reply, "ERROR callback mode %d\n", error); else snprintf(reply, sizeof reply, "OK\n");
    flip_write_all(fd, reply, strlen(reply));
    return error;
}

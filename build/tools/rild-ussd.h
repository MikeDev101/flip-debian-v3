/* Network service codes (USSD: balance, plan, carrier menus) and the local ringback indication.
 * Stock (docs/telephony/K-call-control-abi.md): request 29 SEND_USSD (C string) starts a session or answers
 * the network's question; request 30 CANCEL_USSD ends it; URC 1006 ON_USSD is char*[2] {type, text} with type
 * "0" final, "1" the network waits for an answer, "2" ended by the network, "3" other client answered,
 * "4" not supported, "5" timed out. URC 1029 RINGBACK_TONE int[1]: 1 = play the local ringback tone (the
 * network sends no audio while the other phone rings), 0 = stop. It carries no call id: as stock Telephony
 * (TelephonyConnection: "not foreground connection, skipping") it belongs to the outgoing call in setup, so it
 * is cleared as soon as no call is dialing or alerting (answered, ended, busy, failed; a held call does not keep
 * it for the next dial). Every change runs the call-audio owner (flip-call-event), which plays or stops the tone.
 *   AT+FLIPUSSD=<code or answer>   send;  AT+FLIPUSSD=   cancel;  AT+FLIPUSSD?   -> +FLIPUSSD: <0 idle|1 sent|2 answer wanted>
 * Cancel works while a send is still waiting for the radio: that send then answers "ERROR service code
 * cancelled". Replies carry no session identity, so after an accepted cancel they are discarded
 * ("+FLIPUSSD: discarded") while the cancelled send is unanswered and for 30 s after, or until the next code is
 * sent, whichever comes first; a reply of the old session that arrives after the next code was sent cannot be
 * told from the new answer. A new send is "busy" until the radio has answered the previous send AND cancel; a radio that
 * never answers a request ends the backend like every other request.
 * The network's text (a balance, an account detail) goes only to a private file for the UI: first line the
 * type, the rest the text exactly as received. The event stream carries "+FLIPUSSD: <type>,<bytes>" and never
 * the text. The file is removed when a new code is sent, so an old answer is never shown as the new one.
 * Nothing here polls; state is two integers. */
#include "../../tools/platform/atomic-file/flip_write_file.h"   /* the one durable file writer */
static int ussd_state;                  /* 0 idle, 1 request sent, 2 the network waits for an answer */
static int ussd_sending;                /* a send's RIL request has not been answered yet */
static int ussd_cancelled;              /* the radio accepted a cancel while that send was pending */
static time_t ussd_discard_until;       /* monotonic second until which replies after an accepted cancel belong to nobody */
static int ussd_busy, ussd_cancel_busy;  /* guarded by mutex, including admission */
static pthread_mutex_t ussd_submission=PTHREAD_MUTEX_INITIALIZER;
static int ringback_active;             /* atomic; the state above is guarded by mutex */
static pthread_mutex_t ringback_order = PTHREAD_MUTEX_INITIALIZER;   /* the radio and call-list threads publish in order */
static void spawn_hook(const char *path);

/* Serialize only admission + request submission, never the asynchronous wait.
 * This orders SEND before a following CANCEL, while still allowing CANCEL to
 * reach the RIL during the send wait. A pending cancel also excludes new sends. */
static int ussd_begin(int cancelling)
{
    pthread_mutex_lock(&ussd_submission);
    pthread_mutex_lock(&mutex);
    int busy=ussd_cancel_busy || (!cancelling && ussd_busy);
    if(!busy) {
        if(cancelling)ussd_cancel_busy=1;else ussd_busy=1;
    }
    pthread_mutex_unlock(&mutex);
    if(busy)pthread_mutex_unlock(&ussd_submission);
    return !busy; /* successful caller releases submission after request() */
}

/* How long after a cancel a reply of the cancelled session may still arrive. */
static int ussd_stray_seconds(void)
{
#ifdef FLIP_RILD_HOST_TEST
    const char *test = getenv("FLIP_TEST_USSD_STRAY");
    if (test && test[0] >= '1' && test[0] <= '9' && !test[1]) return test[0] - '0';
#endif
    return 30;
}
static time_t ussd_now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec; }

static int ussd_wait(int seconds)
{
#ifdef FLIP_RILD_HOST_TEST
    const char *test = getenv("FLIP_TEST_USSD_TIMEOUT");
    if (test && test[0] >= '1' && test[0] <= '9' && !test[1]) return test[0] - '0';
#endif
    return seconds;
}

/* 0 stored (also when only the final directory sync failed: the screen can read it, and it lives on a RAM
 * disk); -1 not stored: the caller reports it, a reply the screen will never get must not look delivered. */
static int ussd_store(int type, const char *text)
{
    const char *path = getenv("FLIP_USSD_FILE");
    char content[760];
    int length = snprintf(content, sizeof content, "%d\n%s", type, text);
    if (length < 0 || length >= (int)sizeof content) return -1;
    return flip_write_file(path ? path : "/run/flip/ussd", content, (size_t)length, 0600) == FLIP_WRITE_FAILED ? -1 : 0;
}

static void ussd_received(const void *data, size_t size)
{
    char *const *fields = data;
    if (!data || size < 2 * sizeof(char *) || !fields[0]) { event("ERROR malformed network service reply"); return; }
    int type = fields[0][0] >= '0' && fields[0][0] <= '5' && !fields[0][1] ? fields[0][0] - '0' : -1;
    if (type < 0) { event("ERROR malformed network service reply"); return; }
    char text[730] = "", line[48];                  /* 182 characters of UCS-2 are at most 546 UTF-8 bytes */
    if (fields[1]) snprintf(text, sizeof text, "%s", fields[1]);
    /* The reply carries no session identity. After the user cancelled, a reply that is still on its way must
     * neither reopen the session nor sit in the file where the next code's answer is expected. */
    pthread_mutex_lock(&mutex);
    int discard = ussd_cancelled || ussd_now() < ussd_discard_until;
    if (!discard) ussd_state = type == 1 ? 2 : 0;
    pthread_mutex_unlock(&mutex);
    if (discard) { event("+FLIPUSSD: discarded"); return; }
    int stored = ussd_store(type, text);
    snprintf(line, sizeof line, "+FLIPUSSD: %d,%zu", type, strlen(text));
    event(line);
    if (stored) event("ERROR network service reply could not be stored for display");
}

static int ussd_command(const char *argument, int fd)
{
    char reply[64];
    if (!strcmp(argument, "?")) {
        pthread_mutex_lock(&mutex); int state = ussd_state; pthread_mutex_unlock(&mutex);
        snprintf(reply, sizeof reply, "+FLIPUSSD: %d\nOK\n", state);
        flip_write_all(fd, reply, strlen(reply)); return 0;
    }
    if (argument[0] != '=') { const char e[] = "ERROR invalid service code\n"; flip_write_all(fd, e, sizeof e - 1); return 1; }
    const char *code = argument + 1;
    size_t length = strlen(code);
    if (!length) {
#ifdef FLIP_RILD_HOST_TEST
        event("TEST service cancel entered");
#endif
        /* Cancel has its own request record and its own guard, so Back or Home reaches the radio while a send
         * is still waiting for its answer. The records are static: a late callback always finds its own. */
        static struct request c;
        if (!ussd_begin(1)) { const char e[] = "ERROR service code busy\n"; flip_write_all(fd, e, sizeof e - 1); return 1; }
        memset(&c, 0, sizeof c); c.kind = STATUS; c.fd = -1;
        c.serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
        ril->request(30, NULL, 0, &c, 0);
        pthread_mutex_unlock(&ussd_submission);
        int error = wait_response(&c, ussd_wait(30));
        pthread_mutex_lock(&mutex);
        if (!error) {
            ussd_state = 0; ussd_discard_until = ussd_now() + ussd_stray_seconds();
            if (ussd_sending) ussd_cancelled = 1;
        } /* A refused cancel must preserve the known session, including a menu. */
        ussd_cancel_busy=0;
        pthread_mutex_unlock(&mutex);
        if (error) snprintf(reply, sizeof reply, "ERROR service code %d\n", error); else snprintf(reply, sizeof reply, "OK\n");
        flip_write_all(fd, reply, strlen(reply));
        return error;
    }
    int valid = length <= 182;
    for (size_t i = 0; valid && i < length; i++) if ((unsigned char)code[i] < 0x20 || code[i] == '"') valid = 0;
    if (!valid) { const char e[] = "ERROR invalid service code\n"; flip_write_all(fd, e, sizeof e - 1); return 1; }
    static struct request r;                        /* one send at a time; busy until the radio answered it */
    if (!ussd_begin(0)) { const char e[] = "ERROR service code busy\n"; flip_write_all(fd, e, sizeof e - 1); return 1; }
    memset(&r, 0, sizeof r); r.kind = STATUS; r.fd = -1;
    r.serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
    snprintf(r.command, sizeof r.command, "%s", code);
    pthread_mutex_lock(&mutex);
    int before = ussd_state; ussd_state = 1; ussd_sending = 1; ussd_cancelled = 0; ussd_discard_until = 0;
    pthread_mutex_unlock(&mutex);
    if (before != 2) { const char *path = getenv("FLIP_USSD_FILE"); unlink(path ? path : "/run/flip/ussd"); }   /* a new session */
    ril->request(29, r.command, sizeof(char *), &r, 0);      /* stock dispatchString */
    pthread_mutex_unlock(&ussd_submission);
    int error = wait_response(&r, ussd_wait(70));
    pthread_mutex_lock(&mutex);
    int cancelled = ussd_cancelled;
    ussd_sending = 0; ussd_cancelled = 0;
    if (cancelled) ussd_discard_until = ussd_now() + ussd_stray_seconds();     /* its reply may follow its answer */
    /* Still "sent" means no cancel and no reply changed it: a refused send goes back to where it was. */
    if (error && ussd_state == 1) ussd_state = before == 2 ? 2 : 0;
    ussd_busy=0;
    pthread_mutex_unlock(&mutex);
    if (cancelled) { error = 1; snprintf(reply, sizeof reply, "ERROR service code cancelled\n"); }
    else if (error == DIAL_GUARD_RIL_ERROR) snprintf(reply, sizeof reply, "%s", DIAL_GUARD_REPLY);
    else if (error) snprintf(reply, sizeof reply, "ERROR service code %d\n", error);
    else snprintf(reply, sizeof reply, "OK\n");
    flip_write_all(fd, reply, strlen(reply));
    return error;
}

/* A fresh backend has no call, so no tone. */
__attribute__((constructor)) static void ringback_reset(void) { flip_device_publish("ringback", 0); }

/* Returns 1 when the state changed. run_owner: start the call-audio owner here (the call-list path starts it
 * itself after publishing the list). */
static int ringback_changed(int active, int run_owner)
{
    pthread_mutex_lock(&ringback_order);
    int changed = __atomic_exchange_n(&ringback_active, active, __ATOMIC_ACQ_REL) != active;
    if (changed) {
        flip_device_publish("ringback", active);
        event(active ? "+FLIPRINGBACK: 1" : "+FLIPRINGBACK: 0");
    }
    pthread_mutex_unlock(&ringback_order);
    if (changed && run_owner) spawn_hook("/usr/local/sbin/flip-call-event");
    return changed;
}

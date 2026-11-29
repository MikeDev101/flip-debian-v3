/* Call actions, each for one call named by its identity (below), never by a bare index:
 *   AT+FLIPEND=<identity>     end it: the only call listed with ATH; one of several with AT+CHLD=1<index>
 *   AT+FLIPANSWER=<identity>  answer it while it rings or waits (ATA); refused while another call is active
 *   AT+FLIPHOLD=<identity>    hold it while active: request 2084 HOLD_CALL, int[1] call id
 *   AT+FLIPRESUME=<identity>  take it back while held: request 2085 RESUME_CALL, int[1] call id
 * Every call on this handset is VoLTE (IMS). Stock controls an IMS call one call at a time, by its call id, from
 * MTK's IMS service: hold and resume are MtkRadioExImpl::controlCall
 * -> 2084/2085 int[1], which the RIL turns into AT+ECCTRL=<id>,131/132; a hang-up is request 12 int[1], which the
 * RIL turns into AT+CHLD=1<id>. Swapping is hold then resume, answering a waiting call is hold then answer: two
 * actions, each confirmed by the call list before the next (ImsPhoneCallTracker), so the caller sequences them.
 * Request 12 from this client crashed the RIL on a connected VoLTE call (on the phone), so an end is
 * the modem command that request 12 issues, sent as AT, as ATH has always been. The call id sent is the +CLCC
 * index, taken to be the modem's call id (+ECPI; not yet confirmed on the handset). The GSM requests behind
 * AT+CHLD (13/14/15/16/52/72) answered OK without acting on a VoLTE call (request 15, on the phone), so
 * AT+CHLD from a client is refused: no fake OK.
 * A refused action sends nothing. Hold and resume are one at a time and not during a key tone ("busy"). After an
 * action the call list is read again; on success the reply comes only after that list is published, so whoever
 * reads the list next (the call-audio hook) sees the result. Whether a VoLTE call is held comes from the RIL's
 * call-progress indication, never from +CLCC (below, "IMS hold state").
 * URC 1011 SUPP_SVC_NOTIFICATION (the network telling about this call: forwarded, waiting at the far end, put
 * on hold or resumed by the other party, joined to a conference) becomes "+FLIPSSN: <type>,<code>"; the number
 * it may carry is not written anywhere. */
static void request_refresh(unsigned flags);
static int command(const char *text, int fd);
static int flight_reply(int fd, const char *text);
static int indication_number(const char *value, int *out);

/* Which call an action is for. Every call this adapter lists has an identity, "<run>.<sequence>": RUN is 16 hex
 * digits drawn at random when the adapter starts (a restarted adapter, or another boot, never repeats an identity),
 * SEQUENCE counts the calls of this run. The identity is published in the event journal as
 * "+FLIPCALLID: <index>,<identity>" right before every "+FLIPCALL:" line of that call (flip-rild.c publish_calls),
 * so it is carried by the records themselves, not by where they are: it survives the journal's rotation
 * (flip-journal.h), and a record that left both files can never be confused with another one. The interface
 * (apps.c) and the call log (call_store.py) take the identity from that line. A listed index is a new call when it
 * was not listed before or its number changed; an index no longer listed has ended. AT+FLIPEND=<identity> and
 * AT+FLIPANSWER=<identity> act only on that call while it is still listed, so an action for a call that has ended
 * never reaches the next call on the same index: "ERROR call ended", and nothing is sent to the radio. The list is
 * the one last published (as stock's GsmCdmaCallTracker acts on its last poll). Guarded by mutex. */
#define CALL_IDENTITY_RUN 16
/* STATE is the state published (below); UNKNOWN: a VoLTE call whose hold state this run never saw (published held). */
static struct { char identity[32], number[64]; int state; bool ims, unknown; } live_call[33];  /* by +CLCC index 1..32 */
static void call_identity_new(char *out, size_t size)                             /* mutex held */
{
    /* the run: this backend's lifetime token, drawn when it started (flip-rild.c backend_instance_init) */
    _Static_assert(sizeof backend_instance == CALL_IDENTITY_RUN + 1, "call identity run is the backend token");
    static unsigned sequence;
    if (++sequence > 999999999u) sequence = 1;
    snprintf(out, size, "%s.%u", backend_instance, sequence);
}
static bool call_fresh(int x, const char *number)    /* mutex held: listed X with NUMBER is not the call listed before */
{
    return !live_call[x].identity[0] || (number[0] && live_call[x].number[0] && strcmp(number, live_call[x].number));
}

/* IMS hold state. The modem's +CLCC lists a VoLTE call it holds as active (stat 0, seen on the phone before and
 * after a hold the network confirmed), and stock never asks it: its RIL answers GET_CURRENT_CALLS with an empty
 * list while an IMS call exists (RmcCallControlCommonRequestHandler::requestGetCurrentCalls, "cs poll call returns
 * empty when ims call exists"), and MTK's IMS service takes each call's state from URC 3031 CALL_INFO_INDICATION
 * (RFX 52064, the modem's +ECPI as char *[10]: [0] call id, [1] message, [5] call mode; ImsCallSessionProxy:
 * 131 held -> callSessionHeld, 132 active -> callSessionResumed, 133 disconnected; 0 incoming and 130 dialled are
 * a new call on that id; 135/136, held/resumed by the far end, are not this phone's hold). The RIL forwards 3031
 * only for IMS calls (RtcCallController::onHandleUrc, call mode 20-39), the same mode +CLCC shows (20 on the
 * handset). So a call is IMS when +CLCC lists it in mode 20-39 or a 3031 named its id; it is published held (1)
 * while 3031 last said 131, and a hold or resume is done only when 3031 says so. A call first listed connected
 * whose id no 3031 named in this run (the adapter restarted mid-call) has an unknown hold state: it is published
 * held, never active, and both hold and resume may be tried; the indication that confirms one makes it known.
 * Other calls (2G/3G) keep +CLCC's state. By call id 1..32, the +CLCC index (README: not yet seen on the handset). */
#define IMS_HELD 131
#define IMS_ACTIVE 132
#define IMS_GONE 133
static struct { bool seen, held; unsigned changes; } ims_call[33];
static void callctl_progress(const void *data, size_t size)
{
    const char *const *fields = data; int id, message;
    if (!data || size < 2 * sizeof(char *) || size % sizeof(char *) || !indication_number(fields[0], &id) ||
        id < 1 || id > 32 || !indication_number(fields[1], &message)) { event("ERROR malformed call progress indication"); return; }
    bool hold = message == IMS_HELD || message == IMS_ACTIVE || message == IMS_GONE;
    pthread_mutex_lock(&mutex);
    if (hold || message == 0 || message == 130) ims_call[id].held = message == IMS_HELD;
    if (hold) ims_call[id].changes++;
    ims_call[id].seen = message != IMS_GONE;
    pthread_cond_broadcast(&completed);
    pthread_mutex_unlock(&mutex);
    if (hold) request_refresh(16);
}
/* The state to publish for call X that +CLCC lists in STATE and MODE; sets *IMS and *UNKNOWN. Mutex held. */
static int call_state(int x, int state, int mode, const char *number, bool *ims, bool *unknown)
{
    *ims = (mode >= 20 && mode < 40) || ims_call[x].seen;
    *unknown = false;
    if (!*ims || (state != 0 && state != 1)) return state;
    *unknown = !ims_call[x].seen && (call_fresh(x, number) || live_call[x].unknown);
    return *unknown || ims_call[x].held ? 1 : 0;
}

static int live_call_index(const char *identity, bool ringing)                    /* mutex held; 0: not listed */
{
    if (!identity[0] || strlen(identity) >= sizeof live_call[0].identity) return 0;
    for (int x = 1; x <= 32; x++)
        if (!strcmp(live_call[x].identity, identity) && (!ringing || live_call[x].state == 4 || live_call[x].state == 5)) return x;
    return 0;
}
static bool call_identity_valid(const char *text)                    /* 16 lowercase hex digits, '.', 1-9 digits */
{
    if (strspn(text, "0123456789abcdef") != CALL_IDENTITY_RUN || text[CALL_IDENTITY_RUN] != '.') return false;
    size_t n = strspn(text + CALL_IDENTITY_RUN + 1, "0123456789");
    return n >= 1 && n <= 9 && !text[CALL_IDENTITY_RUN + 1 + n];
}

enum call_action { CALL_END, CALL_ANSWER, CALL_HOLD, CALL_RESUME };
/* Reads the list again (published before this returns); false when call INDEX is no longer the call IDENTITY names. */
static bool callctl_relisted(int index, const char *identity, int *state)
{
    command("AT+CLCC", -1);
    pthread_mutex_lock(&mutex);
    bool same = !strcmp(live_call[index].identity, identity); *state = live_call[index].state;
    pthread_mutex_unlock(&mutex);
    return same;
}
/* Hold (HOLD) or resume call INDEX, named IDENTITY: request 2084/2085 int[1] {call id}. 0 done, -1 the call ended,
 * -2 not done, > 0 the RIL's error. The RIL answers a VoLTE hold only after the modem's +ECCTRL result (its "+CME
 * ERROR: 1001" means "accepted, result follows": RtcCallController::handleAsyncCallControlResponse keeps the request
 * on its internal 502, handleAsyncCallControlResult answers it); the call's 3031 usually comes first (handset:
 * +ECPI 131, then +ECCTRL). Done means, for an IMS call, that its first 131/132/133 since CHANGES (counted before
 * the request was sent) says held/active, within 5 s of the reply (stock: callSessionHeld/Resumed come only from
 * it); for another call, that +CLCC shows it. An acknowledged request is never taken for a done one. */
static int callctl_hold(const char *identity, int index, bool hold, bool ims, unsigned changes)
{
    static struct request r;                     /* a RIL timeout ends the backend in wait_response: never on the stack */
    memset(&r, 0, sizeof r); r.kind = STATUS; r.fd = -1; r.integers[0] = index;
    r.serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
    ril->request(hold ? 2084 : 2085, r.integers, sizeof(int), &r, 0);
    int error = wait_response(&r, 30), state;
    if (error) return error;
    if (ims) {
        long long deadline = milliseconds() + 5000;
        struct timespec until = {.tv_sec = deadline / 1000, .tv_nsec = (deadline % 1000) * 1000000};
        pthread_mutex_lock(&mutex);
        while (ims_call[index].changes == changes && !pthread_cond_timedwait(&completed, &mutex, &until)) {}
        bool done = ims_call[index].changes != changes && ims_call[index].seen && ims_call[index].held == hold;
        pthread_mutex_unlock(&mutex);
        return !callctl_relisted(index, identity, &state) ? -1 : done ? 0 : -2;
    }
    for (int tries = 0;; tries++) {
        if (!callctl_relisted(index, identity, &state)) return -1;
        if (state == (hold ? 1 : 0)) return 0;
        if (tries >= 10) return -2;
        usleep(500000);
    }
}

/* The identity is checked first, so an action never reaches another call: one that has ended gets "ERROR call
 * ended" and nothing is sent to the radio. The list is the one last published (as stock acts on its last poll). */
static int callctl_identified(const char *identity, enum call_action action, int fd)
{
    if (!call_identity_valid(identity)) return flight_reply(fd, "ERROR invalid call\n");
    bool request = action == CALL_HOLD || action == CALL_RESUME;
    pthread_mutex_lock(&mutex);
    dtmf_retire();
    int index = live_call_index(identity, action == CALL_ANSWER), listed = 0, other_active = 0;
    for (int x = 1; x <= 32; x++)                                /* a call whose hold state is unknown may be active */
        if (live_call[x].identity[0]) { listed++; other_active += x != index && (live_call[x].state == 0 || live_call[x].unknown); }
    bool unknown = index && live_call[index].unknown, ims = index && live_call[index].ims;
    const char *refused = !index ? "ERROR call ended\n" :
        action == CALL_ANSWER && other_active ? "ERROR other call active\n" :
        action == CALL_HOLD && live_call[index].state != 0 && !unknown ? "ERROR call not active\n" :
        action == CALL_RESUME && live_call[index].state != 1 && !unknown ? "ERROR call not held\n" :
        request && (voice_action_busy || dtmf_index) ? "ERROR call action busy\n" :
        action == CALL_END && listed > 1 && index > 9 ? "ERROR invalid call\n" : NULL;   /* AT+CHLD=1x: one digit */
    if (request && !refused) voice_action_busy = true;
    unsigned changes = index ? ims_call[index].changes : 0;     /* an indication from now on, even before the reply */
    pthread_mutex_unlock(&mutex);
    if (refused) return flight_reply(fd, refused);
    int error;
    if (request) {
        error = callctl_hold(identity, index, action == CALL_HOLD, ims, changes);
        pthread_mutex_lock(&mutex); voice_action_busy = false; pthread_mutex_unlock(&mutex);
        if (error <= 0) return flight_reply(fd, !error ? "OK\n" : error == -1 ? "ERROR call ended\n" :
                                                action == CALL_HOLD ? "ERROR hold failed\n" : "ERROR resume failed\n");
    } else {
        char text[24] = "ATA";
        if (action == CALL_END && listed > 1) snprintf(text, sizeof text, "AT+CHLD=1%d", index);
        else if (action == CALL_END) snprintf(text, sizeof text, "ATH");
        error = command(text, -1);
        if (!error) { command("AT+CLCC", -1); return flight_reply(fd, "OK\n"); }
    }
    request_refresh(16); char reply[32]; snprintf(reply, sizeof reply, "ERROR RIL %d\n", error); return flight_reply(fd, reply);
}

static void callctl_notification(const void *data, size_t size)
{
    /* AOSP RIL_SuppSvcNotification: { int notificationType, code, index, type; char *number; } */
    const int *fields = data;
    if (!data || size < 4 * sizeof(int) + sizeof(char *)) { event("ERROR malformed call notification"); return; }
    int type = fields[0], code = fields[1];
    if ((type != 0 && type != 1) || code < 0 || code > (type ? 10 : 8)) { event("ERROR malformed call notification"); return; }
    char line[32]; snprintf(line, sizeof line, "+FLIPSSN: %d,%d", type, code);
    event(line);
}

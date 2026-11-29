/* Airplane mode in the radio adapter: AT+FLIPRADIO, the boot gate, emergency exit and the outbound fence.
 * Design and stock trace: docs/ui/flight-mode.md, tools/platform/flight-mode/README.md.
 *
 * Stock: RadioManager writes persist.vendor.radio.airplane.mode.on inside the RIL process
 * (MtkRadioExImpl::setVendorSetting(8)) before it switches RF with RIL 23 {power, forEcc, preEcc}; the vendor
 * library's own power-on (bootupSetRadioPower) is skipped while that property is "true". RadioOnHelper leaves
 * airplane mode and powers RF with forEcc before an emergency dial.
 *
 * Here the saved choice is /etc/flip/flight_mode (one decimal, written durably by its owners: the Settings
 * screen, flip-flight, and this adapter for an emergency call). This adapter mirrors it into the property
 * before the vendor library starts, so the two can never disagree after a power cut, crash or modem reset.
 * While the choice is saved, or RF is held off here, ordinary dials, texts, data and service codes are refused
 * ("ERROR airplane mode"); emergency dials go through the exact classifier and request 151 as before. */
#include "../../tools/platform/settings/flip_read_setting.h"
#include "../../tools/platform/atomic-file/flip_write_file.h"

#ifdef FLIP_RILD_HOST_TEST
enum { FLIGHT_POWER_MS = 400, FLIGHT_STEP_MS = 300 };
#else
enum { FLIGHT_POWER_MS = 15000, FLIGHT_STEP_MS = 5000 };
#endif
/* One radio power change at a time. Taken before mutex, never while holding it. */
static pthread_mutex_t flight_lock = PTHREAD_MUTEX_INITIALIZER;
static bool flight_off;                 /* guarded by mutex: RF held off for airplane mode */
/* Process-lifetime tokens: a late vendor reply always finds its own record; one is reused only when complete. */
static struct request flight_power_token, flight_step_token;

static const char *flight_path(void)
{
#ifdef FLIP_RILD_HOST_TEST
    static char path[160];
    if (!path[0]) snprintf(path, sizeof path, "%s", getenv("FLIP_TEST_FLIGHT_FILE") ? getenv("FLIP_TEST_FLIGHT_FILE") : "");
    if (!path[0]) snprintf(path, sizeof path, "%s.flight_mode", socket_path);
    return path;
#else
    return "/etc/flip/flight_mode";
#endif
}
static bool flight_saved(void) { return flip_read_setting_int(flight_path(), 0) == 1; }

static int flight_property(bool on)
{
    const char *value = on ? "true" : "false";
#ifdef FLIP_RILD_HOST_TEST
    if (getenv("FLIP_TEST_FLIGHT_PROPERTY_FAIL")) return -1;
    char path[160]; snprintf(path, sizeof path, "%s.props", socket_path);
    event(on ? "TEST airplane property true" : "TEST airplane property false");
    FILE *f = fopen(path, "a");
    if (!f) return -1;
    fprintf(f, "persist.vendor.radio.airplane.mode.on=%s\n", value);
    return fclose(f) ? -1 : 0;
#else
    extern int __system_property_set(const char *, const char *);
    return __system_property_set("persist.vendor.radio.airplane.mode.on", value) ? -1 : 0;
#endif
}

/* Ordinary outbound requests are refused while airplane mode is saved or RF is held off here. */
static bool flight_fenced(void)
{
    pthread_mutex_lock(&mutex); bool held = flight_off; pthread_mutex_unlock(&mutex);
    return held || flight_saved();
}
static bool flight_outbound(const char *text)
{
    if (!strncasecmp(text, "ATD", 3) || !strncmp(text, "AT+CMGS=", 8) || !strncmp(text, "AT+FLIPDATA=", 12) ||
        (!strncmp(text, "AT+FLIPUSSD=", 12) && text[12]) || !strncmp(text, "AT+FLIPSS=", 10)) return true;   /* call settings ask the network */
    /* A raw power-on would bypass this adapter's state; switching off stays allowed. */
    if (!strncasecmp(text, "AT+EFUN=", 8)) return strcmp(text + 8, "0") != 0;
    if (!strncasecmp(text, "AT+CFUN=", 8)) return !(text[8] == '0' || text[8] == '4') || (text[9] && text[9] != ',');
    return false;
}

/* Claim a token; false while the vendor still holds it from a request that timed out. */
static bool flight_claim(struct request *r, int kind)
{
    pthread_mutex_lock(&mutex);
    bool free_token = !r->serial || r->completed;
    if (free_token) {
        memset(r, 0, sizeof *r); r->kind = kind; r->fd = -1;
        r->serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
    }
    pthread_mutex_unlock(&mutex);
    return free_token;
}

/* RIL 23 and the vendor's own state, which follows it (state-change URCs wake this as in boot_radio). */
static int flight_power(bool on, bool emergency)
{
    struct request *r = &flight_power_token;
    if (!flight_claim(r, RADIO_POWER)) return EBUSY;
    long long deadline = milliseconds() + FLIGHT_POWER_MS;
    request_radio_power(r, on, emergency);
    int error = wait_deadline(r, deadline);
    if (error || !ril->state) return error;
    struct timespec until = {.tv_sec = deadline / 1000, .tv_nsec = (deadline % 1000) * 1000000};
    pthread_mutex_lock(&mutex);
    while (ril->state(0) != (on ? 10 : 0))
        if (pthread_cond_timedwait(&completed, &mutex, &until) == ETIMEDOUT) { error = EIO; break; }
    pthread_mutex_unlock(&mutex);
    return error;
}

/* Bounded, best effort; RF off ends what these leave behind. Literal codes keep the dial guard's audit exact. */
static void flight_step(int which)
{
    struct request *r = &flight_step_token;
    if (!flight_claim(r, STATUS)) { event("ERROR airplane mode step busy"); return; }
    if (which == 0) ril->request(2019, NULL, 0, r, 0);        /* end every call, CS or IMS (stock hangupAndPowerOff) */
    else if (which == 1) ril->request(99, NULL, 0, r, 0);     /* leave emergency callback mode */
    else ril->request(11013, NULL, 0, r, 0);                  /* leave text callback mode */
    int error = wait_deadline(r, milliseconds() + FLIGHT_STEP_MS);
    if (error) {
        char line[64]; snprintf(line, sizeof line, "ERROR airplane mode step %d failed error=%d", which, error);
        event(line);
    }
}

static int flight_reply(int fd, const char *text)
{
    if (fd >= 0) flip_write_all(fd, text, strlen(text));
    return strcmp(text, "OK\n") != 0;
}

/* AT+FLIPRADIO? -> "+FLIPRADIO: <rf>,<airplane>,<blocker>": rf 1 on, 0 off, 2 unavailable; airplane 1 while
 * ordinary outbound requests are refused; blocker 1 an emergency call, 2 a callback mode (=0 alone is refused). */
static int flight_query(int fd)
{
    int state = ril->state ? ril->state(0) : 1;
    pthread_mutex_lock(&mutex);
    int blocker = emergency_dial_pending || emergency_call_listed || emergency_call_up ? 1 : ecbm_active || scbm_active ? 2 : 0;
    pthread_mutex_unlock(&mutex);
    char line[48];
    snprintf(line, sizeof line, "+FLIPRADIO: %d,%d,%d\nOK\n", state == 10 ? 1 : state == 0 ? 0 : 2, flight_fenced(), blocker);
    if (fd >= 0) flip_write_all(fd, line, strlen(line));
    return 0;
}

/* AT+FLIPRADIO=0 (or =0,1: leave a callback mode first, after the person confirmed it). Never during an
 * emergency call: stock PhoneGlobals refuses airplane mode then. Calls end, then RF goes off with SIM and modem
 * kept (AT+EFUN=0 in the vendor library), so the SIM and the emergency list stay available. */
static int flight_enter(bool leave_callback, int fd)
{
    pthread_mutex_lock(&flight_lock);
    pthread_mutex_lock(&mutex);
    const char *refusal = emergency_dial_pending || emergency_call_listed || emergency_call_up ?
        "ERROR emergency call active\n" : !leave_callback && (ecbm_active || scbm_active) ? "ERROR callback mode active\n" : NULL;
    if (!refusal) flight_off = true;                       /* the fence goes up before anything changes */
    int callback = ecbm_active, text_callback = scbm_active, calls = calls_active;
    pthread_mutex_unlock(&mutex);
    if (refusal) { pthread_mutex_unlock(&flight_lock); return flight_reply(fd, refusal); }
    event("+FLIPRADIO: airplane mode on");
    int unsaved = flight_property(true);
    if (callback) flight_step(1);
    if (text_callback) flight_step(2);
    if (calls) flight_step(0);
    int state = ril->state ? ril->state(0) : 10;
    int error = state == 1 ? ENODEV : flight_power(false, false);
    if (!error) { pthread_mutex_lock(&mutex); radio_lost_locked(); pthread_mutex_unlock(&mutex); }
    pthread_mutex_unlock(&flight_lock);
    char line[80]; snprintf(line, sizeof line, "+FLIPRADIO: airplane mode radio off error=%d property=%d", error, unsaved);
    event(line);
    return flight_reply(fd, error == ENODEV ? "ERROR radio unavailable\n" : error ? "ERROR radio did not turn off\n" :
                            unsaved ? "ERROR airplane setting not saved\n" : "OK\n");
}

/* AT+FLIPRADIO=1. The fence stays up until RF is confirmed on. */
static int flight_leave(int fd)
{
    pthread_mutex_lock(&flight_lock);
    int unsaved = flight_property(false);
    int state = ril->state ? ril->state(0) : 10;
    int error = state == 1 ? ENODEV : flight_power(true, false);
    if (!error) { pthread_mutex_lock(&mutex); flight_off = false; pthread_mutex_unlock(&mutex); }
    pthread_mutex_unlock(&flight_lock);
    char line[80]; snprintf(line, sizeof line, "+FLIPRADIO: airplane mode radio on error=%d property=%d", error, unsaved);
    event(line);
    return flight_reply(fd, error == ENODEV ? "ERROR radio unavailable\n" : error ? "ERROR radio did not turn on\n" :
                            unsaved ? "ERROR airplane setting not saved\n" : "OK\n");
}

static int flight_command(const char *argument, int fd)
{
    if (!strcmp(argument, "?")) return flight_query(fd);
    if (!strcmp(argument, "=0") || !strcmp(argument, "=0,1")) return flight_enter(argument[2] == ',', fd);
    if (!strcmp(argument, "=1")) return flight_leave(fd);
    return flight_reply(fd, "ERROR invalid airplane mode request\n");
}

/* Before an emergency dial (ecc_dispatch): as stock RadioOnHelper, leave airplane mode and power RF for the
 * emergency (RIL 23 {1,1,1}). The dial is attempted whatever happens here; the modem decides. */
static void flight_for_emergency(void)
{
    pthread_mutex_lock(&mutex); bool held = flight_off; pthread_mutex_unlock(&mutex);
    bool saved = flight_saved();
    int state = ril->state ? ril->state(0) : 10;
    if (!held && !saved && state != 0) return;
    pthread_mutex_lock(&flight_lock);
    event("+FLIPRADIO: airplane mode off for an emergency call");
#ifdef FLIP_RILD_HOST_TEST
    if (saved && flip_write_file(flight_path(), "0\n", 2, 0600) == FLIP_WRITE_FAILED)
        event("ERROR airplane setting not cleared");
#else
    /* the saved choice is a setting in /etc: written by flip-flight through flip-hookd, durably, before RF goes on
     * (this adapter runs as stock's radio user; docs/platform/privileges.md) */
    char *const clear[] = {"/usr/local/sbin/flip-flight", "emergency-off", NULL};
    if (saved && hook_run(clear) != 0) event("ERROR airplane setting not cleared");
#endif
    if (flight_property(false)) event("ERROR airplane property not saved");
    int error = state == 1 ? ENODEV : flight_power(true, true);
    if (!error) { pthread_mutex_lock(&mutex); flight_off = false; pthread_mutex_unlock(&mutex); }
    pthread_mutex_unlock(&flight_lock);
    char line[80]; snprintf(line, sizeof line, "+FLIPRADIO: emergency radio on error=%d", error);
    event(line);
    if (held || saved) {
        /* Wi-Fi and Bluetooth come back as on any exit, after the dial (not before it). */
        char *const restore[] = {"/usr/local/sbin/flip-flight", "apply", NULL};
        event("+FLIPRADIO: airplane mode restore requested");
        spawn_arguments(restore);
    }
}

/* Backend start, before the vendor library: the saved choice holds RF off and is mirrored into the property
 * the vendor's own boot power-on reads. */
static bool flight_boot(void)
{
    bool saved = flight_saved();
    pthread_mutex_lock(&mutex); flight_off = saved; pthread_mutex_unlock(&mutex);
    if (flight_property(saved)) event("ERROR airplane property not saved");
    if (saved) event("+FLIPRADIO: airplane mode kept from the saved setting");
    return saved;
}

/* Network time and zone: stock RIL URC 1008 ("yy/mm/dd,hh:mm:ss+tz,dst") and the serving
 * network's country are handed to the short-lived flip-nitz helper (tools/telephony/nitz).
 * Nothing here polls; state is two integers and two short strings, and it starts
 * empty again when the backend restarts after a modem reset. */
#include "../../tools/telephony/nitz/nitz_parse.h"   /* the one NITZ parser, shared with the helper */
static int nitz_mcc;                    /* serving MCC from RIL 21; 0 = unknown */
static long long nitz_last_ms;          /* boot-time clock (counts suspend): when the last signal was accepted */
static long long nitz_last_utc;         /* the UTC that signal carried */
static char nitz_last_offset[16];
static char nitz_last_value[64];        /* that signal, for one replay when the country becomes known */
static void spawn_arguments(char *const arguments[]);

static long long nitz_clock(void)
{
    struct timespec t;
    clock_gettime(CLOCK_BOOTTIME, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

/* The system clock in seconds; the host test sets it (AT+TESTCLOCK) because a test cannot change the real one. */
#ifdef FLIP_RILD_HOST_TEST
static long long nitz_test_clock;
#endif
static long long nitz_system_clock(void)
{
#ifdef FLIP_RILD_HOST_TEST
    if (nitz_test_clock) return nitz_test_clock;
#endif
    struct timespec t;
    clock_gettime(CLOCK_REALTIME, &t);
    return t.tv_sec;
}

/* text NULL = country-only rule. age_ms = how long ago the network said `text`. */
static void nitz_run(const char *text, long long age_ms)
{
    char mcc[8], age[24];
    snprintf(mcc, sizeof mcc, "%d", nitz_mcc);
    snprintf(age, sizeof age, "%lld", age_ms);
#ifdef FLIP_RILD_HOST_TEST
    char line[160];
    snprintf(line, sizeof line, "TEST NITZ mcc=%s age=%s %s", nitz_mcc ? mcc : "-", !text ? "-" : age_ms ? "replayed" : "0", text ? text : "-");
    event(line);
    (void)spawn_arguments;
#else
    char *arguments[8]; int count = 0;
    arguments[count++] = "/usr/local/sbin/flip-nitz";
    arguments[count++] = "--apply";
    if (nitz_mcc) { arguments[count++] = "--mcc"; arguments[count++] = mcc; }
    if (text) { arguments[count++] = "--age-ms"; arguments[count++] = age; arguments[count++] = (char *)text; }
    arguments[count] = NULL;
    spawn_arguments(arguments);
#endif
}

/* Caller holds mutex. A signal that arrived before the country was known set the clock but could not choose
 * a zone (an offset is not a place): replay it now with its age, while it is still a time source (1 h).
 * Without one, the country alone selects the zone of single-zone countries (stock country-only rule). */
/* The serving country for the call tones (stock gsm.operator.iso-country): `serving-mcc` beside the device
 * states, three digits. A fresh backend has none until it is registered again (readers fall back to the SIM). */
static void nitz_publish_mcc(int mcc)
{
    char path[512], text[8];
    if (snprintf(path, sizeof path, "%s/serving-mcc", flip_device_directory()) >= (int)sizeof path) return;
    if (!mcc) { unlink(path); return; }
    mkdir(flip_device_directory(), 0700);
    int length = snprintf(text, sizeof text, "%03d\n", mcc);
    (void)flip_write_file(path, text, (size_t)length, 0600);
}
__attribute__((constructor)) static void nitz_mcc_reset(void) { nitz_publish_mcc(0); }

static void nitz_country(int mcc)
{
    if (mcc < 200 || mcc > 999 || mcc == nitz_mcc) return;
    nitz_mcc = mcc;
    nitz_publish_mcc(mcc);
    long long age = nitz_clock() - nitz_last_ms;
    if (nitz_last_value[0] && age >= 0 && age <= 3600000) nitz_run(nitz_last_value, age ? age : 1);
    else nitz_run(NULL, 0);
}

/* Caller holds mutex. */
static void nitz_received(const void *data, size_t size)
{
    const char *text = data;
    char value[64];
    if (!text || !size) return;
    size_t length = strnlen(text, size < sizeof value ? size : sizeof value);
    if (length < 20 || length >= sizeof value) return;
    for (size_t i = 0; i < length; i++) {
        char c = text[i];
        if (!((c >= '0' && c <= '9') || (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
              c == '/' || c == ',' || c == ':' || c == '+' || c == '-' || c == '!' || c == '_')) return;
    }
    memcpy(value, text, length); value[length] = 0;
    nitz_data signal;
    if (nitz_parse(value, &signal)) return;                 /* same rules as the helper: never spawn it for junk */
    /* Stock NewNitzSignalFilter (nitz_update_spacing 10 min, nitz_update_diff 2 s): a repeat inside the spacing
     * is dropped only when it says nothing new, i.e. same offset/DST part and a time that agrees with the
     * previous signal carried forward. On top of that, a repeat is never dropped while the system clock itself
     * disagrees with it (something set the clock wrong in between): the network remains the authority. */
    const char *offset = value + 17;
    long long now = nitz_clock(), elapsed = now - nitz_last_ms;
    if (nitz_last_ms && elapsed >= 0 && elapsed < 600000 && !strncmp(offset, nitz_last_offset, sizeof nitz_last_offset - 1)) {
        long long drift = signal.utc - (nitz_last_utc + elapsed / 1000), wrong = signal.utc - nitz_system_clock();
        if (drift >= -NITZ_CLOCK_THRESHOLD_S && drift <= NITZ_CLOCK_THRESHOLD_S &&
            wrong >= -NITZ_CLOCK_THRESHOLD_S && wrong <= NITZ_CLOCK_THRESHOLD_S) return;
    }
    nitz_last_ms = now;
    nitz_last_utc = signal.utc;
    snprintf(nitz_last_offset, sizeof nitz_last_offset, "%.15s", offset);
    snprintf(nitz_last_value, sizeof nitz_last_value, "%s", value);
    nitz_run(value, 0);
}

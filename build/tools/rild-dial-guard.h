/* Dial guard for unattended handset testing (tools/telephony/dial-guard: DESIGN.md, THREATS.md).
 * Every request to the vendor RIL passes through dial_guard_vendor_request: dial_guard_install() puts it in
 * front of the vendor's request entry before the first request. Without a policy file the request is handed on
 * unchanged. With one, dial_guard.h decides; a refused request never reaches the vendor library, its client gets
 * DIAL_GUARD_REPLY and the event stream one line with the reason and the request code, never a number.
 * The policy is read at every request, so arming and disarming need no restart and no restart can disarm. */
#include "../../tools/telephony/dial-guard/dial_guard.h"
#include "../../tools/telephony/dial-guard/dial_guard.c"
static void response(void *token, int error, void *data, size_t size);
static const struct ril_functions *dial_guard_vendor;
static struct ril_functions dial_guard_functions;
static unsigned dial_guard_refusals;

/* Every emergency source this backend can see, as if no SIM were present (the widest default set): the radio
 * list, and the RIL's property list read now even after a radio list exists. Only reached for a number that is
 * listed; never called with mutex held (callers of originating requests do not hold it). */
static int dial_guard_emergency(const char *number, void *unused)
{
    static ecc_list property = {.count = -1};
    (void)unused;
    pthread_mutex_lock(&mutex);
    ecc_property(&property);
    int hit = ecc_match(&ecc_numbers, number, 0, NULL) || ecc_match(&property, number, 0, NULL);
    pthread_mutex_unlock(&mutex);
    return hit;
}

static void dial_guard_vendor_request(int code, void *data, size_t size, void *token, int slot)
{
    struct dial_guard policy;
    enum dial_guard_reason reason = DIAL_GUARD_PASS;
#ifdef FLIP_RILD_HOST_TEST
    char path[160]; snprintf(path, sizeof path, "%s.dial-guard", socket_path);
    char *const *hook = code == 60 && data && size >= sizeof(char *) ? data : NULL;
    int fake_hook = hook && hook[0] && (!strncmp(hook[0], "AT+TEST", 7) || !strcmp(hook[0], "AT+FAIL"));
    if (!fake_hook && dial_guard_load(path, &policy, geteuid()) != DIAL_GUARD_ABSENT)
#else
    if (dial_guard_load(FLIP_DIAL_GUARD_PATH, &policy, 0) != DIAL_GUARD_ABSENT)
#endif
        reason = dial_guard_request(&policy, code, data, size, dial_guard_emergency, NULL);
    if (reason == DIAL_GUARD_PASS) { dial_guard_vendor->request(code, data, size, token, slot); return; }
    char line[96];
    snprintf(line, sizeof line, "+FLIPGUARD: refused %s request=%d total=%u", dial_guard_reason_name(reason), code,
             __atomic_add_fetch(&dial_guard_refusals, 1, __ATOMIC_RELAXED));
    event(line);
    struct request *r = token;
    if (r && r->fd >= 0) { flip_write_all(r->fd, DIAL_GUARD_REPLY, sizeof DIAL_GUARD_REPLY - 1); r->fd = -1; }
    response(token, DIAL_GUARD_RIL_ERROR, NULL, 0);
}

static void dial_guard_install(void)
{
    dial_guard_vendor = ril;
    dial_guard_functions = *ril;
    dial_guard_functions.request = dial_guard_vendor_request;
#ifndef FLIP_DIAL_GUARD_TEST_UNGUARDED      /* host tests' "before" build only (dial_guard.h): never put in front */
    ril = &dial_guard_functions;
#endif
}

/* Caller ID on outgoing calls (docs/telephony/S-call-settings.md, "Caller ID on outgoing calls").
 * The stock RIL writes a dial's CLIR mode into the dial string itself (RmcCallControlBaseHandler::getClirPrefix):
 * 1 hide -> ATD#31#<number>;  2 show -> ATD*31#<number>;  0 -> ATD<number>;  for CS and IMS dials alike. The mode:
 *   - a number dialled with #31# / *31# in front already carries it (stock's MMI code strips it and the RIL puts the
 *     same prefix back), so it is left alone;
 *   - TCL's call trackers (CS and IMS) set 2 for a number starting *82 and 1 for *67, digits unchanged;
 *   - otherwise the saved Caller ID: on IMS the RIL itself replaces mode 0 by the last value the modem accepted
 *     (RtcCallController::handleClirSpecial, status key 116, kept in persist.vendor.radio.terminal-based.clir_n
 *     by handleSetClirResponse after AT+CLIR=<n> succeeds); on CS stock re-sends that value with SET_CLIR on every
 *     registration (GsmCdmaPhone.syncClirSetting) and the modem applies it to a plain ATD.
 * Raw ATD through request 60 passes none of that code, so the adapter writes the same prefix (clir_dial) and
 * re-sends the saved value on registration (clir_network_state). Emergency numbers never come here (ecc_dispatch).
 * Not ported: the OP12-roaming rewrite of *67 and *82 (needs persist.vendor.operator.optr=OP12), the dormant
 * key-117 "*82 outranks hide" rule (default "false", no writer in this RIL) and the 41-character dial limit. */
#define CLIR_PROPERTY "persist.vendor.radio.terminal-based.clir_n"
enum { REFRESH_CLIR = 16384 };
static int clir_registered;

#ifdef FLIP_RILD_HOST_TEST
/* The fake library's copy of the property: FLIP_TEST_CLIR_N stands for a value kept from an earlier boot; a
 * SET_CLIR the fake accepts rewrites it, as stock's handleSetClirResponse does. */
static int clir_fake_value = -2;
static void clir_fake_saved(int n) { __atomic_store_n(&clir_fake_value, n, __ATOMIC_RELAXED); }
#endif

/* The saved Caller ID for slot 0 (setMSimProperty keeps one comma-separated field per slot), or -1 when the
 * modem never accepted one (stock's "no saved setting": nothing to re-send). */
static int clir_saved(void)
{
    char value[92] = "";
#ifdef FLIP_RILD_HOST_TEST
    int fake = __atomic_load_n(&clir_fake_value, __ATOMIC_RELAXED);
    if (fake != -2) snprintf(value, sizeof value, "%d", fake);
    else if (getenv("FLIP_TEST_CLIR_N")) snprintf(value, sizeof value, "%s", getenv("FLIP_TEST_CLIR_N"));
#else
    extern int __system_property_get(const char *, char *);
    if (__system_property_get(CLIR_PROPERTY, value) <= 0) value[0] = 0;
#endif
    if (value[0] < '0' || value[0] > '2' || (value[1] && value[1] != ',')) return -1;
    return value[0] - '0';
}

/* r->command is a client's line. A voice dial (ATD...;) gets stock's prefix; 0 when nothing more is needed, -1 when
 * the prefixed line would not fit (the call is not placed: dialling it without the prefix would show the number). */
static int clir_dial(struct request *r)
{
    char *body = r->command + 3;
    size_t n = strlen(body);
    if (strncasecmp(r->command, "ATD", 3) || n < 2 || body[n - 1] != ';') return 0;
    if (!strncmp(body, "#31#", 4) || !strncmp(body, "*31#", 4)) return 0;
    int mode = !strncmp(body, "*82", 3) ? 2 : !strncmp(body, "*67", 3) ? 1 : clir_saved();
    if (mode != 1 && mode != 2) return 0;
    if (3 + 4 + n >= sizeof r->command) return -1;
    memmove(body + 4, body, n + 1);
    memcpy(body, mode == 1 ? "#31#" : "*31#", 4);
    return 0;
}

/* Caller holds mutex (publish). Registered again after being out of service: re-send the saved value, as
 * GsmCdmaPhone.syncClirSetting does on EVENT_REGISTERED_TO_NETWORK. */
static void clir_network_state(int registered)
{
    int before = __atomic_exchange_n(&clir_registered, registered, __ATOMIC_RELAXED);
    if (registered && !before) { refresh |= REFRESH_CLIR; wake_backend(); }
}

/* Backend thread, on REFRESH_CLIR: SET_CLIR with the saved value; the answer is not waited on by anyone (stock
 * passes no reply message), a refusal is one line on the event stream. */
static void clir_sync(void)
{
    int n = clir_saved();
    if (n < 0) return;
    char text[32]; snprintf(text, sizeof text, "AT+FLIPSS=clir,%d", n);
    if (command(text, -1)) event("ERROR caller ID not re-sent after registration");
}

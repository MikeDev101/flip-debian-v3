/* Call settings over stock's supplementary-service requests (docs/telephony/S-call-settings.md: the stock
 * RIL turns each into the standard service code on the modem's SS engine, AT+ECUSD=1,1,"..."):
 *   AT+FLIPSS=cw?                       request 35 QUERY_CALL_WAITING int[1]{1 voice}   -> +FLIPSS: cw,<0|1>
 *   AT+FLIPSS=cw,<0|1>                  request 36 SET_CALL_WAITING int[2]{on, 1 voice}
 *   AT+FLIPSS=clir?                     request 31 GET_CLIR                             -> +FLIPSS: clir,<n>,<m>
 *   AT+FLIPSS=clir,<0|1|2>              request 32 SET_CLIR int[1] (0 network default, 1 hide, 2 show)
 *   AT+FLIPSS=cf?<reason>               request 33 QUERY_CALL_FORWARD_STATUS, one line per answer:
 *                                       +FLIPSS: cf,<reason>,<status>,<class>,<time>,<number>
 *   AT+FLIPSS=cf,<action>,<reason>[,<number>[,<time>]]   request 34 SET_CALL_FORWARD
 * reason 0 always, 1 busy, 2 no answer, 3 unreachable, 4 all, 5 all conditional (4 and 5 only in a set: the stock
 * RIL refuses them in a query without asking the modem); action 0 off, 1 on, 3 register, 4 erase; class 1 voice
 * (stock's call_waiting_service_class_int and forwarding default). A refusal is "ERROR ss <RIL error>": 6 the
 * modem has no such service, 38 a modem answer or AT failure the stock RIL has no mapping for, 5xx MediaTek's
 * Ut/XCAP and network refusals (the map: tools/telephony/ss-internal-error). The forwarding number is the person's:
 * it goes only to the asking client, never to the event stream or a log. No state is kept here. */
#define SS_REPLY_CAP 768
struct ss_forward {                       /* RIL_CallForwardInfo, as the stock library reads and writes it */
    int status, reason, service_class, toa;
    char *number;
    int seconds;
};

static bool ss_digits(const char *s, size_t most)
{
    size_t n = strlen(s);
    return n && n <= most && strspn(s, "+0123456789") == n && !strchr(s + 1, '+');
}

/* Caller holds mutex: the stock answer is copied into the request before the library frees it. */
static int ss_response_locked(struct request *r, int code, int error, const void *data, size_t size)
{
    char *out = r->command; size_t used = 0; out[0] = 0;
    if (error) return error;
    if (code == 35 || code == 31) {
        int v[2] = {0, 0};
        if (!data || size < sizeof(int) || size % sizeof(int)) return 2;
        memcpy(v, data, size >= sizeof v ? sizeof v : sizeof(int));
        if (code == 35) snprintf(out, SS_REPLY_CAP, "+FLIPSS: cw,%d\n", v[0] == 1 && (size < sizeof v || (v[1] & 1)));
        else snprintf(out, SS_REPLY_CAP, "+FLIPSS: clir,%d,%d\n", v[0], v[1]);
        return 0;
    }
    if (code != 33) return 0;                                    /* a set: OK alone */
    if (size % sizeof(struct ss_forward *) || (size && !data)) return 2;
    struct ss_forward *const *answers = data;
    for (size_t i = 0; i < size / sizeof *answers; i++) {
        const struct ss_forward *f = answers[i];
        if (!f) continue;
        const char *number = f->number && ss_digits(f->number, 40) ? f->number : "";
        int n = snprintf(out + used, SS_REPLY_CAP - used, "+FLIPSS: cf,%d,%d,%d,%d,%s\n", f->reason, f->status,
                         f->service_class, f->seconds, number);
        if (n < 0 || (size_t)n >= SS_REPLY_CAP - used) return 2;
        used += (size_t)n;
    }
    return 0;
}

static int ss_command(const char *argument, int fd)
{
    struct request r = {.kind = SUPP_SERVICE, .fd = -1};
    struct ss_forward forward = {.service_class = 1};
    char number[48] = "";
    int ints[2] = {0, 1}, code = 0, a = -1, b = -1, c = -1, end = 0;
    const void *payload = ints; size_t length = sizeof(int);
    if (!strcmp(argument, "=cw?")) { code = 35; ints[0] = 1; }
    else if (sscanf(argument, "=cw,%d%n", &a, &end) == 1 && !argument[end] && (a == 0 || a == 1)) {
        code = 36; ints[0] = a; ints[1] = 1; length = sizeof ints;
    } else if (!strcmp(argument, "=clir?")) { code = 31; payload = NULL; length = 0; }
    else if (sscanf(argument, "=clir,%d%n", &a, &end) == 1 && !argument[end] && a >= 0 && a <= 2) { code = 32; ints[0] = a; }
    else if (sscanf(argument, "=cf?%d%n", &a, &end) == 1 && !argument[end] && a >= 0 && a <= 3) {
        code = 33; forward.status = 2; forward.reason = a; forward.number = number;
        payload = &forward; length = sizeof forward;
    } else if (sscanf(argument, "=cf,%d,%d%n", &a, &b, &end) == 2 && (a == 0 || a == 1 || a == 3 || a == 4) &&
               b >= 0 && b <= 5) {
        const char *rest = argument + end;
        if (*rest == ',') {
            rest++;
            size_t n = strcspn(rest, ",");
            if (n >= sizeof number) n = 0;
            memcpy(number, rest, n); number[n] = 0;
            rest += n;
            if (!ss_digits(number, 40)) a = -1;
            if (*rest == ',' && (sscanf(rest + 1, "%d%n", &c, &end) != 1 || rest[1 + end] || c < 5 || c > 30 || b != 2)) a = -1;
            else if (*rest && *rest != ',') a = -1;
        } else if (*rest) a = -1;
        if ((a == 1 || a == 3) && !number[0]) a = -1;           /* turning forwarding on needs where to */
        if (a >= 0) {
            code = 34; forward.status = a; forward.reason = b; forward.number = number;
            forward.toa = number[0] == '+' ? 145 : 129; forward.seconds = c > 0 ? c : 0;
            payload = &forward; length = sizeof forward;
        }
    }
    if (!code) { const char e[] = "ERROR invalid call setting request\n"; flip_write_all(fd, e, sizeof e - 1); return 1; }
    r.integers[0] = code;
    r.serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
    ril->request(code, (void *)payload, length, &r, 0);
    int error = wait_response(&r, 70);
    char final[48];
    if (error) snprintf(final, sizeof final, "ERROR ss %d\n", error);
    else snprintf(final, sizeof final, "OK\n");
    if (!error && r.command[0]) flip_write_all(fd, r.command, strlen(r.command));
    flip_write_all(fd, final, strlen(final));
    return error;
}

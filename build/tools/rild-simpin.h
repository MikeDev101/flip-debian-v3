/* SIM PIN / PUK through the stock RIL (docs/telephony/R-sim-pin-abi.md). The adapter only carries what the
 * user typed, once per command; it never stores, repeats or logs a code.
 * Each request obtains a fresh active application's AID through GET_SIM_STATUS.
 *   AT+FLIPPIN=<pin>                 request 2 ENTER_SIM_PIN   {pin, aid}
 *   AT+FLIPPUK=<puk>,<new pin>       request 3 ENTER_SIM_PUK   {puk, new pin, aid}
 *   AT+FLIPPINCHANGE=<old>,<new>     request 6 CHANGE_SIM_PIN  {old, new, aid}
 *   AT+FLIPPINLOCK=<0|1>,<pin>       request 43 SET_FACILITY_LOCK {"SC", mode, pin, "7", aid}
 *   AT+FLIPPINLOCK?                  request 42 QUERY_FACILITY_LOCK {"SC", "", "7", aid} -> +FLIPPINLOCK: 0|1
 * Replies: "OK" / "+FLIPPIN: <attempts left or -1>\nERROR sim code <ril error>" (3 = wrong code).
 * Input that cannot be a PIN (4-8 digits) or a PUK (8 digits) is refused without reaching the SIM, so a typing
 * slip never costs an attempt. Attempts left before a try: AT+EPINC through the ordinary passthrough. */
static int simpin_digits(const char *text, size_t length, size_t least, size_t most)
{
    if (length < least || length > most) return 0;
    for (size_t i = 0; i < length; i++) if (text[i] < '0' || text[i] > '9') return 0;
    return 1;
}

static int simpin_command(const char *argument, int fd)
{
    static const char invalid[] = "ERROR invalid sim code\n";
    char first[12] = "", second[12] = "", reply[80];
    char *fields[5] = {NULL, NULL, NULL, NULL, NULL};
    int code = 0, count = 0, query = 0;
    const char *comma;
    if (!strncmp(argument, "=", 1) && !(comma = strchr(argument, ','))) {
        size_t n = strlen(argument + 1);
        if (!simpin_digits(argument + 1, n, 4, 8)) goto refuse;
        memcpy(first, argument + 1, n); code = 2; fields[0] = first; count = 2;
    } else if (!strcmp(argument, "LOCK?")) {
        code = 42; fields[0] = "SC"; fields[1] = ""; fields[2] = "7"; count = 4; query = 1;
    } else {
        int kind = !strncmp(argument, "UK=", 3) ? 3 : !strncmp(argument, "CHANGE=", 7) ? 6 : !strncmp(argument, "LOCK=", 5) ? 43 : 0;
        if (!kind) goto refuse;
        const char *a = strchr(argument, '=') + 1;
        if (!(comma = strchr(a, ','))) goto refuse;
        size_t n1 = (size_t)(comma - a), n2 = strlen(comma + 1);
        if (kind == 43) {
            if (n1 != 1 || (a[0] != '0' && a[0] != '1') || !simpin_digits(comma + 1, n2, 4, 8)) goto refuse;
            memcpy(second, comma + 1, n2);
            fields[0] = "SC"; fields[1] = a[0] == '1' ? "1" : "0"; fields[2] = second; fields[3] = "7"; count = 5;
        } else {
            if (!simpin_digits(a, n1, kind == 3 ? 8 : 4, 8) || !simpin_digits(comma + 1, n2, 4, 8)) goto refuse;
            memcpy(first, a, n1); memcpy(second, comma + 1, n2);
            fields[0] = first; fields[1] = second; count = 3;
        }
        code = kind;
    }
    {
        struct request r = {.kind = SIM_CODE, .fd = -1};
        struct request app={.kind=SIM_APP,.fd=-1};
        app.serial=(int)__atomic_fetch_add(&next_serial,1,__ATOMIC_RELAXED);
        ril->request(1,NULL,0,&app,0);
        int error=wait_response(&app,30);
        r.integers[1] = -1;
        if(!error) {
            fields[count-1]=app.prefix;
            r.serial = (int)__atomic_fetch_add(&next_serial, 1, __ATOMIC_RELAXED);
            ril->request(code, fields, (size_t)count * sizeof(char *), &r, 0);
            error=wait_response(&r,70);
        }
        memset(first, 0, sizeof first); memset(second, 0, sizeof second);
        memset(app.prefix,0,sizeof app.prefix);
        if(query && !error && r.integers[1]!=0 && r.integers[1]!=1)error=43;
        if (query && !error) snprintf(reply, sizeof reply, "+FLIPPINLOCK: %d\nOK\n", r.integers[1] == 1);
        else if (error) snprintf(reply, sizeof reply, "+FLIPPIN: %d\nERROR sim code %d\n", query ? -1:r.integers[1], error);
        else snprintf(reply, sizeof reply, "OK\n");
        flip_write_all(fd, reply, strlen(reply));
        return error;
    }
refuse:
    flip_write_all(fd, invalid, sizeof invalid - 1);
    return 1;
}

/* Dial pad tones: `key <0-9 * #>`, the tone of a key pressed in the dialer. Stock makes them on the phone, not in the
 * modem: Dialer's DialpadFragment plays ToneGenerator TONE_DTMF_x at relative volume 80 for a typed key, while the ringer
 * is on Normal and "Dial pad tones" is on (both are the interface's to ask). Tones sent in a call are the modem's.
 * A key interrupts nothing but the key before it. The worker keeps its output open for a moment after a tone, so that a
 * number typed quickly sounds without reopening the hardware for each digit; anything else that wants to play ends it.
 * In a call (`key <symbol>` ... `key off`): the caller's own copy of a tone sent in the call, which the modem sends to the
 * far end only. Stock Telecom's DtmfLocalTonePlayer plays ToneGenerator TONE_DTMF_x at volume 80 from the key's press to
 * its release, while "Dial pad tones" is on (no ringer mode applies); here it goes into the call's stream like the
 * ringback, and ends by itself after 5 s if no release comes. A ringback or call-waiting tone is not interrupted. */
#define KEY_MS 120u             /* the tone */
#define KEY_TAIL_MS 130u        /* silence behind it: more than an output's buffer (alsa_open), so the tone always starts */
#define KEY_LINGER_MS 800
#define KEY_RAMP 240            /* 5 ms: no click at either end */

#define KEY_TICK 12u            /* `key tick`: the click of a key press (Settings, Key sounds), out of a call only */
#define KEY_TICK_MS 10u

static const char key_symbols[] = "123456789*0#";
static unsigned key_symbol, key_serial;         /* under playback_mutex, with the next */
static bool key_ending;                         /* the worker takes no more keys */
static unsigned key_route;                      /* the route_serial its output was opened on (main thread) */

static void key_fill(short *samples, unsigned frames, unsigned position, unsigned symbol)
{
    static const unsigned short row[] = {697, 770, 852, 941}, column[] = {1209, 1336, 1477};
    const unsigned short hz[3] = {symbol == KEY_TICK ? 1900 : row[symbol / 3], symbol == KEY_TICK ? 0 : column[symbol % 3]};
    long long gain = __atomic_load_n(&volume, __ATOMIC_RELAXED);
    for (unsigned i = 0; i < frames; i++, position++) {
        unsigned length = (symbol == KEY_TICK ? KEY_TICK_MS : KEY_MS) * (RINGBACK_RATE / 1000), left = position < length ? length - position : 0;
        unsigned ramp = left < position ? left : position;
        int sample = left ? tone_sample(hz, position) : 0;
        samples[i] = (short)(sample * gain * (ramp < KEY_RAMP ? ramp : KEY_RAMP) / (100 * KEY_RAMP));
    }
}

static void *key_worker(void *argument)
{
    (void)argument;
    int device = sound_device(SOUND_MEDIA);
    void *stream = output_open_exact(device == 1 ? 2 : device, 1, RINGBACK_RATE);       /* never the earpiece */
    unsigned played = 0;
    short samples[480];                                                                 /* 10 ms */
    if (stream) audio_awake(1);
    else fprintf(stderr, "flip-audiod: no output for a key tone\n");
    while (stream) {
        pthread_mutex_lock(&playback_mutex);
        unsigned serial = key_serial, symbol = key_symbol;
        key_ending = serial == played;                  /* none came while it waited */
        pthread_mutex_unlock(&playback_mutex);
        if (serial == played) break;
        played = serial;
        bool failed = false;
        for (unsigned position = 0; position < (KEY_MS + KEY_TAIL_MS) * (RINGBACK_RATE / 1000); position += 480) {
            if (__atomic_load_n(&cancelled, __ATOMIC_RELAXED) || __atomic_load_n(&key_serial, __ATOMIC_RELAXED) != played) break;
            key_fill(samples, 480, position, symbol);
            if ((failed = output_write(stream, samples, sizeof samples) != (int)sizeof samples)) break;
        }
        if (failed || __atomic_load_n(&cancelled, __ATOMIC_RELAXED)) break;
        drain_wake();                                   /* of keys already heard; a newer one is seen by its serial */
        if (__atomic_load_n(&key_serial, __ATOMIC_RELAXED) != played) continue;
        struct pollfd wake = {.fd = wake_pipe[0], .events = POLLIN};
        if (poll(&wake, 1, KEY_LINGER_MS) > 0) drain_wake();
        if (__atomic_load_n(&cancelled, __ATOMIC_RELAXED)) break;
    }
    pthread_mutex_lock(&playback_mutex);
    key_ending = true;
    pthread_mutex_unlock(&playback_mutex);
    if (stream) { output_close(hardware, stream); audio_awake(0); }
    __atomic_store_n(&worker_active, 0, __ATOMIC_RELEASE);
    return NULL;
}

#define CALL_KEY_LIMIT_S 5
static struct ringback_tone call_key_tone = {"", {{1000, {0}}, {0}}, 0};   /* 1 s: a whole number of periods, no seam */

static void call_key_command(unsigned symbol, int fd)
{
    static const unsigned short row[] = {697, 770, 852, 941}, column[] = {1209, 1336, 1477};
    if (!call_stream) { reply(fd, "ERROR no call\n"); return; }
    if (call_device == 2 && quiet()) { reply(fd, "SKIPPED quiet\n"); return; }
    if (ringback_playing() && ringback_selected != &call_key_tone) { reply(fd, "SKIPPED call tone playing\n"); return; }
    call_key_tone.segment[0].hz[0] = row[symbol / 3];
    call_key_tone.segment[0].hz[1] = column[symbol % 3];
    call_tone_start(&call_key_tone, CALL_KEY_LIMIT_S, fd);
}

static void key_command(const char *argument, int fd)
{
    if (!strcmp(argument, "off")) {
        if (ringback_exists && ringback_selected == &call_key_tone) ringback_stop();
        reply(fd, "OK\n"); return;
    }
    const char *symbol = argument[0] && !argument[1] ? strchr(key_symbols, argument[0]) : NULL;
    bool tick = !strcmp(argument, "tick");
    if (tick && call_device) { reply(fd, "SKIPPED call in progress\n"); return; }
    if (!symbol && !tick) { reply(fd, "ERROR invalid audio command\n"); return; }
    if (call_device) { call_key_command((unsigned)(symbol - key_symbols), fd); return; }
    const char *skip = quiet() ? "SKIPPED quiet\n"
        : !__atomic_load_n(&volume, __ATOMIC_RELAXED) ? "SKIPPED volume muted\n" : player_busy() ? "SKIPPED audio busy\n" : NULL;
    if (skip) { reply(fd, skip); return; }
    bool taken = false;
    unsigned route = __atomic_load_n(&route_serial, __ATOMIC_ACQUIRE);
    pthread_mutex_lock(&playback_mutex);
    key_symbol = tick ? KEY_TICK : (unsigned)(symbol - key_symbols);
    __atomic_add_fetch(&key_serial, 1, __ATOMIC_RELAXED);
    if (!key_serial) __atomic_store_n(&key_serial, 1, __ATOMIC_RELAXED);         /* 0: a new worker's "none yet" */
    if (player_exists && player_owner == PLAYBACK_KEY && !key_ending && key_route == route) taken = true;
    pthread_mutex_unlock(&playback_mutex);
    if (taken) { wake_worker(); reply(fd, "OK\n"); return; }
    stop_playback();                                                            /* joins a worker that has ended */
    drain_wake();
    ringback_table();
    __atomic_store_n(&cancelled, 0, __ATOMIC_RELAXED);
    __atomic_store_n(&worker_active, 1, __ATOMIC_RELEASE);
    key_ending = false; key_route = route;
    if (pthread_create(&player, NULL, key_worker, NULL)) {
        __atomic_store_n(&worker_active, 0, __ATOMIC_RELEASE);
        reply(fd, "ERROR player unavailable\n"); return;
    }
    player_exists = 1; player_owner = PLAYBACK_KEY;
    reply(fd, "OK\n");
}

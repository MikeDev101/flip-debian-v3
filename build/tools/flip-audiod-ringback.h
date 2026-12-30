/* Outgoing ringback: the tone the caller hears while the other phone rings and the network sends no audio.
 * Stock (tools/ux/ringback/DESIGN.md): Telecom's RingbackPlayer plays InCallTonePlayer tone 11 = ToneGenerator
 * TONE_SUP_RINGTONE, volume 80, on STREAM_VOICE_CALL, while the foreground call is dialing/alerting and the
 * network asked for it (RIL URC 1029 = 1, from +ECPI's in-band flag). No ringer mode applies. On this HAL every
 * stream written while the call is open goes to AudioALSAPlaybackHandlerVoice -> the speech driver's background
 * sound mixer, i.e. the call's own route. So the tone is written into the call's existing stream (call_stream):
 * no new stream, no device choice of its own. The cadence is ToneGenerator's for the serving country, chosen
 * from the MCC the caller passes (stock: gsm.operator.iso-country, then the SIM's, else CEPT).
 * Main thread only, except the worker. The worker never outlives call_stream: every path that closes or replaces
 * it joins the worker first (call-idle, idle, route change, exit). */
#include "../../tools/telephony/nitz/mcc_iso.h"   /* the stock MccTable, shared with NITZ */

struct ringback_segment { unsigned short ms, hz[3]; };
/* A ToneGenerator descriptor: its segments (ms 0 ends the list) play once, then from `repeat` on for ever. */
struct ringback_tone { const char *countries; struct ringback_segment segment[5]; unsigned char repeat; };
/* libaudioclient sToneMappingTable column TONE_SUP_RINGTONE -> sToneDescriptors 103, 23, 109, 111, 116, 118,
 * 119, 125; region chosen by strstr on the country in this order, everything else CEPT (descriptor 23). */
static const struct ringback_tone ringback_tones[] = {
    {"us ca", {{2000, {440, 480}}, {4000, {0}}}, 0},
    {"jp",    {{1000, {425}}, {4000, {0}}}, 0},
    {"gb",    {{400, {400, 450}}, {200, {0}}, {400, {400, 450}}, {2000, {0}}}, 0},
    {"au",    {{400, {400, 450}}, {200, {0}}, {400, {400, 450}}, {2000, {0}}}, 0},
    {"sg",    {{400, {401, 425, 449}}, {200, {0}}, {400, {401, 425, 449}}, {2000, {0}}}, 0},
    {"hk",    {{400, {440, 480}}, {200, {0}}, {400, {440, 480}}, {3000, {0}}}, 0},
    {"ie",    {{400, {400, 450}}, {200, {0}}, {400, {400, 450}}, {2000, {0}}}, 0},
    {"in",    {{400, {375, 400, 425}}, {200, {0}}, {400, {375, 400, 425}}, {2000, {0}}}, 0},
    {"",      {{1000, {425}}, {4000, {0}}}, 0},                      /* CEPT: unknown or any other country */
};
/* Call waiting: Telecom Ringer.startCallWaiting -> InCallTonePlayer tone 4 -> ToneGenerator
 * TONE_SUP_CALL_WAITING (22), volume 80, until stopped, on the in-call stream like the ringback. Stock
 * sToneMappingTable (@0x2ce94) column 6 -> sToneDescriptors (@0x26444, 216 bytes each) 102 (us, ca: repeatSegment
 * 1), 22 (jp, gb, sg, hk and everything else), 113 (au), 120 (ie), 124 (in). */
static const struct ringback_tone waiting_tones[] = {
    {"us ca", {{300, {440}}, {9700, {0}}, {100, {440}}, {100, {0}}, {100, {440}}}, 1},
    {"au",    {{200, {425}}, {200, {0}}, {200, {425}}, {4400, {0}}}, 0},
    {"ie",    {{180, {425}}, {200, {0}}, {200, {425}}, {4500, {0}}}, 0},
    {"in",    {{200, {400}}, {100, {0}}, {200, {400}}, {7500, {0}}}, 0},
    {"",      {{200, {425}}, {600, {0}}, {200, {425}}, {3000, {0}}}, 0},   /* descriptor 22 */
};
/* The call is over (`call-idle ended`, `call-idle dropped`), heard where the call was: Telecom's InCallTonePlayer plays
 * TONE_PROP_PROMPT (400 and 1200 Hz) for a call that ended and the CDMA call drop tone (1400, then 1200 Hz) for one that was
 * lost. The silence behind it is longer than an output's buffer, which closing drops. */
static const struct ringback_tone ended_tone = {"", {{200, {400, 1200}}, {140, {0}}, {0}}, 0},
    dropped_tone = {"", {{100, {1400}}, {100, {0}}, {100, {1200}}, {140, {0}}, {0}}, 0};
#define RINGBACK_RATE 48000u            /* call_stream is opened 48 kHz stereo 16-bit (call_enter) */
/* AOSP values, not traced in this firmware: TONEGEN_GAIN 0.9 shared by the waves, volume 80 -> linearToLog
 * -10 dB. Not scaled by `volume`: the call's analog gain already applies to the background sound. */
#define RINGBACK_AMPLITUDE 9325

static const struct ringback_tone *ringback_tone_for(const struct ringback_tone *tones, size_t count, unsigned mcc)
{
    const char *iso = "";
    for (size_t i = 0; i < sizeof mcc_iso / sizeof mcc_iso[0]; i++)
        if (mcc_iso[i].mcc == mcc) { iso = mcc_iso[i].iso; break; }
    size_t last = count - 1;
    for (size_t i = 0; iso[0] && i < last; i++)
        if (strstr(tones[i].countries, iso)) return &tones[i];
    return &tones[last];
}

/* One period of sine, 1024 points, built once without libm (odd Taylor series on [-pi/2, pi/2]). */
static short ringback_sine[1024];
static void ringback_table(void)
{
    if (ringback_sine[256]) return;
    for (int i = 0; i < 1024; i++) {
        double x = (i < 256 ? i : i < 768 ? 512 - i : i - 1024) * 3.14159265358979323846 / 512, term = x, sum = x;
        for (int n = 1; n < 10; n++) { term *= -x * x / ((2 * n) * (2 * n + 1)); sum += term; }
        ringback_sine[i] = (short)(sum * 32767);
    }
}

static pthread_t ringback_thread;
static int ringback_exists;             /* a worker was started and not joined (main thread) */
static int ringback_live;               /* atomic: the worker is writing; 0 once it ended by itself */
static int ringback_cancelled;          /* atomic */
static const struct ringback_tone *ringback_selected;
static unsigned long long ringback_frame;   /* cadence position; the worker owns it while it exists */
static unsigned long long ringback_limit;   /* the frame it ends by itself at; 0: never (set with ringback_selected) */
struct ringback_start { void *stream; int fd; };

/* Up to three waves together (0 Hz: none), POSITION frames after their start at phase 0. */
static short tone_sample(const unsigned short hz[3], unsigned position)
{
    int waves = !!hz[0] + !!hz[1] + !!hz[2], value = 0;
    for (int w = 0; w < waves; w++) {
        unsigned phase = (unsigned)((unsigned long long)position * hz[w] * 4294967296ULL / RINGBACK_RATE);
        value += ringback_sine[phase >> 22];
    }
    return waves ? (short)(value * (RINGBACK_AMPLITUDE / waves) / 32767) : 0;
}

/* Frames from `frame` on, stereo. Each segment starts its waves at phase 0, as ToneGenerator's WAVEGEN_START. */
static void ringback_fill(short *samples, unsigned frames, unsigned long long frame)
{
    unsigned lead = 0, cycle = 0;           /* frames before the repeated part, frames of the repeated part */
    for (int s = 0; s < 5 && ringback_selected->segment[s].ms; s++)
        *(s < ringback_selected->repeat ? &lead : &cycle) += ringback_selected->segment[s].ms * (RINGBACK_RATE / 1000);
    for (unsigned i = 0; i < frames; i++, frame++) {
        unsigned position = frame < lead ? (unsigned)frame : (unsigned)((frame - lead) % cycle);
        unsigned s = frame < lead ? 0 : ringback_selected->repeat;
        while (position >= ringback_selected->segment[s].ms * (RINGBACK_RATE / 1000)) {
            position -= ringback_selected->segment[s].ms * (RINGBACK_RATE / 1000); s++;
        }
        samples[2 * i] = samples[2 * i + 1] = tone_sample(ringback_selected->segment[s].hz, position);
    }
}

static void *ringback_worker(void *argument)
{
    struct ringback_start *start = argument;
    void *stream = start->stream; int fd = start->fd;
    free(start);
    short samples[960];                 /* 10 ms */
    audio_awake(1);
    while (!__atomic_load_n(&ringback_cancelled, __ATOMIC_ACQUIRE)) {
        if (ringback_limit && ringback_frame >= ringback_limit) break;
        ringback_fill(samples, 480, ringback_frame);
        if (output_write(stream, samples, sizeof samples) != (int)sizeof samples) break;
        ringback_frame += 480;
        if (fd >= 0) { reply(fd, "OK\n"); close(fd); fd = -1; }    /* acknowledged after the first buffer */
    }
    __atomic_store_n(&ringback_live, 0, __ATOMIC_RELEASE);
    audio_awake(0);
    if (fd >= 0) {
        reply(fd, __atomic_load_n(&ringback_cancelled, __ATOMIC_ACQUIRE) ? "ERROR ringback cancelled\n" : "ERROR ringback failed\n");
        close(fd);
    }
    return NULL;
}

static int ringback_playing(void) { return ringback_exists && __atomic_load_n(&ringback_live, __ATOMIC_ACQUIRE); }

/* The worker is gone after this; ringback_frame keeps the position for a route change. */
static void ringback_join(void)
{
    if (!ringback_exists) return;
    __atomic_store_n(&ringback_cancelled, 1, __ATOMIC_RELEASE);
    pthread_join(ringback_thread, NULL);
    ringback_exists = 0;
    __atomic_store_n(&ringback_live, 0, __ATOMIC_RELEASE);
}

/* Write into the current call stream from ringback_frame on; fd (or -1) gets the result. */
static int ringback_spawn(int fd)
{
    struct ringback_start *start = malloc(sizeof *start);
    if (!start || !call_stream || !ringback_selected) { free(start); return -1; }
    start->stream = call_stream; start->fd = fd;
    __atomic_store_n(&ringback_cancelled, 0, __ATOMIC_RELEASE);
    __atomic_store_n(&ringback_live, 1, __ATOMIC_RELEASE);
    if (pthread_create(&ringback_thread, NULL, ringback_worker, start)) {
        __atomic_store_n(&ringback_live, 0, __ATOMIC_RELEASE);
        free(start); return -1;
    }
    ringback_exists = 1;
    return 0;
}

/* The tone ends; the call stream goes to standby so the speech driver's background sound is switched off, as
 * the stock mixer's standby does after its last track. The call itself is untouched. */
static void ringback_stop(void)
{
    int existed = ringback_exists;
    ringback_join();
    if (existed && call_stream) output_standby(call_stream, 0);
}

static int ringback_plays(const struct ringback_tone *tones, size_t count)
{
    return ringback_playing() && ringback_selected >= tones && ringback_selected < tones + count;
}
#define TONES(table) table, sizeof table / sizeof table[0]

/* TONE on the call stream from its start, for LIMIT_S seconds (0: until stopped); FD is answered once its first
 * buffer is written. */
static void call_tone_start(const struct ringback_tone *tone, unsigned limit_s, int fd)
{
    ringback_join();                                            /* one that ended by itself, or the other tone */
    ringback_table();
    ringback_selected = tone;
    ringback_limit = limit_s * (unsigned long long)RINGBACK_RATE;
    ringback_frame = 0;
    int owned = fcntl(fd, F_DUPFD_CLOEXEC, 3);
    if (owned < 0 || ringback_spawn(owned)) {
        if (owned >= 0) close(owned);
        reply(fd, "ERROR ringback unavailable\n");
    }
}

/* TONE once, to its end, before the call's stream closes. */
static void call_end_tone(const struct ringback_tone *tone)
{
    if (!call_device || !call_stream || (call_device == 2 && quiet())) return;
    ringback_join();
    ringback_table();
    unsigned ms = 0;
    for (const struct ringback_segment *s = tone->segment; s->ms; s++) ms += s->ms;
    ringback_selected = tone;
    ringback_limit = ms * (unsigned long long)(RINGBACK_RATE / 1000);
    ringback_frame = 0;
    if (ringback_spawn(-1)) return;
    pthread_join(ringback_thread, NULL);
    ringback_exists = 0;
}

/* `ringback <mcc>` / `waiting <mcc>`: 0..999, digits only (0 = country unknown). One call tone at a time: the
 * other one gives way. */
static void ringback_command(const struct ringback_tone *tones, size_t count, const char *argument, int fd)
{
    unsigned mcc = 0; size_t digits = strspn(argument, "0123456789");
    if (!digits || digits > 3 || argument[digits]) { reply(fd, "ERROR invalid audio command\n"); return; }
    for (size_t i = 0; i < digits; i++) mcc = mcc * 10 + (unsigned)(argument[i] - '0');
    if (!call_device || !call_stream) { reply(fd, "ERROR no call\n"); return; }
    if (call_device == 2 && quiet()) { reply(fd, "SKIPPED quiet\n"); return; }
    if (ringback_plays(tones, count)) { reply(fd, "OK\n"); return; }   /* stock ignores a duplicate request for the call */
    call_tone_start(ringback_tone_for(tones, count, mcc), 0, fd);
}

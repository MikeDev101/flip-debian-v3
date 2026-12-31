/* flip-audiod's hardware on a phone without the stock audio HAL (the Vortex V3, Debian's own kernel driver): the
 * HAL entry points the daemon calls, done with ALSA. Included by flip-audiod.c when FLIP_AUDIO_ALSA is defined; the
 * daemon's protocol, policy and state stay the one implementation all phones share.
 *
 * The card's routes (docs/platform/vortex-v3/AUDIO-DIGITAL-PATH.md, verified on the phone at 48 kHz): the DAC feeds
 * the loudspeaker amplifier and the earpiece; the microphone is AIN0. PCM goes through the "flip" device of
 * /etc/asound.conf, which converts any accepted file format to the 48 kHz the card is verified at. A stream on the
 * loudspeaker (2) or the earpiece (1) runs until it is closed, silence wherever nothing is written: its output goes on
 * and off only while silence plays, and stays on for WARM_MS after a sound for the next one, because every switching of
 * the amplifier is a pop. There is no wired headset on this board: those routes refuse.
 * Calls (docs/platform/vortex-v3/VOLTE-SPEECH-PLAN.md, verified on the phone): the modem's speech DSP is turned on and
 * off with messages on its speech channel (/dev/vortex-ccci-aud), and its audio meets the codec in the AFE ("Modem
 * Voice Switch": modem in to the DAC, the microphone to modem out). Both run at 16 kHz while a playback stream (the
 * daemon's call stream, converted by "flip_call") and a capture stream keep the codec's DAC and ADC powered.
 * A call on a Bluetooth headset (docs/platform/vortex-v3/BT-CALL-AUDIO.md, not yet heard on the phone): the headset's
 * voice goes between the modem and the Bluetooth chip, never through the card. The modem is told so in its speech info;
 * the card's outputs, microphone and modem switch are off, and its two streams run on in silence for the way back.
 * Bluetooth media: while BlueALSA has an A2DP headset or speaker connected, media (OUTPUT_BLUETOOTH in its device) goes to
 * it instead ("flip_bt" of /etc/asound.conf, the device connected last); its opening fails at once when none is, and the
 * stream then plays on the phone. The card's outputs stay off for a Bluetooth stream. Rings, alarms and notifications stay
 * on the loudspeaker, heard whether the headset is worn or not (stock plays them on both).
 * The gain is the daemon's own (it scales the samples); the analog gains stay at the values verified on the phone. */
#include <alsa/asoundlib.h>

#define ALSA_CARD "hw:CARD=vortexv3audio"
#define ALSA_PCM "flip"
#define ALSA_PCM_BLUETOOTH "flip_bt"
#define ALSA_PCM_CALL "flip_call"
#define SPEECH_DEVICE "/dev/vortex-ccci-aud"

#define WARM_MS 10000           /* between two keys of a message, or two songs, not between two uses of the phone */
#define ALSA_LEAD_MS 10         /* silence before a sound that starts on a running stream: what the card already took */

/* `channels` is what the daemon writes; `doubled`: the card gets each of its mono samples twice (one format on the card
 * for the system's sounds and for music, so that one follows the other on the same stream). */
struct alsa_stream { snd_pcm_t *pcm; unsigned device, frame_bytes, channels, rate; bool output_on, bluetooth, call, doubled; };
static int alsa_muted;

#ifndef FLIP_ALSA_TEST_CONTROL     /* tests/audiod_alsa.c has its own */
static pthread_mutex_t alsa_mixer = PTHREAD_MUTEX_INITIALIZER;
/* One control of the card set to VALUE (a number, or an enumerated item's name). 0 or -1. */
static int alsa_control(const char *name, const char *value)
{
    snd_ctl_t *ctl = NULL; snd_ctl_elem_id_t *id; snd_ctl_elem_info_t *info; snd_ctl_elem_value_t *element;
    snd_ctl_elem_id_alloca(&id); snd_ctl_elem_info_alloca(&info); snd_ctl_elem_value_alloca(&element);
    int result = -1;
    pthread_mutex_lock(&alsa_mixer);
    if (snd_ctl_open(&ctl, ALSA_CARD, 0) < 0) goto done;
    snd_ctl_elem_id_set_interface(id, SND_CTL_ELEM_IFACE_MIXER);
    snd_ctl_elem_id_set_name(id, name);
    snd_ctl_elem_info_set_id(info, id);
    if (snd_ctl_elem_info(ctl, info) < 0) goto done;
    long number = 0;
    if (snd_ctl_elem_info_get_type(info) == SND_CTL_ELEM_TYPE_ENUMERATED) {
        unsigned items = snd_ctl_elem_info_get_items(info), item = 0;
        for (; item < items; item++) {
            snd_ctl_elem_info_set_item(info, item);
            if (snd_ctl_elem_info(ctl, info) < 0) goto done;
            if (!strcmp(snd_ctl_elem_info_get_item_name(info), value)) break;
        }
        if (item == items) goto done;
        number = item;
    } else if (!strcmp(value, "on") || !strcmp(value, "off")) number = value[1] == 'n';
    else number = strtol(value, NULL, 10);
    snd_ctl_elem_value_set_id(element, id);
    for (unsigned i = 0; i < snd_ctl_elem_info_get_count(info); i++) {
        if (snd_ctl_elem_info_get_type(info) == SND_CTL_ELEM_TYPE_ENUMERATED) snd_ctl_elem_value_set_enumerated(element, i, (unsigned)number);
        else snd_ctl_elem_value_set_integer(element, i, number);
    }
    result = snd_ctl_elem_write(ctl, element) < 0 ? -1 : 0;
done:
    if (ctl) snd_ctl_close(ctl);
    pthread_mutex_unlock(&alsa_mixer);
    if (result) fprintf(stderr, "flip-audiod: mixer %s=%s failed\n", name, value);
    return result;
}
#endif
static int alsa_outputs_off(void) { return alsa_control("Speaker Switch", "off") | alsa_control("Earpiece Switch", "off"); }
/* The DAC path to the earpiece (1) or the loudspeaker (2), the other output off; on a Bluetooth headset both are. */
static int alsa_output_on(unsigned device)
{
    static const char *const path[][2] = {{"AFE Next Playback Source", "PCM"}, {"DAC Mux", "Normal Path"},
        {"Line Out Source", "Playback"}, {"Lineout Volume", "0"}, {"Handset Source", "Playback"}, {"Handset Volume", "0"}};
    int result = 0;
    for (unsigned i = 0; i < sizeof path / sizeof *path; i++) result |= alsa_control(path[i][0], path[i][1]);
    if (sco_device((int)device)) return result | alsa_outputs_off();
    result |= alsa_control(device == 2 ? "Earpiece Switch" : "Speaker Switch", "off");
    return result | alsa_control(device == 2 ? "Speaker Switch" : "Earpiece Switch", "on");
}
static int alsa_mic(bool on)
{
    if (!on) return alsa_control("Mic Switch", "off");
    static const char *const path[][2] = {{"Mic Type Mux", "ACC"}, {"PGA L Mux", "AIN0"}, {"PGA R Mux", "AIN0"}, {"Mic Volume", "2"}};
    int result = 0;
    for (unsigned i = 0; i < sizeof path / sizeof *path; i++) result |= alsa_control(path[i][0], path[i][1]);
    return result | alsa_control("Mic Switch", alsa_muted ? "off" : "on");
}

/* NAME as a PCM in exactly CHANNELS x RATE, S16, with LATENCY us of buffer (a pause or a stop is heard within it):
 * 100 ms on the card; a Bluetooth link needs more to ride out radio gaps (Wi-Fi shares the antenna). */
static snd_pcm_t *alsa_pcm(const char *name, unsigned latency, snd_pcm_stream_t direction, unsigned channels, unsigned rate)
{
    snd_pcm_t *pcm = NULL;
    if (snd_pcm_open(&pcm, name, direction, 0) < 0) return NULL;
    if (snd_pcm_set_params(pcm, SND_PCM_FORMAT_S16_LE, SND_PCM_ACCESS_RW_INTERLEAVED, channels, rate, 1, latency) < 0) {
        snd_pcm_close(pcm); return NULL;
    }
    return pcm;
}
static struct alsa_stream *alsa_open(const char *name, unsigned latency, unsigned device, snd_pcm_stream_t direction,
    unsigned channels, unsigned rate)
{
    struct alsa_stream *s = calloc(1, sizeof *s);
    if (!s) return NULL;
    s->device = device; s->frame_bytes = channels * 2; s->channels = channels; s->rate = rate;
    if (!(s->pcm = alsa_pcm(name, latency, direction, channels, rate))) { free(s); return NULL; }
    return s;
}
/* S as a stream that runs until it is closed: silence wherever nothing was written, no stop on an underrun or an
 * overrun (nothing reads the capture: it only keeps the microphone path running for the modem). */
static int alsa_run_free(struct alsa_stream *s)
{
    snd_pcm_sw_params_t *sw; snd_pcm_uframes_t boundary;
    snd_pcm_sw_params_alloca(&sw);
    if (snd_pcm_sw_params_current(s->pcm, sw) < 0 || snd_pcm_sw_params_get_boundary(sw, &boundary) < 0 ||
        snd_pcm_sw_params_set_stop_threshold(s->pcm, sw, boundary) < 0 ||
        snd_pcm_sw_params_set_silence_threshold(s->pcm, sw, 0) < 0 ||
        snd_pcm_sw_params_set_silence_size(s->pcm, sw, boundary) < 0 || snd_pcm_sw_params(s->pcm, sw) < 0) return -1;
    /* A playback starts the card only with samples in it: through "plug" a start with nothing written left the card's
     * stream prepared, never running, and a call's audio never reached the DAC (heard by the owner on the phone,
     * 2026-12-23: the amplifier's click, then silence). So silence is written first: a call's whole buffer, else a period. */
    if (snd_pcm_stream(s->pcm) == SND_PCM_STREAM_PLAYBACK) {
        snd_pcm_uframes_t buffer, period;
        if (snd_pcm_get_params(s->pcm, &buffer, &period) < 0) return -1;
        if (!s->call && period < buffer) buffer = period;
        void *zero = calloc(buffer, s->frame_bytes);
        snd_pcm_sframes_t n = zero ? snd_pcm_writei(s->pcm, zero, buffer) : -ENOMEM;
        free(zero);
        if (n < 0) return -1;
    }
    return snd_pcm_state(s->pcm) == SND_PCM_STATE_RUNNING || snd_pcm_start(s->pcm) >= 0 ? 0 : -1;
}
/* Silence first, then the output. */
static int alsa_start(struct alsa_stream *s)
{
    if (snd_pcm_state(s->pcm) != SND_PCM_STATE_RUNNING && ((snd_pcm_state(s->pcm) != SND_PCM_STATE_PREPARED &&
        snd_pcm_prepare(s->pcm) < 0) || alsa_run_free(s))) return -1;
    if (!s->output_on && alsa_output_on(s->device)) { alsa_outputs_off(); return -1; }
    s->output_on = true;
    return 0;
}
/* The output first, then the silence. */
static void alsa_stop(struct alsa_stream *s)
{
    if (!s->bluetooth) alsa_outputs_off();
    s->output_on = false;
    snd_pcm_drop(s->pcm);
}
static void alsa_free(struct alsa_stream *s) { alsa_stop(s); snd_pcm_close(s->pcm); free(s); }

/* The stream that rests with its output on: `kept` after its sound ended (the next sound takes it over), or still the
 * daemon's, paused. A thread stops it WARM_MS later. All under warm_lock, as is every start of a stream. */
static pthread_mutex_t warm_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t warm_changed;
static struct alsa_stream *warm;
static bool warm_kept, warm_thread;
static long long warm_until;
static void *warm_watch(void *unused)
{
    (void)unused;
    pthread_mutex_lock(&warm_lock);
    for (;;) {
        if (!warm) { pthread_cond_wait(&warm_changed, &warm_lock); continue; }
        if (now_ms() < warm_until) {
            struct timespec until = {.tv_sec = warm_until / 1000, .tv_nsec = warm_until % 1000 * 1000000};
            pthread_cond_timedwait(&warm_changed, &warm_lock, &until);
            continue;
        }
        if (warm_kept) alsa_free(warm); else alsa_stop(warm);
        warm = NULL;
    }
    return NULL;
}
/* S rests from now on; false: nothing would ever stop it. */
static bool warm_rest(struct alsa_stream *s, bool kept)
{
    pthread_mutex_lock(&warm_lock);
    if (!warm_thread) {
        pthread_condattr_t clock; pthread_t thread;
        pthread_condattr_init(&clock); pthread_condattr_setclock(&clock, CLOCK_MONOTONIC);      /* now_ms() */
        pthread_cond_init(&warm_changed, &clock); pthread_condattr_destroy(&clock);
        if (!pthread_create(&thread, NULL, warm_watch, NULL)) { pthread_detach(thread); warm_thread = true; }
    }
    if (warm_thread) { warm = s; warm_kept = kept; warm_until = now_ms() + WARM_MS; pthread_cond_signal(&warm_changed); }
    pthread_mutex_unlock(&warm_lock);
    return warm_thread;
}
/* The kept stream if it is on DEVICE at RATE; another one is closed, as the card has one (0, 0: any). */
static struct alsa_stream *warm_take(unsigned device, unsigned rate)
{
    pthread_mutex_lock(&warm_lock);
    struct alsa_stream *s = warm_kept ? warm : NULL;
    if (s) warm = NULL;
    if (s && (s->device != device || s->rate != rate)) { alsa_free(s); s = NULL; }
    pthread_mutex_unlock(&warm_lock);
    return s;
}

static void *alsa_output_open(void *h, unsigned device, int *format, unsigned *mask, unsigned *rate, int *status)
{
    (void)h;
    *status = -1;
    bool media = device & OUTPUT_BLUETOOTH;
    device &= ~OUTPUT_BLUETOOTH;
    if ((device != 1 && device != 2 && !sco_device((int)device)) || *format != 1 || (*mask != 1 && *mask != 3) || *rate < 8000 || *rate > 48000) return NULL;
    unsigned channels = *mask == 1 ? 1 : 2;
    struct alsa_stream *call = call_stream;
    if (call && call->call && call->pcm && call->channels == channels && call->rate == *rate) {
        /* A call moving to DEVICE: the card has one playback stream, so the new call stream takes the running one
         * over; the old one, closed next, then has nothing left to close or turn off. */
        struct alsa_stream *s = malloc(sizeof *s);
        if (!s || alsa_output_on(device)) { free(s); alsa_output_on(call->device); return NULL; }
        *s = *call; s->device = device; call->pcm = NULL; *status = 0;
        return s;
    }
    struct alsa_stream *s = media ? alsa_open(ALSA_PCM_BLUETOOTH, 200000, device, SND_PCM_STREAM_PLAYBACK, channels, *rate) : NULL;
    if (s) { s->bluetooth = s->output_on = true; *status = 0; return s; }
    if (!(s = warm_take(device, *rate)) && !(s = alsa_open(ALSA_PCM, 100000, device, SND_PCM_STREAM_PLAYBACK, 2, *rate))) return NULL;
    s->channels = channels; s->doubled = channels == 1;
    if (alsa_start(s)) { alsa_free(s); return NULL; }
    *status = 0;
    return s;
}
/* Writes all of it or reports less (the daemon then ends the stream): an underrun is recovered once per write. */
static int alsa_output_write(void *stream, const void *data, unsigned bytes)
{
    struct alsa_stream *s = stream;
    if (!s->pcm) return -1;                          /* a call stream that could not be opened again */
    if (!s->bluetooth) {
        pthread_mutex_lock(&warm_lock);
        if (warm == s) warm = NULL;
        int ready = alsa_start(s);
        pthread_mutex_unlock(&warm_lock);
        if (ready) return -1;
        /* The stream never stops (silence between sounds): samples written after a gap start now, not in the past. The gap is
         * written as silence: snd_pcm_forward moves the converter of a sound that is not at the card's rate but not the
         * card, and as much of a voicemail's start as the gap was long went unheard (the owner, 2026-12-30). Where the card
         * is now is asked of the kernel: avail_update knows it as of its last interrupt, up to 10 ms ago (measured), as
         * long as a key's click, which was then cut or not heard at all (the owner on the phone, 2026-12-30). */
        static const short silence[2 * 4800];
        snd_pcm_uframes_t buffer, period;
        snd_pcm_sframes_t gap;                       /* asked again: the card goes on while a long gap is written */
        if (!snd_pcm_get_params(s->pcm, &buffer, &period))
            while ((gap = snd_pcm_avail(s->pcm) - (snd_pcm_sframes_t)buffer) > 0) {
                snd_pcm_uframes_t n = (snd_pcm_uframes_t)gap + s->rate * ALSA_LEAD_MS / 1000;
                if (snd_pcm_writei(s->pcm, silence, n < 4800 ? n : 4800) <= 0) break;
            }
    }
    const char *p = data;
    unsigned written = s->channels * 2;              /* bytes of DATA in a frame */
    snd_pcm_uframes_t left = bytes / written;
    while (left) {
        short twice[2 * 480]; const void *from = p; snd_pcm_uframes_t count = left;
        if (s->doubled) {
            if (count > 480) count = 480;
            for (unsigned i = 0; i < count; i++) twice[2 * i] = twice[2 * i + 1] = ((const short *)(const void *)p)[i];
            from = twice;
        }
        snd_pcm_sframes_t n = snd_pcm_writei(s->pcm, from, count);
        if (n == -EPIPE || n == -ESTRPIPE || n == -EINTR) { if (snd_pcm_recover(s->pcm, (int)n, 1) < 0) break; continue; }
        if (n < 0) break;
        p += n * written; left -= (snd_pcm_uframes_t)n;
    }
    return (int)(p - (const char *)data);
}
/* Paused: the samples queued are taken back, silence plays on and the output rests; the next write goes on from there. */
static int alsa_output_standby(void *stream, int force)
{
    (void)force;
    struct alsa_stream *s = stream;
    if (!s->pcm) return -1;
    if (s->bluetooth) { snd_pcm_drop(s->pcm); snd_pcm_prepare(s->pcm); return 0; }     /* a headset that went is silent too */
    snd_pcm_uframes_t buffer, period;
    snd_pcm_sframes_t back = snd_pcm_rewindable(s->pcm);
    if (back > 0) snd_pcm_rewind(s->pcm, (snd_pcm_uframes_t)back);
    if (snd_pcm_get_params(s->pcm, &buffer, &period) < 0) return -1;
    unsigned bytes = (unsigned)buffer * s->channels * 2;
    void *zero = calloc(1, bytes);
    int result = zero && alsa_output_write(s, zero, bytes) == (int)bytes ? 0 : -1;
    free(zero);
    if (!result && !s->call && !warm_rest(s, false)) alsa_stop(s);
    return result;
}
/* STREAM played on a headset, not on the phone: when it breaks, the headset went. */
static bool alsa_output_lost(void *stream) { return ((struct alsa_stream *)stream)->bluetooth; }
static void alsa_output_close(void *h, void *stream)
{
    (void)h;
    struct alsa_stream *s = stream;
    if (!s->pcm) { free(s); return; }                /* a call stream another one took over */
    if (s->bluetooth) { snd_pcm_drain(s->pcm); snd_pcm_close(s->pcm); free(s); return; }
    pthread_mutex_lock(&warm_lock);
    if (warm == s) warm = NULL;
    pthread_mutex_unlock(&warm_lock);
    snd_pcm_sframes_t queued = 0;
    if (!s->call && s->output_on && snd_pcm_state(s->pcm) == SND_PCM_STATE_RUNNING) {
        if (snd_pcm_delay(s->pcm, &queued) >= 0 && queued > 0 && queued < (snd_pcm_sframes_t)s->rate)
            usleep((unsigned)(queued * 1000000LL / s->rate));                   /* the end of a sound is heard */
        if (warm_rest(s, true)) return;
    }
    alsa_free(s);
}
/* The phone's microphone (0x80000004); a headset microphone does not exist here. Mono at the asked rate, 16 kHz. */
static void *alsa_input_open(void *h, unsigned device, int *format, unsigned *mask, unsigned *rate, int *status, unsigned acoustics)
{
    (void)h; (void)acoustics;
    *status = -1;
    if (device != 0x80000004u || *format != 1 || *rate < 8000 || *rate > 48000) return NULL;
    *mask = 0x10;
    warm_take(0, 0);                                 /* the amplifier going off would be heard in the recording */
    if (alsa_mic(true)) { alsa_mic(false); return NULL; }
    struct alsa_stream *s = alsa_open(ALSA_PCM, 100000, device, SND_PCM_STREAM_CAPTURE, 1, *rate);
    if (!s) { alsa_mic(false); return NULL; }
    *status = 0;
    return s;
}
static int alsa_input_read(void *stream, void *data, int bytes)
{
    struct alsa_stream *s = stream;
    for (;;) {
        snd_pcm_sframes_t n = snd_pcm_readi(s->pcm, data, (snd_pcm_uframes_t)bytes / s->frame_bytes);
        if (n == -EPIPE || n == -ESTRPIPE || n == -EINTR) { if (snd_pcm_recover(s->pcm, (int)n, 1) < 0) return -1; continue; }
        return n < 0 ? -1 : (int)(n * s->frame_bytes);
    }
}
static void alsa_input_close(void *h, void *stream)
{
    (void)h;
    struct alsa_stream *s = stream;
    snd_pcm_drop(s->pcm); snd_pcm_close(s->pcm); free(s);
    alsa_mic(false);
}
/* The modem's speech DSP: messages on its speech channel, each the 16-byte CCCI header (stock audio.primary.mt6739.so,
 * SpeechMessengerNormal). A mailbox is the header alone, with its parameters in it; a payload follows the header with a
 * sync word, its type and its size. The modem acks a request with its id | 0x8000. */
static int speech_fd = -1;
static struct alsa_stream *call_capture;
static bool bt_wide, bt_nrec;                   /* the headset's link: 16 kHz; the phone cancels its echo (AT+NREC) */
static bool speech_bluetooth, speech_muted;     /* what the modem was told since speech is on */
enum { SPEECH_UPLINK_MUTE = 0x2F02, SPEECH_ON = 0x2F20, SPEECH_OFF = 0x2F21, SPEECH_DEVICE_CHANGED = 0x2F2B,
       SPEECH_INFO_TYPE = 25, SPEECH_INFO_BYTES = 128, BT_ECHO_DELAY_MS = 200 /* stock BtInfo_AudioParam.xml, every headset */ };
static int speech_send(unsigned short id, unsigned parameter, const unsigned char *info, unsigned short bytes)
{
    unsigned char m[16 + 6 + SPEECH_INFO_BYTES] = {0};
    size_t n = 16;
    if (!info) {                                     /* mailbox: 0xffffffff, parameter, id, channel 5, parameter */
        memset(m, 0xff, 4); m[4] = parameter & 0xff; m[5] = parameter >> 8; m[6] = id & 0xff; m[7] = id >> 8; m[8] = 5;
    } else {                                         /* payload: 0, 0, channel 5, size, id; sync, type, size, data */
        m[8] = 5; m[12] = (bytes + 6) & 0xff; m[13] = (bytes + 6) >> 8; m[14] = id & 0xff; m[15] = id >> 8;
        m[16] = 0xa2; m[17] = 0xa2; m[18] = SPEECH_INFO_TYPE; m[20] = bytes & 0xff; m[21] = bytes >> 8;
        memcpy(m + 22, info, bytes); n = 22 + bytes;
    }
    return write(speech_fd, m, n) == (ssize_t)n ? 0 : -1;
}
/* The modem's ack of ID within a second; other messages on the way (its codec report, buffers) are skipped. */
static int speech_ack(unsigned short id)
{
    long long end = now_ms() + 1000;
    unsigned char m[4096];
    for (long long left; (left = end - now_ms()) > 0;) {
        struct pollfd p = {speech_fd, POLLIN, 0};
        if (poll(&p, 1, (int)left) <= 0) break;
        ssize_t n = read(speech_fd, m, sizeof m);
        if (n < 0 && errno != EINTR && errno != EAGAIN) break;
        if (n >= 16 && !memcmp(m, "\xff\xff\xff\xff", 4) && (m[6] | m[7] << 8) == (id | 0x8000)) return 0;
    }
    return -1;
}
static int speech_mailbox(unsigned short id, unsigned parameter) { return speech_send(id, parameter, NULL, 0) || speech_ack(id) ? -1 : 0; }
/* The microphone's mute at the modem: a Bluetooth headset's voice passes no switch of the card. */
static int speech_mute(bool to)
{
    if (speech_fd < 0 || to == speech_muted) return 0;
    if (speech_mailbox(SPEECH_UPLINK_MUTE, to)) return -1;
    speech_muted = to;
    return 0;
}
static void speech_close(void)
{
    if (speech_fd < 0) return;
    if (speech_mute(false) | speech_mailbox(SPEECH_OFF, 0)) fprintf(stderr, "flip-audiod: speech off not acknowledged\n");
    close(speech_fd); speech_fd = -1;
}
/* Where the call's voice is, as message ID: the info block's application 0 (a call); byte 1, 2 for a Bluetooth headset;
 * byte 2, its rate, 0 for 8 kHz and 1 for 16 kHz, which the card always runs at; the echo delay of a headset. 0 or -1. */
static int speech_device(unsigned short id, bool bluetooth)
{
    unsigned char info[SPEECH_INFO_BYTES] = {0};
    info[1] = bluetooth ? 2 : 0; info[2] = !bluetooth || bt_wide; info[14] = bluetooth && bt_nrec ? BT_ECHO_DELAY_MS : 0;
    if (speech_send(id, 0, info, sizeof info) || speech_ack(id)) return -1;
    speech_bluetooth = bluetooth;
    return 0;
}
static int speech_open(bool bluetooth)
{
    speech_fd = open(SPEECH_DEVICE, O_RDWR | O_NONBLOCK | O_CLOEXEC);
    if (speech_fd < 0) { fprintf(stderr, "flip-audiod: %s: %s\n", SPEECH_DEVICE, strerror(errno)); return -1; }
    unsigned char stale[4096];
    while (read(speech_fd, stale, sizeof stale) > 0) {}         /* whatever an earlier call left queued */
    speech_muted = false;
    if (!speech_device(SPEECH_ON, bluetooth)) return 0;
    fprintf(stderr, "flip-audiod: speech on not acknowledged\n");
    close(speech_fd); speech_fd = -1;
    return -1;
}
/* The daemon's call stream S moved to "flip_call" (the card at the modem's 16 kHz; S keeps its own format), running.
 * The card has one playback stream, so the old one is closed first, and opened again if the move fails. */
static int alsa_call_stream(struct alsa_stream *s)
{
    if (s->call) return 0;
    snd_pcm_drop(s->pcm); snd_pcm_close(s->pcm);
    s->doubled = false; s->frame_bytes = s->channels * 2; s->call = true;
    if ((s->pcm = alsa_pcm(ALSA_PCM_CALL, 100000, SND_PCM_STREAM_PLAYBACK, s->channels, s->rate)) && !alsa_run_free(s)) return 0;
    s->call = false;
    if (s->pcm) snd_pcm_close(s->pcm);
    if (!(s->pcm = alsa_pcm(ALSA_PCM, 100000, SND_PCM_STREAM_PLAYBACK, s->channels, s->rate))) fprintf(stderr, "flip-audiod: the call stream could not be opened again\n");
    return -1;
}
static void alsa_call_end(void)
{
    speech_close();
    alsa_control("Modem Voice Switch", "off");
    if (call_capture) { snd_pcm_drop(call_capture->pcm); snd_pcm_close(call_capture->pcm); free(call_capture); call_capture = NULL; }
    if (!__atomic_load_n(&recording, __ATOMIC_RELAXED)) alsa_mic(false);
}
/* Mode 0 (normal) closes speech; 2 (in call) is entered by the route that follows (stock setMode, then the routing). */
static int alsa_set_mode(void *h, int mode)
{
    (void)h;
    if (mode != 0 && mode != 2) return -1;
    if (!mode) alsa_call_end();
    return 0;
}
/* The card's side of a call: the microphone and the modem's switch, both off while a Bluetooth headset has it. */
static int alsa_call_card(bool on)
{
    return on ? alsa_mic(true) | alsa_control("Modem Voice Switch", "on") : alsa_control("Modem Voice Switch", "off") | alsa_mic(false);
}
/* A call on the earpiece (1), the loudspeaker (2) or a Bluetooth headset, whose output the daemon's call stream has
 * already turned on (a headset: off). The first route opens speech; a later one moves the call stream (its output is the
 * new device's) and, to or from a headset, the modem. */
static int alsa_call_route(void *m, unsigned device)
{
    (void)m;
    bool bluetooth = sco_device((int)device);
    if ((device != 1 && device != 2 && !bluetooth) || !call_stream || alsa_call_stream(call_stream)) return -1;
    if (speech_fd >= 0) {
        if (!bluetooth && !speech_bluetooth) return 0;
        if (bluetooth && (alsa_call_card(false) || speech_mute(alsa_muted))) return -1;
        if (speech_device(SPEECH_DEVICE_CHANGED, bluetooth)) { fprintf(stderr, "flip-audiod: the modem did not move the call\n"); return -1; }
        return bluetooth ? 0 : alsa_call_card(true) | speech_mute(false);
    }
    if (__atomic_load_n(&recording, __ATOMIC_RELAXED)) return -1;      /* the one capture path is in use */
    if (alsa_control("VUL Capture Source", "ADC") || (!bluetooth && alsa_mic(true))) goto fail;
    unsigned rate = 16000;
    call_capture = alsa_open(ALSA_PCM_CALL, 100000, 0x80000004u, SND_PCM_STREAM_CAPTURE, 1, rate);
    if (!call_capture || alsa_run_free(call_capture) || alsa_call_card(!bluetooth) || speech_open(bluetooth)) goto fail;
    return bluetooth ? speech_mute(alsa_muted) : 0;
fail:
    alsa_call_end();
    return -1;
}
static unsigned alsa_call_is_open(void *m) { (void)m; return speech_fd >= 0; }
/* The call level 1..7: the modem's digital gain stays at its default and the whole level is the analog gain of the
 * output in use, 3 steps a level. The control is inverted from the register (mt6357.c, invert 1): index 0 is -10 dB,
 * the quietest, and 18 is +8 dB (it was taken the other way round until 2026-12-23: the top level was the quietest).
 * A Bluetooth headset has its own level, which the hands-free service tells it (+VGS): nothing to set here. */
static int alsa_modem_level(void *m, int stream, int device, int level)
{
    (void)m; (void)stream;
    return (device == 1 || device == 2 || sco_device(device)) && level >= 1 && level <= (sco_device(device) ? SCO_LEVELS : CALL_LEVELS) ? 0 : -1;
}
static int alsa_analog_level(void *m, int stream, int device, int level, int force)
{
    (void)force;
    if (sco_device(device)) return alsa_modem_level(m, stream, device, level);
    if ((device != 1 && device != 2) || level < 1 || level > 7) return -1;
    char index[4]; snprintf(index, sizeof index, "%d", 18 - (7 - level) * 3);
    return alsa_control(device == 1 ? "Handset Volume" : "Lineout Volume", index);
}
static int alsa_voice_volume(void *h, float volume) { (void)h; return volume >= 0 && volume <= 1 ? 0 : -1; }
/* The microphone mute (stock setMicMute: also a recording's): the capture switch while the microphone is in use, the
 * modem's own mute while a Bluetooth headset has the call. */
static int alsa_mic_mute(void *h, int muted)
{
    (void)h;
    alsa_muted = muted;
    if (speech_fd >= 0 && speech_bluetooth) return speech_mute(muted);
    return __atomic_load_n(&recording, __ATOMIC_RELAXED) || speech_fd >= 0 ? alsa_control("Mic Switch", muted ? "off" : "on") : 0;
}
/* What sco_command says of the headset's link; the route itself follows as the call's device. */
static int alsa_set_parameters(void *h, const void *text)
{
    (void)h;
    const char *pairs = *(char *const *)text;
    if (!pairs) return -1;
    const char *wide = strstr(pairs, "bt_wbs="), *nrec = strstr(pairs, "bt_headset_nrec=");
    if (wide) bt_wide = !strcmp(wide, "bt_wbs=on");
    if (nrec) bt_nrec = !strcmp(nrec, "bt_headset_nrec=on");
    return 0;
}
static void alsa_string8_new(void *text, const char *pairs) { *(char **)text = strdup(pairs); }
static void alsa_string8_delete(void *text) { free(*(char **)text); *(char **)text = NULL; }
/* The service socket systemd made (vortex-audio.socket): this daemon runs as the interface's user, which cannot
 * create /run/flip-audio.sock. -1 without one. */
static int alsa_listener(void)
{
    const char *pid = getenv("LISTEN_PID"), *fds = getenv("LISTEN_FDS");
    if (!pid || !fds || strtol(pid, NULL, 10) != getpid() || strcmp(fds, "1")) return -1;
    unsetenv("LISTEN_PID"); unsetenv("LISTEN_FDS"); unsetenv("LISTEN_FDNAMES");
    fcntl(3, F_SETFD, FD_CLOEXEC);
    return 3;
}
/* alsa-lib's messages, except BlueALSA's: with no headset connected every loudspeaker stream tries it first and fails. */
static void alsa_log(const char *file, int line, const char *function, int err, const char *format, ...)
{
    if (file && strstr(file, "bluealsa")) return;
    va_list args;
    va_start(args, format);
    fprintf(stderr, "ALSA lib %s:%d:(%s) ", file ? file : "?", line, function ? function : "?");
    vfprintf(stderr, format, args);
    if (err) fprintf(stderr, ": %s", snd_strerror(err));
    fputc('\n', stderr);
    va_end(args);
}
static void alsa_load(void)
{
    snd_lib_error_set_handler(alsa_log);
    hardware = manager = (void *)1;
    output_open = alsa_output_open; output_write = alsa_output_write; output_close = alsa_output_close;
    output_standby = alsa_output_standby; output_lost = alsa_output_lost;
    input_open = alsa_input_open; input_read = alsa_input_read; input_close = alsa_input_close;
    set_parameters = alsa_set_parameters; string8_new = alsa_string8_new; string8_delete = alsa_string8_delete;
    set_mode = alsa_set_mode; call_route = alsa_call_route; call_is_open = alsa_call_is_open;
    call_modem_level = alsa_modem_level; call_analog_level = alsa_analog_level; voice_volume = alsa_voice_volume;
    mic_mute = alsa_mic_mute;
    alsa_outputs_off(); alsa_mic(false);       /* whatever a crashed instance left on */
    alsa_control("Modem Voice Switch", "off");
}

/* 1. The speaker's amplifier pops when it is switched, so flip-audiod-alsa.h switches it rarely and only while silence plays.
 * 2. A call on a Bluetooth headset: what the modem is told and which of the card's switches are on. 3. Media on one.
 * The real backend on alsa-lib's own "file" and "null" devices, with the card's controls written to a log and a stand-in for
 * the modem's speech channel. */
#define FLIP_AUDIO_ALSA
#define FLIP_ALSA_TEST_CONTROL
static int alsa_control(const char *name, const char *value);
/* The card's clock after a gap: GAP frames past the last sample, of which avail_update has not heard of the last period. */
#define _GNU_SOURCE
#include <alsa/asoundlib.h>
static snd_pcm_sframes_t gap, filled;
__attribute__((unused)) static snd_pcm_sframes_t clock_now(snd_pcm_t *pcm) { return gap ? gap : snd_pcm_avail(pcm); }
__attribute__((unused)) static snd_pcm_sframes_t clock_stale(snd_pcm_t *pcm) { return gap ? gap - 1200 : snd_pcm_avail_update(pcm); }
static snd_pcm_sframes_t clock_write(snd_pcm_t *pcm, const void *data, snd_pcm_uframes_t frames)
{ snd_pcm_sframes_t n = snd_pcm_writei(pcm, data, frames); if (gap && n > 0) { filled += n; if ((gap -= n) < 0) gap = 0; } return n; }
/* The modem's speech channel: a socket pair with modem() at the other end. */
#include <fcntl.h>
#include <stdbool.h>
#include <sys/socket.h>
#include <unistd.h>
static int modem_fd = -1, modem_deaf;
__attribute__((unused)) static int speech_or_open(const char *path, int flags, ...)
{
    int pair[2];
    if (strcmp(path, "/dev/vortex-ccci-aud")) return open(path, flags, 0600);
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0, pair)) return -1;
    if (modem_fd >= 0) close(modem_fd);
    __atomic_store_n(&modem_fd, pair[1], __ATOMIC_RELEASE);
    return pair[0];
}
static bool headset_gone;
static snd_pcm_sframes_t link_write(snd_pcm_t *pcm, const void *data, snd_pcm_uframes_t frames)
{ return headset_gone ? -ENODEV : clock_write(pcm, data, frames); }
#define open speech_or_open
#define snd_pcm_avail clock_now
#define snd_pcm_avail_update clock_stale
#define snd_pcm_writei link_write
#define main daemon_main
#include "../build/tools/flip-audiod.c"
#undef main
#undef open
#include <assert.h>

/* The card's switches, as letters in the order below while they are on; what the modem heard, as "ID:info bytes". */
static char heard[400];
static pthread_mutex_t heard_lock = PTHREAD_MUTEX_INITIALIZER;
static const char *const switch_names[] = {"Speaker Switch", "Earpiece Switch", "Mic Switch", "Modem Voice Switch"};
static bool switch_on[4];
static const char *switches(void)
{
    static char text[5]; char *t = text;
    for (int i = 0; i < 4; i++) if (switch_on[i]) *t++ = "SEMV"[i];
    *t = 0;
    return text;
}
static void *modem(void *unused)
{
    (void)unused;
    for (;;) {
        unsigned char m[300], ack[16] = {0xff, 0xff, 0xff, 0xff};
        int fd = __atomic_load_n(&modem_fd, __ATOMIC_ACQUIRE);
        ssize_t n = fd < 0 ? -1 : read(fd, m, sizeof m);
        if (n <= 0) { usleep(1000); continue; }
        bool mailbox = m[0] == 0xff; const unsigned char *id = mailbox ? m + 6 : m + 14;
        assert(mailbox ? n == 16 : n == 150 && m[16] == 0xa2 && m[18] == 25 && m[20] == 128);
        pthread_mutex_lock(&heard_lock);
        size_t end = strlen(heard);
        if (mailbox) snprintf(heard + end, sizeof heard - end, "%02x%02x:%d ", id[1], id[0], m[4]);
        else snprintf(heard + end, sizeof heard - end, "%02x%02x:%d,%d,%d ", id[1], id[0], m[22 + 1], m[22 + 2], m[22 + 14]);
        pthread_mutex_unlock(&heard_lock);
        ack[6] = id[0]; ack[7] = id[1] | 0x80;
        if (!modem_deaf || modem_deaf != (id[0] | id[1] << 8)) assert(write(fd, ack, sizeof ack) == sizeof ack);
    }
    return NULL;
}
/* COMMAND answered with ANSWER; since then the modem heard WORDS and the switches in ON are on. */
static bool did(const char *command, const char *answer, const char *words, const char *on)
{
    int pair[2]; char text[300] = "";
    assert(!socketpair(AF_UNIX, SOCK_STREAM, 0, pair));
    heard[0] = 0;
    execute(command, pair[0]); close(pair[0]);
    for (ssize_t n; (n = read(pair[1], text + strlen(text), sizeof text - 1 - strlen(text))) > 0;) {}
    close(pair[1]);
    pthread_mutex_lock(&heard_lock);
    bool right = strstr(text, answer) && (!words || !strcmp(heard, words)) && (!on || !strcmp(switches(), on));
    if (!right) fprintf(stderr, "%s: said \"%s\", modem \"%s\", switches \"%s\"\n", command, text, heard, switches());
    pthread_mutex_unlock(&heard_lock);
    return right;
}
static void calls(void)
{
    pthread_t thread;
    assert(!pthread_create(&thread, NULL, modem, NULL));
    /* On the earpiece, to the headset and back; muted on the way; the headset's own level is not the card's. */
    assert(did("call receiver", "OK", "2f20:0,1,0 ", "EMV"));
    assert(did("sco headset nb nrec Test", "OK", "2f2b:2,0,200 ", ""));
    assert(did("status", "call=32 ", "", ""));
    assert(did("mute 1", "OK", "2f02:1 ", ""));
    assert(did("volume 100", "OK", "", ""));
    assert(did("call speaker", "OK", "2f2b:0,1,0 2f02:0 ", "SV"));      /* still muted, now at the card */
    assert(did("mute 0", "OK", "", "SMV"));
    assert(did("call receiver", "OK", "2f2b:2,0,200 ", ""));            /* the call's own route: the headset */
    assert(did("sco off", "OK", "2f2b:0,1,0 ", "EMV"));
    assert(did("mute 1", "OK", "", "EV"));
    assert(did("sco carkit wb no-nrec", "OK", "2f02:1 2f2b:2,1,0 ", ""));
    assert(did("call-idle", "OK", "2f02:0 2f21:0 ", ""));
    assert(!call_capture && speech_fd < 0 && !call_stream);
    /* Dialed with the headset's link up already. (The last call was muted: this one starts so, then is told otherwise.) */
    assert(did("call receiver", "OK", "2f20:2,1,0 2f02:1 2f02:0 ", ""));
    assert(did("sco off", "OK", "2f2b:0,1,0 ", "EMV"));
    /* A modem that does not take the headset: the call is back on the phone, audible, and the link is refused. */
    modem_deaf = 0x2f2b;
    assert(did("sco headset nb nrec", "ERROR bluetooth audio failed", "2f2b:2,0,200 2f21:0 2f20:0,1,0 ", "EMV"));
    assert(did("status", "call=1 ", "", NULL) && !sco);
    modem_deaf = 0;
    assert(did("call-idle", "OK", "2f21:0 ", ""));
    puts("calls on a headset: OK");
}
static void media(const char *file)
{
    /* The headset is gone at the first sample: the song waits; played again, it is on whatever is there now. */
    int pair[2]; char text[300] = "";
    assert(sound_device(SOUND_MEDIA) == (2 | OUTPUT_BLUETOOTH) && sound_device(SOUND_ALERTING) == 2 && sound_device(SOUND_NOTIFICATION) == 2);
    assert(!socketpair(AF_UNIX, SOCK_STREAM, 0, pair) && !pipe2(wake_pipe, O_CLOEXEC | O_NONBLOCK));
    headset_gone = true;
    passed_file = open(file, O_RDONLY | O_CLOEXEC); assert(passed_file >= 0);
    execute("playat 0 /x.wav", pair[0]); close(pair[0]);
    for (int i = 0; i < 300 && !did("status", "paused=1", NULL, ""); i++) usleep(10000);
    assert(did("status", "paused=1", NULL, ""));
    assert(did("media-headset", "OK", "", "") && did("status", "paused=1", NULL, ""));
    headset_gone = false;
    assert(did("resume", "OK", NULL, NULL));
    for (ssize_t n; (n = read(pair[1], text + strlen(text), sizeof text - 1 - strlen(text))) > 0;) {}
    assert(strstr(text, "OK\n") && !strcmp(switches(), ""));
    stop_playback();
    puts("media on a headset: OK");
}

static struct alsa_stream *watched;             /* the stream a switch must find running */
static unsigned ons, offs, bad;
static int alsa_control(const char *name, const char *value)
{
    static bool on;
    for (int i = 0; i < 4; i++) if (!strcmp(name, switch_names[i])) switch_on[i] = !strcmp(value, "on");
    if (strcmp(name, "Speaker Switch")) return 0;
    bool to = !strcmp(value, "on");
    if (to != on) {
        if (to) ons++; else offs++;
        if (!to && watched && watched->pcm && snd_pcm_state(watched->pcm) != SND_PCM_STATE_RUNNING) bad++;
    }
    on = to;
    return 0;
}
static struct alsa_stream *sound(unsigned channels, unsigned rate, unsigned ms)
{
    struct alsa_stream *s = output_open_exact(2, channels, rate);
    static short samples[2 * 48000];
    assert(s); watched = s;
    for (unsigned i = 0; i < 2 * 48000; i++) samples[i] = 1000;
    unsigned bytes = rate * ms / 1000 * channels * 2;
    assert(output_write(s, samples, bytes) == (int)bytes);
    return s;
}
int main(int argc, char **argv)
{
    alsa_load();
    if (argc == 2) { calls(); media(argv[1]); return 0; }
    struct alsa_stream *first = sound(1, 48000, 100);
    output_close(hardware, first);
    struct alsa_stream *second = sound(2, 48000, 100);          /* music after a mono sound: the same stream */
    assert(second == first && ons == 1 && !offs);
    snd_pcm_uframes_t buffer, period; short click[960] = {0};
    snd_pcm_get_params(second->pcm, &buffer, &period);
    gap = (snd_pcm_sframes_t)buffer + 7000;                     /* a click after a gap: ahead of the card, not behind it */
    assert(output_write(second, click, sizeof click) == (int)sizeof click && filled > 7000);
    assert(!gap || (gap <= (snd_pcm_sframes_t)buffer && gap + 960 > (snd_pcm_sframes_t)buffer - 480)); gap = 0;
    assert(!output_standby(second, 0) && !offs);                /* a pause rests it */
    warm_until = 0; pthread_cond_signal(&warm_changed); usleep(300000);
    assert(offs == 1 && snd_pcm_state(second->pcm) != SND_PCM_STATE_RUNNING);
    short more[200] = {0};
    assert(output_write(second, more, sizeof more) == (int)sizeof more && ons == 2);        /* played again */
    output_close(hardware, second);
    struct alsa_stream *third = sound(1, 44100, 50);            /* another rate: the card's one stream is given up */
    assert(ons == 3 && offs == 2);
    output_close(hardware, third);
    assert(warm == third);
    assert(!warm_take(0, 0) && !warm && offs == 3);             /* a recording: silent before it begins */
    output_close(hardware, sound(1, 48000, 50));
    pthread_mutex_lock(&warm_lock); warm_until = 0; pthread_cond_signal(&warm_changed); pthread_mutex_unlock(&warm_lock); watched = NULL; usleep(300000);
    assert(!warm && ons == 4 && offs == 4 && !bad);             /* and in the end it is off */
    puts("speaker switching: OK");
    return 0;
}

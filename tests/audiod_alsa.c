/* The speaker's amplifier pops when it is switched, so flip-audiod-alsa.h switches it rarely and only while silence plays.
 * The real backend on alsa-lib's own "file" and "null" devices, with the card's controls written to a log. */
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
#define snd_pcm_avail clock_now
#define snd_pcm_avail_update clock_stale
#define snd_pcm_writei clock_write
#define main daemon_main
#include "../build/tools/flip-audiod.c"
#undef main
#include <assert.h>

static struct alsa_stream *watched;             /* the stream a switch must find running */
static unsigned ons, offs, bad;
static int alsa_control(const char *name, const char *value)
{
    static bool on;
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
int main(void)
{
    alsa_load();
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

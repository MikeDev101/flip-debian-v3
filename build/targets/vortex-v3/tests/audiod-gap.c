/* On the phone, in silence (the outputs are never turned on; needs the sound card free, so no sound in the last 10 s):
 * each sound after a gap must be written ahead of the card, and take its own length. Compiled with -I REPO/build.
 * Failed until 2026-12-30: a 16 kHz sound (voicemail, voice note) after a gap was written into the card's past. */
#define FLIP_AUDIO_ALSA
#define FLIP_ALSA_TEST_CONTROL
static int alsa_control(const char *name, const char *value);
#define main daemon_main
#include "tools/flip-audiod.c"
#undef main
/* only the time the amplifier takes is spent */
static int alsa_control(const char *name, const char *value)
{ if (!strcmp(name, "Speaker Switch") && !strcmp(value, "on")) usleep(60000); return 0; }
static void card(long long *hw, long long *appl)
{
    FILE *f = fopen("/proc/asound/card0/pcm0p/sub0/status", "r"); char l[128]; *hw = *appl = -1;
    while (f && fgets(l, sizeof l, f)) { sscanf(l, "hw_ptr : %lld", hw); sscanf(l, "appl_ptr : %lld", appl); }
    if (f) fclose(f);
}
int main(void)
{
    static const unsigned rates[] = {8000, 16000, 44100, 48000}, gaps[] = {0, 300, 1000, 3000, 9000};
    static short samples[960];
    unsigned bad = 0;
    alsa_load();
    for (unsigned i = 0; i < 960; i++) samples[i] = 1000;
    for (unsigned r = 0; r < sizeof rates / sizeof *rates; r++) for (unsigned g = 0; g < sizeof gaps / sizeof *gaps; g++) {
        usleep(gaps[g] * 1000);
        struct alsa_stream *s = output_open_exact(2, 1, rates[r]);
        if (!s) { puts("the card is busy"); return 1; }
        long long start = now_ms(), hw, appl;
        output_write(s, samples, rates[r] / 100 * 2);         /* 10 ms: far less than the card's buffer holds */
        card(&hw, &appl);
        double ahead = (double)(appl - hw) / 48 - 10;      /* ms; a converter holds back up to a period, 25 ms */
        unsigned writes = rates[r] / 960;
        for (unsigned w = 1; w < writes; w++) output_write(s, samples, sizeof samples);
        output_close(hardware, s);
        long long took = now_ms() - start, length = 10 + (writes - 1) * 960000LL / rates[r];
        bool ok = ahead > -26 && took > length - 30 && took < length + 150;
        bad += !ok;
        printf("%s: %u Hz after %u ms: first sample %+.0f ms, %lld of %lld ms\n", ok ? "ok" : "BAD", rates[r], gaps[g], ahead, took, length);
        fflush(stdout);
    }
    warm_take(0, 0);
    return bad != 0;
}

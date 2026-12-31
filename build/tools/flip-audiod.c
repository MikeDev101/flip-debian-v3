/* Stock audio HAL owner for Debian. Calls, notifications and WAV playback
 * share one HAL instance; media can be interrupted immediately for a call. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>
#include "../../tools/platform/settings/flip_read_setting.h"

static void *hardware, *manager;
static void *(*output_open)(void *, unsigned, int *, unsigned *, unsigned *, int *);
static int (*output_write)(void *, const void *, unsigned);
static void (*output_close)(void *, void *);
static int (*output_standby)(void *, int);
/* The backend that finds a Bluetooth headset itself (flip-audiod-alsa.h) sets this: STREAM plays on one. */
static bool (*output_lost)(void *);
#define OUTPUT_BLUETOOTH 0x80             /* AUDIO_DEVICE_OUT_BLUETOOTH_A2DP: a headset if there is one, else the rest */
static void *(*input_open)(void *, unsigned, int *, unsigned *, unsigned *, int *, unsigned);
static int (*input_read)(void *, void *, int);
static void (*input_close)(void *, void *);
/* A call is entered and left the way the stock framework does it on this firmware (traced from
 * audio.primary.mt6739.so, docs/telephony/stock-audio-debian.md): never by opening the speech controller directly.
 *   set_mode      AudioALSAHardware::setMode: mode policy, then the stream manager's mode; leaving closes speech
 *   call_route    AudioALSAStreamManager::routingOutputDevicePhoneCall: opens speech on the device (or reroutes) and
 *                 applies the voice gain to THAT device; always returns 0, even when it did nothing
 *   call_is_open  AudioALSAStreamManager::isPhoneCallOpen: the only truthful result (a bool: low byte)
 * The stock voice volume takes its device from the first open output stream and falls back to the loudspeaker
 * when there is none, so one silent stream on the call device exists for as long as the call. */
static int (*set_mode)(void *, int);
static int (*call_route)(void *, unsigned);
static unsigned (*call_is_open)(void *);
/* The stock call volume has two halves, both driven by one level 1..7 (docs/ui/volume.md):
 *   analog   voice_volume(float): the earpiece/loudspeaker gain; index (int)(v * 5) + 1, all inside the tuned table
 *   modem    call_modem_level: AudioALSAStreamManager::setVolumeIndex(stream 0, device, level): the speech driver
 *            keeps level - 1 and, with speech on, sends the modem the speech parameters of that level. Level 0
 *            would mute the downlink and is never sent. Always returns 0.
 *   analog   call_analog_level: AudioALSAStreamManager::setAnalogVolume(stream 0, device, level, false), the entry
 *            the stock volume keys use: the same level indexes the tuned earpiece/loudspeaker table (slots 1..7;
 *            slot 0 is a mute level and is never sent). The float above only reaches levels 1..6 and is kept
 *            because the library re-applies its remembered float at every routing; this call follows it. */
static int (*call_modem_level)(void *, int, int, int);
static int (*call_analog_level)(void *, int, int, int, int);
static void *call_stream;
static int (*voice_volume)(void *, float);
static int (*mic_mute)(void *, int);
static int call_device, output_device = 2, volume = 70, muted;
static int volume_saved, modem_level, modem_stream; /* a stored preference exists; what the modem side was last given */
/* A Bluetooth headset's audio link (docs/platform/bluetooth-audio.md). The stock framework announces it to the HAL
 * with parameters, in the order AOSP's HeadsetStateMachine and AudioDeviceBroker send them: bt_wbs (the codec),
 * bt_headset_name and bt_headset_nrec, then BT_SCO=on, and only then does the policy route the call to the SCO
 * device; BT_SCO=off when the link goes. In audio.primary.mt6739.so (AudioALSAHardware::setParameters): BT_SCO sets
 * the "BTCVSD Bypass Switch", bt_wbs the BT rate (8/16 kHz) and the BTCVSD band, bt_headset_nrec the speech
 * enhancement. The call is then routed like any device; the HAL takes its microphone from it
 * (getInputDeviceForPhoneCall: AUDIO_DEVICE_IN_BLUETOOTH_SCO_HEADSET). The HAL's setParameters takes a String8. */
static int (*set_parameters)(void *, const void *);
static void (*string8_new)(void *, const char *), (*string8_delete)(void *);
static int sco;            /* while the link carries audio: AUDIO_DEVICE_OUT_BLUETOOTH_SCO 0x10, _HEADSET 0x20, _CARKIT 0x40 */
static bool sco_device(int device) { return device == 0x10 || device == 0x20 || device == 0x40; }
#define CALL_LEVELS 7
#define CALL_LEVEL_DEFAULT 4              /* ro.config.vc_call_vol_default of the stock image */
#define SCO_LEVELS 15                     /* stock AudioService MAX_STREAM_VOLUME[STREAM_BLUETOOTH_SCO] */
#define SCO_LEVEL_DEFAULT 7               /* stock AudioSystem.DEFAULT_STREAM_VOLUME[STREAM_BLUETOOTH_SCO] */
/* The one stored volume (0..100) as a call level on DEVICE. Floor, so a low setting is the lowest level; the GUI's
 * seven positions (0, 17, 33, 50, 67, 83, 100) use the same rule. Without a stored preference: the stock default.
 * On a Bluetooth headset the stock call volume is STREAM_BLUETOOTH_SCO, 1..15, and the HAL's gain table for SCO
 * devices has 16 entries (AudioMTKGainController::setVoiceVolume clamps the index to 15; 0 mutes). */
static int call_level(int device, int value, int saved)
{
    int levels = sco_device(device) ? SCO_LEVELS : CALL_LEVELS;
    int level = value * levels / 100 + 1;
    return !saved ? (sco_device(device) ? SCO_LEVEL_DEFAULT : CALL_LEVEL_DEFAULT) : level > levels ? levels : level;
}
/* The stream the level belongs to: AUDIO_STREAM_BLUETOOTH_SCO (6) on a headset link, else AUDIO_STREAM_VOICE_CALL
 * (0); AudioALSAStreamManager::setVolumeIndex takes only these two. */
static int call_stream_type(int device) { return sco_device(device) ? 6 : 0; }
#include "flip-device-state.h"
#include "flip-jack.h"
/* Host tests: root's markers are the test user's (flip-run-file.h's seam), for every suite that builds this daemon
 * with FLIP_AUDIO_HOST_TEST; a phone build never defines it. */
#if defined(FLIP_AUDIO_HOST_TEST) && !defined(FLIP_RUN_ROOT)
#define FLIP_RUN_ROOT flip_run_env_owner()
#endif
#include "flip-run-file.h"
static int quiet(void)
{
    const char *path = "/run/flip-quiet-test";
#ifdef FLIP_AUDIO_HOST_TEST
    if (getenv("FLIP_AUDIO_QUIET")) path = getenv("FLIP_AUDIO_QUIET");
#endif
    return flip_run_marker(path);                   /* root's marker only */
}
/* One ring lasts at most this long. Stock rings until Telecom stops it; this bound only ends a ring whose stop
 * was lost. The call event starts a new one on the next ringing snapshot. Host builds may shorten it to test it. */
static long long ring_limit_ms(void)
{
#ifdef FLIP_AUDIO_HOST_TEST
    if (getenv("FLIP_AUDIO_RING_MS")) return atoll(getenv("FLIP_AUDIO_RING_MS"));
#endif
    return 120000;
}
/* Paused playback releases the HAL output after 70 s of inactivity (one monotonic deadline per pause). */
static long long pause_limit_ms(void)
{
#ifdef FLIP_AUDIO_HOST_TEST
    if (getenv("FLIP_AUDIO_PAUSE_MS")) return atoll(getenv("FLIP_AUDIO_PAUSE_MS"));
#endif
    return 70000;
}
/* An alarm rings until the interface stops it (Stop, Snooze, its silence time, a call). This bound only ends one
 * whose stop was lost; it is longer than the longest silence time the interface offers (25 minutes, stock). */
static long long alarm_limit_ms(void)
{
#ifdef FLIP_AUDIO_HOST_TEST
    if (getenv("FLIP_AUDIO_ALARM_MS")) return atoll(getenv("FLIP_AUDIO_ALARM_MS"));
#endif
    return 30 * 60000;
}
static int ring_silenced(void)
{
    const char *path = "/run/flip-ui/call-silenced";
#ifdef FLIP_AUDIO_HOST_TEST
    if (getenv("FLIP_AUDIO_TEST_SILENCED")) path = getenv("FLIP_AUDIO_TEST_SILENCED");
#endif
    return access(path, F_OK) == 0;
}
/* The wired jack, as the stock framework sees it (docs/platform/headset.md):
 *   0  nothing, or line out (no port in the stock audio_policy_configuration.xml: no route changes)
 *   4  AUDIO_DEVICE_OUT_WIRED_HEADSET: a 4-pole headset; its microphone is AUDIO_DEVICE_IN_WIRED_HEADSET
 *   8  AUDIO_DEVICE_OUT_WIRED_HEADPHONE: 3-pole headphones, no microphone
 * Written by the main thread from the MT6357 ACCDET input switches; workers read it. route_serial counts its
 * changes: a playing worker re-opens its output on the new route, a recording its input. */
static int jack, jack_fd = -1;
static unsigned jack_switches, jack_pending, route_serial;   /* switch bits applied; as reported so far */
/* Stock Telecom CallAudioRouteStateMachine.mWasOnSpeaker: set when a call goes to the loudspeaker, cleared when
 * the user leaves it (and at the end of a call, which here every next call does with its first "call receiver").
 * A headset plugged in takes a call off the loudspeaker; unplugged, the call goes back to the loudspeaker if it
 * was there, else to the earpiece (HeadsetRoute DISCONNECT). */
static int call_was_speaker;
/* 0: speech is closed, the mode is normal and the call stream is gone. Otherwise nothing was released. */
static int call_leave(void)
{
    int result = set_mode(hardware, 0);
    if (!result && (call_is_open(manager) & 0xff)) result = -1;
    if (result) return result;
    if (call_stream) { output_close(hardware, call_stream); call_stream = NULL; }
    call_device = 0;
    return 0;
}
/* What a sound plays on: stock AudioPolicy (the AOSP R default engine, stock /system/lib/libaudiopolicyenginedefault.so,
 * Engine::getDevicesForStrategyInt). Media takes the wired device when there is one, else the chosen route (the
 * loudspeaker unless `route` said otherwise). Ring, alarm, emergency alert, notification and the ringtone preview
 * (STRATEGY_SONIFICATION) play on the loudspeaker AND the wired device. Quiet test mode never uses the loudspeaker. */
enum sound { SOUND_MEDIA, SOUND_PREVIEW, SOUND_ALERTING, SOUND_NOTIFICATION };
static int sound_device(enum sound sound)
{
    int wired = __atomic_load_n(&jack, __ATOMIC_ACQUIRE), route = __atomic_load_n(&output_device, __ATOMIC_RELAXED);
    int device = sound == SOUND_MEDIA ? (wired ? wired : route)
               : wired ? 2 | wired : sound == SOUND_PREVIEW && route == 8 ? 8 : 2;
    if ((device & 2) && quiet()) device = wired ? wired : 1;
    if (sound == SOUND_MEDIA && device == 2 && output_lost) device |= OUTPUT_BLUETOOTH;
    return device;
}
/* A recording uses the headset's microphone while a 4-pole headset is in (stock getDeviceForInputSource). */
static unsigned capture_device(void)
{
    return __atomic_load_n(&jack, __ATOMIC_ACQUIRE) == 4 ? 0x80000010u : 0x80000004u;
}
/* The modem side follows the level: given when it or its stream changes, also before speech opens so a call starts
 * on it. */
static int modem_level_apply(int device, int value, int saved)
{
    int level = call_level(device, value, saved), stream = call_stream_type(device);
    if (level == modem_level && stream == modem_stream) return 0;
    if (call_modem_level(manager, stream, device, level)) return -1;
    modem_level = level; modem_stream = stream;
    return 0;
}
/* The analog half of the call level on DEVICE's own table (AudioALSAStreamManager::setAnalogVolume). */
static int analog_level_apply(int device, int value, int saved)
{
    return call_analog_level(manager, call_stream_type(device), device, call_level(device, value, saved), 0);
}
/* One stock parameter string to the HAL; 0 when the HAL took every key in it. */
static int hal_parameters(const char *pairs)
{
    void *text = NULL;                        /* an android::String8 is one pointer */
    string8_new(&text, pairs);
    int result = set_parameters(hardware, &text);
    string8_delete(&text);
    return result;
}
/* Start a call on DEVICE (1 earpiece, 2 loudspeaker) or move a running call to it.
 * A new stream that cannot be opened changes nothing: a running call keeps its route. Any later failure ends
 * in the idle state (or, if even that fails, in the state call_leave left, which `idle` can retry). */
static int call_enter(int device)
{
    unsigned mask = 3, rate = 48000; int format = 1, status = -1;
    void *stream = output_open(hardware, (unsigned)device, &format, &mask, &rate, &status);
    if (!stream || status) { if (stream) output_close(hardware, stream); return -1; }
    if (call_stream) output_close(hardware, call_stream);   /* after the new one exists: there is always one */
    call_stream = stream;
    int result = set_mode(hardware, 2);
    if (!result) result = call_route(manager, (unsigned)device);
    if (!result && !(call_is_open(manager) & 0xff)) result = -1;
    if (result) { call_leave(); return result; }
    call_device = device;
    return 0;
}
static volatile sig_atomic_t stopping;
/* The pipe ends the wait for a request also when the signal comes just before it (then nothing else would). */
static int stop_pipe[2] = {-1, -1};
static void stop_signal(int number)
{
    int error = errno; ssize_t n = write(stop_pipe[1], "", 1);
    (void)number; (void)n; stopping = 1; errno = error;
}
static long long now_ms(void) {
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}
static void audio_awake(int active)
{
#if !defined(FLIP_AUDIO_HOST_TEST) && !defined(FLIP_AUDIO_ALSA)    /* Debian's kernel: no Android wake locks */
    int fd = open(active ? "/sys/power/wake_lock" : "/sys/power/wake_unlock", O_WRONLY | O_CLOEXEC);
    if (fd >= 0) { (void)write(fd, "flip-audio", 10); close(fd); }
#else
    (void)active;
#endif
}
static pthread_t player;
static int player_exists, cancelled;
/* Each admitted playback, stream, alert, ring or recording worker receives a monotonic generation (1..) and an
 * optional 32-hex client session token (`S:<token>`). Scoped controls (`S:<token> ...` or `G:<gen> ...`) act only
 * while that exact worker remains active, so late pause/resume/stop from an ended or replaced session never touch
 * a newer stream, alert, ring or recording. */
static enum playback_owner { PLAYBACK_MEDIA, PLAYBACK_RING, PLAYBACK_ALERT, PLAYBACK_STREAM, PLAYBACK_RECORD, PLAYBACK_ALARM, PLAYBACK_KEY } player_owner;
static unsigned long long next_generation, active_generation;
static char active_token[33];
static int recording;
static int worker_active;   /* a playback or recording worker has not finished (paused counts): `notify` waits for none */
/* Something is heard or recorded that a short sound must not interrupt; a dial pad tone is not. */
static int player_busy(void) { return __atomic_load_n(&worker_active, __ATOMIC_ACQUIRE) && player_owner != PLAYBACK_KEY; }
static pthread_mutex_t playback_mutex = PTHREAD_MUTEX_INITIALIZER;
static int paused;
static long long pause_deadline;
static int stream_socket = -1;
static int wake_pipe[2] = {-1, -1};
struct playback {
    FILE *file;
    int fd, tone, progress, destination;   /* destination: a recording's file, passed by the client */
    enum sound sound;
    unsigned offset_ms, channels, rate, remaining, stream_rate, stream_channels;
    unsigned long long generation;
    bool preview, ring, stream, scoped;
    long long limit_ms;                    /* a looping sound's bound; 0: a ring's */
};

/* The file a client passed with its request (SCM_RIGHTS), or -1: this daemon plays and records only files its
 * clients open for it (flip-audio-native), as stock's audioserver gets descriptors from apps, never a path, so it can
 * run as the audio HAL's user (docs/platform/privileges.md). A request that names a file and passes none gets what an
 * unreadable file gets. Set by the request loop, taken (set to -1) by the request that uses it, closed otherwise. */
static int passed_file = -1;
static int take_passed_file(void) { int fd = passed_file; passed_file = -1; return fd; }

static void wake_worker(void)
{
    char byte = 1;
    if (wake_pipe[1] >= 0) { ssize_t n = write(wake_pipe[1], &byte, 1); (void)n; }
}
static void drain_wake(void)
{
    char buf[32];
    if (wake_pipe[0] >= 0) while (read(wake_pipe[0], buf, sizeof buf) > 0) {}
}

static void reply(int fd, const char *text)
{
    size_t left = strlen(text);
    while (left) {
        ssize_t n = write(fd, text, left);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;
        text += n; left -= (size_t)n;
    }
}
static unsigned little16(const unsigned char *p) { return p[0] | p[1] << 8; }
static unsigned little32(const unsigned char *p) { return little16(p) | little16(p + 2) << 16; }

static int wav(FILE *file, unsigned *channels, unsigned *rate, unsigned *bytes)
{
    unsigned char header[16]; int format_found = 0;
    if (fread(header, 1, 12, file) != 12 || memcmp(header, "RIFF", 4) || memcmp(header + 8, "WAVE", 4)) return -1;
    for (int chunk = 0; chunk < 64; chunk++) {
        if (fread(header, 1, 8, file) != 8) return -1;
        unsigned size = little32(header + 4);
        if (size > 64 * 1024 * 1024) return -1;
        if (!memcmp(header, "fmt ", 4)) {
            if (size < 16 || fread(header, 1, 16, file) != 16) return -1;
            *channels = little16(header + 2); *rate = little32(header + 4);
            if (little16(header) != 1 || little16(header + 14) != 16 ||
                (*channels != 1 && *channels != 2) || *rate < 8000 || *rate > 48000 ||
                little16(header + 12) != *channels * 2 || little32(header + 8) != *rate * *channels * 2) return -1;
            format_found = 1;
            if (fseek(file, (long)(size - 16 + (size & 1)), SEEK_CUR)) return -1;
        } else if (!memcmp(header, "data", 4)) {
            if (!format_found || !size || size % (*channels * 2)) return -1;
            *bytes = size; return 0;
        } else if (fseek(file, (long)(size + (size & 1)), SEEK_CUR)) return -1;
    }
    return -1;
}

/* An output on DEVICE in exactly the format asked for, or NULL. */
static void *output_open_exact(int device, unsigned channels, unsigned rate)
{
    unsigned mask = channels == 1 ? 1 : 3, opened_rate = rate;
    int format = 1, status = -1;
    void *stream = output_open(hardware, (unsigned)device, &format, &mask, &opened_rate, &status);
    if (stream && (status || opened_rate != rate || format != 1 || mask != (channels == 1 ? 1u : 3u))) {
        output_close(hardware, stream);
        stream = NULL;
    }
    return stream;
}

static void *playback(void *argument)
{
    struct playback *p = argument;
    unsigned channels = p->channels, rate = p->rate, remaining = p->remaining;
    FILE *file = p->file;
    int awake = 0, in_standby = 0;
    bool stream_ended = false, write_failed = false, pause_timed_out = false, peer_gone = false;
    const char *result = "ERROR playback failed\n";
    if (p->stream) {
        channels = p->stream_channels; rate = p->stream_rate;
    } else if (!p->tone && file) {
        unsigned long long skip = (unsigned long long)rate * channels * 2 * p->offset_ms / 1000;
        skip -= skip % (channels * 2);
        if (skip >= remaining) {
            if (p->scoped && p->fd >= 0) {
                char hdr[48]; snprintf(hdr, sizeof hdr, "SESSION %llu\n", p->generation); reply(p->fd, hdr);
            }
            result = "OK\n"; goto done;
        }
        if (skip && fseek(file, (long)skip, SEEK_CUR)) goto done;
        remaining -= (unsigned)skip;
    } else if (p->tone && p->ring) {
        remaining *= 3; /* one second of fallback tone followed by two seconds of silence */
    }
    unsigned ring_bytes = remaining;
    long ring_offset = p->ring && file ? ftell(file) : 0;
    if (ring_offset < 0) goto done;
    unsigned serial = __atomic_load_n(&route_serial, __ATOMIC_ACQUIRE);
    int device = sound_device(p->sound);
    void *stream = output_open_exact(device, channels, rate);
    if (!stream) goto done;
    short samples[960];
    size_t got = 0;
    unsigned frame = 0;
    int reported = 0;
    long long ring_end = !p->ring ? 0 : p->limit_ms ? now_ms() + p->limit_ms : now_ms() + ring_limit_ms();
    audio_awake(1); awake = 1;
    if (p->stream) {
        if (p->scoped) {
            char ready[48]; snprintf(ready, sizeof ready, "READY %llu\n", p->generation); reply(p->fd, ready);
        } else {
            reply(p->fd, "READY\n");
        }
    } else if (p->scoped && p->fd >= 0) {
        char hdr[48]; snprintf(hdr, sizeof hdr, "SESSION %llu\n", p->generation); reply(p->fd, hdr);
    }
    while ((remaining || p->ring || p->stream) && !__atomic_load_n(&cancelled, __ATOMIC_RELAXED)) {
        if (p->ring && now_ms() >= ring_end) break;
        if (p->ring && !remaining) {
            if (file && fseek(file, ring_offset, SEEK_SET)) break;
            remaining = ring_bytes;
            frame = 0;
        }
        if (p->fd >= 0 && !p->ring) {
            struct pollfd client = {.fd = p->fd, .events = 0};
            if (poll(&client, 1, 0) > 0 && (client.revents & (POLLERR | POLLHUP))) { peer_gone = true; break; }
        }
        pthread_mutex_lock(&playback_mutex);
        while (paused && !__atomic_load_n(&cancelled, __ATOMIC_RELAXED)) {
            long long deadline = pause_deadline;
            pthread_mutex_unlock(&playback_mutex);
            if (!in_standby && !output_standby(stream, 0)) {
                in_standby = 1;
                if (awake) { audio_awake(0); awake = 0; }
            }
            long long wait_ms = deadline - now_ms();
            if (wait_ms <= 0) {
                pthread_mutex_lock(&playback_mutex);
                if (paused && !__atomic_load_n(&cancelled, __ATOMIC_RELAXED) && now_ms() >= pause_deadline) {
                    pause_timed_out = true;
                    break;
                }
                continue;
            }
            struct pollfd pfds[2] = {
                {.fd = wake_pipe[0], .events = POLLIN},
                {.fd = p->fd, .events = 0},
            };
            int nfds = (p->fd >= 0 && !p->ring) ? 2 : 1;
            int step = wait_ms > 3600000 ? 3600000 : (int)wait_ms;
            int pr = poll(pfds, (nfds_t)nfds, step);
            if (pr > 0 && (pfds[0].revents & POLLIN)) drain_wake();
            if (nfds == 2 && pr > 0 && (pfds[1].revents & (POLLERR | POLLHUP))) {
                pthread_mutex_lock(&playback_mutex);
                peer_gone = true;
                break;
            }
            pthread_mutex_lock(&playback_mutex);
        }
        pthread_mutex_unlock(&playback_mutex);
        if (pause_timed_out || peer_gone || __atomic_load_n(&cancelled, __ATOMIC_RELAXED)) break;
        if (__atomic_load_n(&route_serial, __ATOMIC_ACQUIRE) != serial) {
            /* The jack changed. An unplug paused media before it moved the route (jack_set), so a paused worker
             * moves only when it plays again: nothing meant for the headset reaches the loudspeaker. */
            pthread_mutex_lock(&playback_mutex);
            int hold = paused;
            pthread_mutex_unlock(&playback_mutex);
            if (hold) continue;
            serial = __atomic_load_n(&route_serial, __ATOMIC_ACQUIRE);
            int next = sound_device(p->sound);
            if (next != device || (next & OUTPUT_BLUETOOTH)) {
                output_close(hardware, stream);
                if (!(stream = output_open_exact(next, channels, rate))) { write_failed = true; break; }
                device = next;
                in_standby = 0;
            }
        }
        in_standby = 0;
        if (!awake) { audio_awake(1); awake = 1; }
        unsigned size = remaining < sizeof samples ? remaining : sizeof samples;
        if (p->stream) {
            bool pause_interrupt = false;
            while (got < sizeof samples && !__atomic_load_n(&cancelled, __ATOMIC_RELAXED)) {
                pthread_mutex_lock(&playback_mutex);
                int want_pause = paused;
                pthread_mutex_unlock(&playback_mutex);
                if (want_pause) { pause_interrupt = true; break; }
                struct pollfd sfds[2] = {
                    {.fd = p->fd, .events = POLLIN},
                    {.fd = wake_pipe[0], .events = POLLIN},
                };
                int sr = poll(sfds, 2, -1);
                if (sr < 0) {
                    if (errno == EINTR) continue;
                    write_failed = true; break;
                }
                if (sfds[1].revents & POLLIN) drain_wake();
                if (__atomic_load_n(&cancelled, __ATOMIC_RELAXED)) break;
                pthread_mutex_lock(&playback_mutex);
                want_pause = paused;
                pthread_mutex_unlock(&playback_mutex);
                if (want_pause) { pause_interrupt = true; break; }
                if (!(sfds[0].revents & (POLLIN | POLLHUP | POLLERR))) continue;
                ssize_t n = read(p->fd, (char *)samples + got, sizeof samples - got);
                if (n < 0 && errno == EINTR) continue;
                if (n < 0) { write_failed = true; break; }
                if (n == 0) {
                    struct pollfd check = {.fd = p->fd, .events = 0};
                    if (poll(&check, 1, 0) > 0 && (check.revents & (POLLERR | POLLHUP)) && !reported && !got) peer_gone = true;
                    else stream_ended = true;
                    break;
                }
                got += (size_t)n;
            }
            if (pause_interrupt) continue;
            if (write_failed || peer_gone || __atomic_load_n(&cancelled, __ATOMIC_RELAXED)) break;
            if (stream_ended && got % (channels * 2)) { write_failed = true; break; }
            size = (unsigned)got;
            if (!size) break;
        } else if (file) {
            if (fread(samples, 1, size, file) != size) { write_failed = true; break; }
        } else {
            for (unsigned i = 0; i < size / 2; i += channels, frame++)
                for (unsigned channel = 0; channel < channels; channel++)
                    samples[i + channel] = p->ring && frame >= rate ? 0 : frame % 48 < 24 ? 1500 : -1500;
        }
        /* Volume in 1/100000: the level (0..100) in per-mille steps. Stock AudioPolicyManager::computeVolume: a
         * notification on a route with a wired device is 6 dB down (SONIFICATION_HEADSET_VOLUME_FACTOR_DB, the -6.0
         * at 0x41038 of the stock libaudiopolicymanagerdefault.so: x 0.501); a ring or alarm that also has the
         * loudspeaker is not (its volume device is the loudspeaker). */
        int gain = __atomic_load_n(&volume, __ATOMIC_RELAXED) * (p->sound == SOUND_NOTIFICATION && (device & 12) ? 501 : 1000);
        for (unsigned i = 0; i < size / sizeof samples[0]; i++)
            samples[i] = (short)((long long)samples[i] * gain / 100000);
        if (output_write(stream, samples, size) != (int)size) {
            if (!output_lost || !output_lost(stream)) { write_failed = true; break; }
            /* The Bluetooth headset went: as for an unplugged one (jack_set), the media waits until it is played again. */
            pthread_mutex_lock(&playback_mutex);
            if (!paused) { paused = 1; pause_deadline = now_ms() + pause_limit_ms(); }
            pthread_mutex_unlock(&playback_mutex);
            serial = __atomic_load_n(&route_serial, __ATOMIC_ACQUIRE) - 1;
        }
        if (p->ring && p->fd >= 0) {
            reply(p->fd, "OK\n"); close(p->fd); p->fd = -1;
        }
        if (p->progress && !reported) {
            char started[64]; snprintf(started, sizeof started, "PLAYING %lld\n", now_ms()); reply(p->fd, started); reported = 1;
        }
        if (p->stream) { got = 0; if (stream_ended) break; }
        else remaining -= size;
    }
    if (stream) output_close(hardware, stream);
    if (__atomic_load_n(&cancelled, __ATOMIC_RELAXED) || peer_gone) result = "ERROR playback cancelled\n";
    else if (pause_timed_out) result = "ERROR pause timeout\n";
    else if (!write_failed && (p->stream ? stream_ended : !remaining)) result = "OK\n";
done:
    if (awake) audio_awake(0);
    if (file) fclose(file);
    pthread_mutex_lock(&playback_mutex);
    paused = 0; pause_deadline = 0;
    if (p->stream) stream_socket = -1;
    pthread_mutex_unlock(&playback_mutex);
    __atomic_store_n(&worker_active, 0, __ATOMIC_RELEASE);
    if (p->fd >= 0) {reply(p->fd, result); close(p->fd);}
    free(p);
    return NULL;
}

static void stop_playback(void)
{
    if (!player_exists) return;
    __atomic_store_n(&cancelled, 1, __ATOMIC_RELAXED);
    pthread_mutex_lock(&playback_mutex);
    paused = 0; pause_deadline = 0;
    if (stream_socket >= 0) shutdown(stream_socket, SHUT_RD);
    pthread_mutex_unlock(&playback_mutex);
    wake_worker();
    pthread_join(player, NULL);
    player_exists = 0;
    player_owner = PLAYBACK_MEDIA;
    active_generation = 0;
    active_token[0] = 0;
}

static void put16(unsigned char *p, unsigned n) { p[0] = n; p[1] = n >> 8; }
static void put32(unsigned char *p, unsigned n) { put16(p, n); put16(p + 2, n >> 16); }
static int wav_header(FILE *file, unsigned channels, unsigned rate, unsigned size)
{
    unsigned char h[44] = {0};
    memcpy(h, "RIFF", 4); put32(h + 4, size + 36); memcpy(h + 8, "WAVEfmt ", 8);
    put32(h + 16, 16); put16(h + 20, 1); put16(h + 22, channels);
    put32(h + 24, rate); put32(h + 28, rate * channels * 2);
    put16(h + 32, channels * 2); put16(h + 34, 16);
    memcpy(h + 36, "data", 4); put32(h + 40, size);
    return fseek(file, 0, SEEK_SET) || fwrite(h, 1, sizeof h, file) != sizeof h;
}

static void *capture(void *argument)
{
    struct playback *p = argument;
    const char *result = "ERROR recording failed\n";
    unsigned channels = 1, mask = 0x10, rate = 16000, size = 0;
    int format = 1, status = -1, awake = 0;
    void *stream = NULL;
    FILE *file = NULL;
    file = fdopen(p->destination, "wb");    /* the client made it and removes it when this says it failed */
    if (!file) { close(p->destination); goto done; }
    audio_awake(1); awake = 1;
    unsigned serial = __atomic_load_n(&route_serial, __ATOMIC_ACQUIRE), input = capture_device();
    stream = input_open(hardware, input, &format, &mask, &rate, &status, 0);
    if (!stream || status || format != 1 || (mask != 0x10 && mask != 0x0c) || rate < 8000 || rate > 48000) goto done;
    channels = mask == 0x10 ? 1 : 2;
    if (wav_header(file, channels, rate, 0)) goto done;
    if (p->scoped) {
        char hdr[48]; snprintf(hdr, sizeof hdr, "SESSION %llu\n", p->generation); reply(p->fd, hdr);
    }
    long long deadline = now_ms() + 120000;
    while (!__atomic_load_n(&cancelled, __ATOMIC_RELAXED) && now_ms() < deadline) {
        struct pollfd peer = {.fd = p->fd, .events = POLLIN};
        if (poll(&peer, 1, 0) > 0 && (peer.revents & POLLHUP)) break;
        if (__atomic_load_n(&route_serial, __ATOMIC_ACQUIRE) != serial) {
            /* A headset microphone came or went (stock: the policy re-routes an active input). The recording goes
             * on from the other microphone; one that would change the file's format ends here, kept. */
            serial = __atomic_load_n(&route_serial, __ATOMIC_ACQUIRE);
            if (capture_device() != input) {
                input = capture_device();
                input_close(hardware, stream);
                unsigned next_mask = mask, next_rate = rate; int next_format = 1;
                stream = input_open(hardware, input, &next_format, &next_mask, &next_rate, &status, 0);
                if (!stream || status || next_format != 1 || next_mask != mask || next_rate != rate) break;
            }
        }
        short samples[1920];
        unsigned bytes = rate * channels * 2 / 50; /* 20ms, bounded at48kHz stereo */
        int n = input_read(stream, samples, (int)bytes);
        if (n <= 0 || n > (int)bytes || n % (channels * 2)) break;
        if (fwrite(samples, 1, (size_t)n, file) != (size_t)n) break;
        if (!size) {
            char started[64];
            snprintf(started, sizeof started, "RECORDING %lld\n", now_ms() - (long long)n * 1000 / (rate * channels * 2));
            reply(p->fd, started);
        }
        size += (unsigned)n;
    }
    if (size && !wav_header(file, channels, rate, size) && !fflush(file) && !fsync(fileno(file))) {
        result = "OK\n";
    }
done:
    if (stream) input_close(hardware, stream);
    if (awake) audio_awake(0);
    if (file) fclose(file);
    __atomic_store_n(&recording, 0, __ATOMIC_RELAXED);
    __atomic_store_n(&worker_active, 0, __ATOMIC_RELEASE);
    reply(p->fd, result); close(p->fd); free(p);
    return NULL;
}

#include "flip-audiod-ringback.h"
#include "flip-audiod-keytone.h"
/* Route a call to DEVICE (1 earpiece, 2 loudspeaker, 4 headset, 8 headphones, 0x10/0x20/0x40 Bluetooth SCO) the
 * stock way, or move it there: the modem level before speech, the route, then the float, this device's level and
 * the microphone state. The stock HAL takes the call's microphone from the output (getInputDeviceForPhoneCall in
 * audio.primary.mt6739.so: 4 -> AUDIO_DEVICE_IN_WIRED_HEADSET, SCO -> AUDIO_DEVICE_IN_BLUETOOTH_SCO_HEADSET, 1 and
 * 8 -> the phone's microphone). 0 or -1; the route actually in use is published either way. */
static int call_route_to(int device)
{
    stop_playback();
    /* A route change moves the ringback with the call (stock: the in-call stream follows the route), whoever moves
     * it (the user's Speaker, or the jack): the worker leaves the old stream before it closes and resumes at the
     * same cadence position on the call's route afterwards, whichever route stands. */
    int ringback_moves = call_device != device && ringback_playing();
    if (call_device != device) ringback_join();
    int level_failed = modem_level_apply(device, volume, volume_saved);
    int result = call_device != device ? call_enter(device) : 0;
    if (ringback_moves && call_device && !(call_device == 2 && quiet()) && ringback_spawn(-1))
        fprintf(stderr, "ringback did not resume after the route change\n");
    flip_device_publish("earpiece", call_device == 1);       /* the SAR head profile: earpiece only */
    if (!result) {              /* both hints are given; the microphone state never depends on the volume one */
        /* Route entry, in this order: the float (the library re-applied its remembered one while routing),
         * the level on this device's table, then the microphone. A failed half is reported; the route stands. */
        result = voice_volume(hardware, volume / 100.0f);
        if (!result && analog_level_apply(call_device, volume, volume_saved)) result = -1;
        if (level_failed) result = -1;
        if (mic_mute(hardware, muted)) result = -1;
    }
    return result;
}

/* The call's own route without a user choice (stock CallAudioRouteStateMachine.calculateBaselineRouteMessage): a
 * Bluetooth headset whose link carries audio when BLUETOOTH counts, else the wired headset, else the earpiece. */
static int call_baseline(bool bluetooth)
{
    return bluetooth && sco ? sco : jack ? jack : 1;
}
/* The Bluetooth headset's audio link, as announced by the audio gateway that owns it:
 *   sco KIND BAND NREC [NAME]   the link carries audio. KIND sco|headset|carkit: the device stock BtHelper picks
 *                               from the headset's class (AUDIO_DEVICE_OUT_BLUETOOTH_SCO, _HEADSET, _CARKIT); BAND
 *                               nb|wb: CVSD or mSBC; NREC nrec|no-nrec: the headset's AT+NREC; NAME: its name
 *   sco off                     the link is gone
 * The HAL gets the stock parameters in the stock order; a call follows at once, onto the headset when the link
 * comes (stock BT_AUDIO_CONNECTED, from any route) and to the baseline without Bluetooth when it goes. A refused
 * parameter, or a call that does not follow, leaves the link unused: BT_SCO=off and the call back on the phone. */
static void sco_command(const char *arguments, int fd)
{
    static const int devices[] = {0x10, 0x20, 0x40};
    static const char *const kinds[] = {"sco", "headset", "carkit"};
    char kind[8] = "", band[3] = "", nrec[8] = "", pairs[128], canonical[32];
    int used = -1, device = 0, result = 0;
    if (strcmp(arguments, "off")) {
        if (sscanf(arguments, "%7s %2s %7s%n", kind, band, nrec, &used) == 3)
            for (int i = 0; i < 3; i++) if (!strcmp(kind, kinds[i])) device = devices[i];
        snprintf(canonical, sizeof canonical, "%s %s %s", kind, band, nrec);
        const char *name = used >= 0 ? arguments + used : "";
        if (*name == ' ') name++;
        bool valid = device && (!strcmp(band, "nb") || !strcmp(band, "wb")) &&
                     (!strcmp(nrec, "nrec") || !strcmp(nrec, "no-nrec")) &&
                     !strncmp(arguments, canonical, (size_t)used) && (arguments[used] == 0 || *name) &&
                     strlen(name) <= 64 && !strpbrk(name, ";=");
        for (const char *c = name; valid && *c; c++) if ((unsigned char)*c < 0x20 || *c == 0x7f) valid = false;
        if (!valid) { reply(fd, "ERROR invalid audio command\n"); return; }
        snprintf(pairs, sizeof pairs, "bt_wbs=%s", band[0] == 'w' ? "on" : "off");
        result = hal_parameters(pairs);
        snprintf(pairs, sizeof pairs, "%s%s%sbt_headset_nrec=%s", *name ? "bt_headset_name=" : "", name,
                 *name ? ";" : "", strcmp(nrec, "nrec") ? "off" : "on");
        if (!result) result = hal_parameters(pairs);
        if (!result) result = hal_parameters("BT_SCO=on");
    }
    bool in_call = call_device;
    if (device && !result) {
        sco = device;
        if (call_device && call_route_to(sco)) result = -1;
    }
    if (!device || result) {
        int closed = hal_parameters("BT_SCO=off");
        result = result || closed;
        sco = 0;
        if (in_call && (!call_device || sco_device(call_device)) && call_route_to(call_baseline(false))) result = -1;
    }
    reply(fd, result ? "ERROR bluetooth audio failed\n" : "OK\n");
}
/* A Bluetooth headset for media came: what plays goes on there. (One that went ends its stream itself, output_lost.) */
static void media_moves(void)
{
    __atomic_add_fetch(&route_serial, 1, __ATOMIC_ACQ_REL);
    wake_worker();
}
static void jack_set(int next)
{
    if (next == jack) return;
    if (!next) {
        /* Stock AudioDeviceInventory.checkSendBecomingNoisyIntent: media playing on the wired device is told to
         * pause (AUDIO_BECOMING_NOISY) and the route only moves 1 s later, so it never sounds on the loudspeaker.
         * Here the pause comes first, at once; the client (Music, the media viewer) shows it from the same switch
         * event and resumes it, on the loudspeaker, only when the user plays it again. */
        pthread_mutex_lock(&playback_mutex);
        bool media = player_exists && __atomic_load_n(&worker_active, __ATOMIC_ACQUIRE) &&
                     (player_owner == PLAYBACK_MEDIA || player_owner == PLAYBACK_STREAM);
        if (media && !paused) { paused = 1; pause_deadline = now_ms() + pause_limit_ms(); }
        pthread_mutex_unlock(&playback_mutex);
    }
    __atomic_store_n(&jack, next, __ATOMIC_RELEASE);
    media_moves();
    /* A call follows (CallAudioRouteStateMachine): plugged in, to the headset even from the loudspeaker or a
     * Bluetooth headset; unplugged, back to the loudspeaker if it was there, else to a Bluetooth headset whose link
     * carries audio (the baseline includes Bluetooth), else to the earpiece, never to a loudspeaker quiet mode
     * forbids. A call on the Bluetooth headset stays there when the wired one is unplugged. */
    if (call_device && (next || !sco_device(call_device)))
        (void)call_route_to(next ? next : call_was_speaker && !quiet() ? 2 : call_baseline(true));
}
#ifdef FLIP_AUDIO_HOST_TEST
/* Host tests: FLIP_AUDIO_TEST_JACK names a FIFO of struct input_event records, FLIP_AUDIO_TEST_SWITCHES the
 * switch bits at start (the EVIOCGSW of the real device). */
static void jack_open(void)
{
    const char *path = getenv("FLIP_AUDIO_TEST_JACK"), *initial = getenv("FLIP_AUDIO_TEST_SWITCHES");
    if (path) jack_fd = open(path, O_RDWR | O_NONBLOCK | O_CLOEXEC);
    jack_pending = jack_switches = initial ? (unsigned)strtoul(initial, NULL, 0) : 0;
    jack = flip_jack_device(jack_switches);
}
static void jack_resync(void) {}
#else
/* The ACCDET input device: the one event device that reports SW_HEADPHONE_INSERT or SW_MICROPHONE_INSERT. This
 * daemon runs as the audio HAL's user, which may not read input devices (the keypad among them): its launcher
 * (flip-audio-native) finds the switch device, opens it and passes it as FLIP_AUDIO_JACK_FD; one that does not
 * report the switches is not used. No device: no headset detection, said in the log. */
static void jack_resync(void)
{
    unsigned long bits[(SW_MAX + 8 * sizeof(unsigned long)) / (8 * sizeof(unsigned long))] = {0};
    if (jack_fd < 0 || ioctl(jack_fd, EVIOCGSW(sizeof bits), bits) < 0) return;
    jack_switches = 0;
    for (unsigned code = 0; code <= SW_LINEOUT_INSERT; code++)
        if (bits[code / (8 * sizeof(unsigned long))] & (1ul << (code % (8 * sizeof(unsigned long))))) jack_switches |= 1u << code;
}
static void jack_open(void)
{
    const char *passed = getenv("FLIP_AUDIO_JACK_FD");
    char *end = NULL;
    long fd = passed ? strtol(passed, &end, 10) : -1;
    unsigned long switches[(SW_MAX + 8 * sizeof(unsigned long)) / (8 * sizeof(unsigned long))] = {0};
    if (passed && *end == 0 && fd >= 3 && fd < 1024 && fcntl((int)fd, F_SETFD, FD_CLOEXEC) == 0 &&
        ioctl((int)fd, EVIOCGBIT(EV_SW, sizeof switches), switches) >= 0 &&
        (switches[0] & ((1ul << SW_HEADPHONE_INSERT) | (1ul << SW_MICROPHONE_INSERT)))) jack_fd = (int)fd;
    else {
        if (passed && *end == 0 && fd >= 3 && fd < 1024) close((int)fd);
        fprintf(stderr, "flip-audiod: no headset switch device passed: headset detection off\n");
    }
    unsetenv("FLIP_AUDIO_JACK_FD");
    jack_resync();
    jack_pending = jack_switches;
    jack = flip_jack_device(jack_switches);
}
#endif
/* Everything the jack has reported so far, applied once per report (SYN_REPORT): a 4-pole unplug clears both
 * switches in one report and is one change. After SYN_DROPPED the events up to the next SYN_REPORT are not
 * trusted and the switches are read from the device instead (evdev's documented recovery). */
static bool jack_dropped;
static void jack_read(void)
{
    struct input_event events[16];
    unsigned switches = jack_pending;
    ssize_t n = -1;
    while (jack_fd >= 0 && (n = read(jack_fd, events, sizeof events)) > 0) {
        for (size_t i = 0; i < (size_t)n / sizeof *events; i++) {
            const struct input_event *e = &events[i];
            if (e->type == EV_SYN && e->code == SYN_DROPPED) jack_dropped = true;
            else if (e->type == EV_SYN && e->code == SYN_REPORT) {
                if (jack_dropped) { jack_dropped = false; jack_resync(); switches = jack_switches; }
                jack_switches = switches;
                jack_set(flip_jack_device(switches));
            } else if (e->type == EV_SW && e->code <= SW_LINEOUT_INSERT && !jack_dropped)
                switches = e->value ? switches | 1u << e->code : switches & ~(1u << e->code);
        }
    }
    jack_pending = switches;
    if (jack_fd >= 0 && (n == 0 || (n < 0 && errno != EAGAIN && errno != EINTR))) { close(jack_fd); jack_fd = -1; }
}

static int execute(const char *raw_command, int fd)
{
    const char *command = raw_command;
    char req_token[33] = {0};
    unsigned long long req_gen = 0;
    bool scoped = false, has_token = false, has_gen = false;
    if (raw_command[0] == 'S' && raw_command[1] == ':') {
        if (strlen(raw_command) <= 35 || raw_command[34] != ' ') {
            reply(fd, "ERROR invalid audio command\n"); return -1;
        }
        for (int i = 0; i < 32; i++) {
            char c = raw_command[2 + i];
            if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) {
                reply(fd, "ERROR invalid audio command\n"); return -1;
            }
        }
        memcpy(req_token, raw_command + 2, 32);
        req_token[32] = 0;
        scoped = has_token = true;
        command = raw_command + 35;
    } else if (raw_command[0] == 'G' && raw_command[1] == ':') {
        if (raw_command[2] < '0' || raw_command[2] > '9') {
            reply(fd, "ERROR invalid audio command\n"); return -1;
        }
        char *end = NULL;
        errno = 0;
        req_gen = strtoull(raw_command + 2, &end, 10);
        if (errno || !end || *end != ' ' || !end[1]) {
            reply(fd, "ERROR invalid audio command\n"); return -1;
        }
        scoped = true;
        has_gen = req_gen > 0;
        command = end + 1;
    }
    bool stream_control = !strcmp(command, "stream-pause") || !strcmp(command, "stream-resume");
    if (!strcmp(command, "pause") || !strcmp(command, "resume") || stream_control) {
        bool live = player_exists && __atomic_load_n(&worker_active, __ATOMIC_ACQUIRE);
        if (scoped) {
            bool match = live && (has_token ? (active_token[0] && !strcmp(req_token, active_token))
                                            : (has_gen && req_gen == active_generation));
            if (!match) {
                if (player_exists && !live) stop_playback();
                reply(fd, "SKIPPED stale\n"); return 0;
            }
        }
        if (!live || player_owner != (stream_control ? PLAYBACK_STREAM : PLAYBACK_MEDIA) ||
            __atomic_load_n(&recording, __ATOMIC_RELAXED)) {
            reply(fd, "ERROR no playback\n"); return 0;
        }
        pthread_mutex_lock(&playback_mutex);
        if (!strcmp(command + (stream_control ? 7 : 0), "pause")) {
            if (!paused) { paused = 1; pause_deadline = now_ms() + pause_limit_ms(); }
        } else {
            paused = 0; pause_deadline = 0;
        }
        pthread_mutex_unlock(&playback_mutex);
        wake_worker();
        reply(fd, "OK\n"); return 0;
    }
    bool stop_all = !strcmp(command, "stop");
    bool stop_ring = !strcmp(command, "ring-stop");
    /* Silence also ends the call-waiting tone (Telecom CallAudioManager.silenceRingers -> stopCallWaiting). */
    if (stop_ring && !scoped && ringback_plays(TONES(waiting_tones))) ringback_stop();
    bool stop_alert = !strcmp(command, "alert-stop"), stop_alarm = !strcmp(command, "alarm-stop");
    bool stop_stream = !strcmp(command, "stream-stop");
    bool stop_record = !strcmp(command, "record-stop");
    bool stop_media = !strcmp(command, "media-stop");
    if (stop_all || stop_ring || stop_alert || stop_alarm || stop_stream || stop_record || stop_media) {
        enum playback_owner wanted = stop_ring ? PLAYBACK_RING : stop_alert ? PLAYBACK_ALERT : stop_alarm ? PLAYBACK_ALARM
            : stop_stream ? PLAYBACK_STREAM : stop_record ? PLAYBACK_RECORD : PLAYBACK_MEDIA;
        if (scoped) {
            bool live = player_exists && __atomic_load_n(&worker_active, __ATOMIC_ACQUIRE);
            bool match = live && (has_token ? (active_token[0] && !strcmp(req_token, active_token))
                                            : (has_gen && req_gen == active_generation));
            if (!match || (!stop_all && player_owner != wanted)) {
                if (player_exists && !live) stop_playback();
                reply(fd, "SKIPPED stale\n"); return 0;
            }
            stop_playback();
            reply(fd, "OK\n"); return 0;
        }
        if (stop_all || player_owner == wanted) stop_playback();
        reply(fd, "OK\n"); return 0;
    }
    if (has_gen) { reply(fd, "ERROR invalid audio command\n"); return -1; }
    /* A ring holds the loudspeaker like stock Telecom's locked call focus: until the ring ends, other sounds and
     * the recorder are refused rather than cutting it (preview and notify skip as busy). Only the call commands,
     * stop, ring-stop, idle and call-idle end it. An active emergency alert WAV likewise retains the loudspeaker
     * against media, Music streams and the recorder until dismissed, ended, or preempted by a ring or call. */
    bool ringing = player_owner == PLAYBACK_RING && __atomic_load_n(&worker_active, __ATOMIC_ACQUIRE);
    bool alerting = player_owner == PLAYBACK_ALERT && __atomic_load_n(&worker_active, __ATOMIC_ACQUIRE);
    /* An alarm (stock: AudioAttributes USAGE_ALARM, its own focus) holds the loudspeaker the same way, except that a
     * ring ends it: a call is never missed, and the interface snoozes the alarm when a call comes (stock
     * AlarmService). It ignores the call-silenced marker; the ringer mode is never read here (alarms sound in
     * Silent and Vibrate). An emergency alert that is sounding refuses it, as it refuses media. */
    bool alarming = player_owner == PLAYBACK_ALARM && __atomic_load_n(&worker_active, __ATOMIC_ACQUIRE);
    if (!strncmp(command, "record /", 8)) {
        if (call_device) { reply(fd, "ERROR call in progress\n"); return 0; }
        if (ringing) { reply(fd, "ERROR ringing\n"); return 0; }
        if (alerting) { reply(fd, "ERROR alert in progress\n"); return 0; }
        if (alarming) { reply(fd, "ERROR alarm\n"); return 0; }
        if (passed_file < 0) { reply(fd, "ERROR recording failed\n"); return 0; }
        stop_playback();
        drain_wake();
        struct playback *p = calloc(1, sizeof *p);
        if (!p) { reply(fd, "ERROR out of memory\n"); return 0; }
        p->fd = fcntl(fd, F_DUPFD_CLOEXEC, 3);
        p->destination = take_passed_file();
        unsigned long long generation = p->generation = ++next_generation;   /* p is the worker's once it starts */
        p->scoped = scoped;
        __atomic_store_n(&cancelled, 0, __ATOMIC_RELAXED);
        __atomic_store_n(&recording, 1, __ATOMIC_RELAXED);
        __atomic_store_n(&worker_active, 1, __ATOMIC_RELEASE);
        if (p->fd < 0 || pthread_create(&player, NULL, capture, p)) {
            if (p->fd >= 0) close(p->fd);
            close(p->destination);
            free(p); __atomic_store_n(&recording, 0, __ATOMIC_RELAXED); __atomic_store_n(&worker_active, 0, __ATOMIC_RELEASE);
            reply(fd, "ERROR recorder unavailable\n"); return 0;
        }
        player_exists = 1;
        player_owner = PLAYBACK_RECORD;
        active_generation = generation;
        if (has_token) memcpy(active_token, req_token, 33); else active_token[0] = 0;
        return 0;
    }
    unsigned offset = 0; int prefix = 0;
    bool seek = sscanf(command, "playat %u %n", &offset, &prefix) == 1 && prefix > 0 && command[prefix] == '/' && offset <= 3600000;
    bool alert = !strncmp(command,"alert /",7);
    /* notify: a short sound (message tone, low battery) that never interrupts anything. It is skipped, not
     * queued, while speech is open, in quiet mode, at volume 0, or while any playback or recording has not
     * finished; and anything that starts later interrupts it, as it does every playback. */
    bool notify = !strncmp(command, "notify /", 8);
    bool preview_file = !strncmp(command, "preview /", 9);
    bool ring_file = !strncmp(command, "ring /", 6);
    bool preview = preview_file || !strcmp(command, "preview");
    bool ring = ring_file || !strcmp(command, "ring");
    bool alarm = !strncmp(command, "alarm /", 7);
    bool tone = !strcmp(command, "preview") || !strcmp(command, "ring") || !strcmp(command, "tone");
    unsigned stream_rate = 0, stream_channels = 0; int stream_end = 0;
    bool stream = !strncmp(command, "stream ", 7);
    if (stream && (sscanf(command, "stream %u %u%n", &stream_rate, &stream_channels, &stream_end) != 2 || command[stream_end] ||
                   stream_rate < 8000 || stream_rate > 48000 || (stream_channels != 1 && stream_channels != 2))) {
        reply(fd, "ERROR invalid stream format\n"); return 0;
    }
    if (tone || ring_file || alarm || preview_file || !strncmp(command, "play /", 6) || seek || alert || notify || stream) {
        if (strlen(command) >= 517) { reply(fd, "ERROR audio path too long\n"); return 0; }
        bool quiet_mode = quiet();
        if (preview || notify) {
            const char *skip = call_device ? "SKIPPED call in progress\n"
                : notify && quiet_mode ? "SKIPPED quiet\n"
                : !__atomic_load_n(&volume, __ATOMIC_RELAXED) ? (preview ? "SKIPPED volume muted\n" : "SKIPPED quiet\n")
                : player_busy() ? "SKIPPED audio busy\n" : NULL;
            if (skip) { reply(fd, skip); return 0; }
        }
        if ((ring || alarm) && quiet_mode) {reply(fd,"SKIPPED quiet\n");return 0;}
        if (ring && ring_silenced()) {reply(fd,"SKIPPED silenced\n");return 0;}
        if (call_device) { reply(fd, "ERROR call in progress\n"); return 0; }
        /* Stock Ringer rings only when the ring volume is above zero; nothing is opened for an inaudible ring. */
        if ((ring || alarm) && !__atomic_load_n(&volume, __ATOMIC_RELAXED)) { reply(fd, "SKIPPED volume muted\n"); return 0; }
        if (alert && quiet_mode) {reply(fd,"ERROR quiet mode\n");return 0;}
        if (ring && ringing) {
            if (scoped) {
                char hdr[48]; snprintf(hdr, sizeof hdr, "SESSION %llu\n", active_generation); reply(fd, hdr);
                if (has_token) memcpy(active_token, req_token, 33);
            }
            reply(fd, "OK\n"); return 0;   /* stock keeps the ring that is already playing */
        }
        if (ringing) { reply(fd, "ERROR ringing\n"); return 0; }
        if (alerting && !ring && !alert) { reply(fd, "ERROR alert in progress\n"); return 0; }
        if (alarm && alarming) { reply(fd, "OK\n"); return 0; }      /* the alarm that is ringing goes on */
        if (alarming && !ring) { reply(fd, "ERROR alarm\n"); return 0; }
        FILE *pre_file = NULL;
        unsigned pre_channels = 2, pre_rate = 48000, pre_remaining = 48000 * 4;
        if (!tone && !stream) {
            int passed = take_passed_file();
            pre_file = passed >= 0 ? fdopen(passed, "rb") : NULL;
            if (!pre_file && passed >= 0) close(passed);
            if (!pre_file || wav(pre_file, &pre_channels, &pre_rate, &pre_remaining)) {
                if (!ring && !alarm) {
                    if (pre_file) fclose(pre_file);
                    reply(fd, "ERROR playback failed\n"); return 0;
                }
                if (pre_file) { fclose(pre_file); pre_file = NULL; }
                pre_channels = 2; pre_rate = 48000; pre_remaining = 48000 * 4 * 3;
            }
        }
        stop_playback();                    /* for notify: only joins a worker that has already finished */
        drain_wake();
        struct playback *p = calloc(1, sizeof *p);
        if (!p) { if (pre_file) fclose(pre_file); reply(fd, "ERROR out of memory\n"); return 0; }
        p->fd = fcntl(fd, F_DUPFD_CLOEXEC, 3);
        p->file = pre_file;
        p->channels = pre_channels;
        p->rate = pre_rate;
        p->remaining = pre_remaining;
        p->tone = tone;
        p->preview = preview;
        p->ring = ring || alarm;
        p->limit_ms = alarm ? alarm_limit_ms() : 0;       /* 0: a ring's bound */
        p->stream = stream;
        p->stream_rate = stream_rate;
        p->stream_channels = stream_channels;
        p->scoped = scoped;
        unsigned long long generation = p->generation = ++next_generation;   /* p is the worker's once it starts */
        p->sound = preview ? SOUND_PREVIEW : notify ? SOUND_NOTIFICATION : ring || alarm || alert ? SOUND_ALERTING : SOUND_MEDIA;
        if (stream) p->progress = 1;
        else if (!tone) {
            p->offset_ms = offset;
            p->progress = seek;
        }
        __atomic_store_n(&cancelled, 0, __ATOMIC_RELAXED);
        __atomic_store_n(&worker_active, 1, __ATOMIC_RELEASE);
        if (stream) { pthread_mutex_lock(&playback_mutex); stream_socket = p->fd; pthread_mutex_unlock(&playback_mutex); }
        if (p->fd < 0 || pthread_create(&player, NULL, playback, p)) {
            if (stream) { pthread_mutex_lock(&playback_mutex); stream_socket = -1; pthread_mutex_unlock(&playback_mutex); }
            if (pre_file) fclose(pre_file);
            if (p->fd >= 0) close(p->fd);
            __atomic_store_n(&worker_active, 0, __ATOMIC_RELEASE);
            free(p); reply(fd, "ERROR player unavailable\n"); return 0;
        }
        player_exists = 1;
        player_owner = ring ? PLAYBACK_RING : alarm ? PLAYBACK_ALARM : alert ? PLAYBACK_ALERT : stream ? PLAYBACK_STREAM : PLAYBACK_MEDIA;
        active_generation = generation;
        if (has_token) memcpy(active_token, req_token, 33); else active_token[0] = 0;
        return 0; /* worker owns a duplicate FD and reports the actual result */
    }
    if (scoped) { reply(fd, "ERROR invalid audio command\n"); return -1; }
    if (!strcmp(command, "status")) {
        pthread_mutex_lock(&playback_mutex); int on_pause = paused; pthread_mutex_unlock(&playback_mutex);
        unsigned long long gen = player_exists && __atomic_load_n(&worker_active, __ATOMIC_ACQUIRE) ? active_generation : 0;
        char status[208];
        snprintf(status, sizeof status, "call=%d output=%d volume=%d muted=%d recording=%d paused=%d generation=%llu ringback=%d sco=%d jack=%d\nOK\n",
                 call_device, output_device, volume, muted, __atomic_load_n(&recording, __ATOMIC_RELAXED), on_pause, gen, ringback_playing(), sco, jack);
        reply(fd, status); return 0;
    }
    /* Call audio of the call owner (flip-call-event); unscoped only, no other stop, route or owner touches it. */
    if (!strncmp(command, "ringback ", 9)) { ringback_command(TONES(ringback_tones), command + 9, fd); return 0; }
    if (!strncmp(command, "waiting ", 8)) { ringback_command(TONES(waiting_tones), command + 8, fd); return 0; }
    if (!strncmp(command, "key ", 4)) { key_command(command + 4, fd); return 0; }
    if (!strcmp(command, "ringback-stop")) { ringback_stop(); reply(fd, "OK\n"); return 0; }
    if (!strcmp(command, "media-headset")) { media_moves(); reply(fd, "OK\n"); return 0; }
    if (!strncmp(command, "sco ", 4)) { sco_command(command + 4, fd); return 0; }   /* the Bluetooth audio gateway's */
    if (!strcmp(command, "route speaker") || !strcmp(command, "route receiver") || !strcmp(command, "route headphone")) {
        int device = !strcmp(command, "route speaker") ? 2 : !strcmp(command, "route receiver") ? 1 : 8;
        if (device == 2 && quiet()) { reply(fd, "ERROR quiet mode\n"); return 0; }
        if (!ringing && !alerting && !alarming) stop_playback(); /* ring, alert and alarm stay on the loudspeaker: a media route never ends them */
        output_device = device;
        reply(fd, "OK\n"); return 0;
    }
    bool dropped = !strcmp(command, "call-idle dropped");
    if (dropped || !strcmp(command, "call-idle ended")) { call_end_tone(dropped ? &dropped_tone : &ended_tone); command = "call-idle"; }
    if (!strcmp(command, "idle") || !strcmp(command, "call-idle")) {
        if (player_owner == PLAYBACK_RING || !strcmp(command, "idle")) stop_playback();
        ringback_join();                    /* before the call stream it writes into is closed */
        int result = call_device || call_stream ? call_leave() : 0;
        if (!result) { muted = 0; flip_device_publish("earpiece",0); }
        reply(fd, result ? "ERROR speech close failed\n" : "OK\n"); return result;
    }
    if (!strcmp(command, "call receiver") || !strcmp(command, "call speaker")) {
        /* "receiver": the call's own route, the stock baseline (a Bluetooth headset whose link carries audio, else
         * the wired headset, else the earpiece); "speaker": the loudspeaker, even with a headset (the user's choice,
         * remembered for an unplug). */
        bool speaker = !strcmp(command, "call speaker");
        if (speaker && quiet()) { reply(fd, "ERROR quiet mode\n"); return 0; }
        int result = call_route_to(speaker ? 2 : call_baseline(true));
        if (!result || !speaker) call_was_speaker = speaker;    /* the loudspeaker counts only once it is in use */
        reply(fd, result ? "ERROR speech routing failed\n" : "OK\n"); return result;
    }
    int value; char extra;
    if (sscanf(command, "volume %d%c", &value, &extra) == 1 && value >= 0 && value <= 100) {
        /* float, then (in a call) modem level, then analog level. All of it or none: a later failure puts the
         * earlier steps back to the value in force, in reverse order. */
        int result = voice_volume(hardware, value / 100.0f);
        if (!result && call_device) {
            if ((result = modem_level_apply(call_device, value, 1))) voice_volume(hardware, volume / 100.0f);
            else if ((result = analog_level_apply(call_device, value, 1))) {
                modem_level_apply(call_device, volume, volume_saved);
                voice_volume(hardware, volume / 100.0f);
                analog_level_apply(call_device, volume, volume_saved);
            }
        }
        if (!result) { __atomic_store_n(&volume, value, __ATOMIC_RELAXED); volume_saved = 1; }
        reply(fd, result ? "ERROR volume failed\n" : "OK\n"); return result;
    }
    if (!strcmp(command, "mute 0") || !strcmp(command, "mute 1")) {
        value = command[5] == '1'; int result = mic_mute(hardware, value);
        if (!result) muted = value;
        reply(fd, result ? "ERROR microphone mute failed\n" : "OK\n"); return result;
    }
    reply(fd, "ERROR invalid audio command\n"); return -1;
}

#ifdef FLIP_AUDIO_HOST_TEST
/* Stand-in for the stock library that follows its rules as traced from the firmware, so that a wrong order in
 * the code above fails the tests: the route call does nothing unless the mode policy says "in call" and still
 * returns 0; the voice gain goes to the device of the first open output stream, to the loudspeaker (2) when
 * there is none; leaving call mode closes speech. Every call is logged; FLIP_AUDIO_TEST_FAIL names a file whose
 * words switch faults on while the service runs. */
static int fake_mode, fake_policy, fake_speech, fake_objects[8], *fake_streams[8];   /* objects; the vector of open ones */
static void fake_log(const char *format, ...)
{
    const char *path = getenv("FLIP_AUDIO_TEST_HAL"); if (!path) return;
    FILE *file = fopen(path, "a"); if (!file) return;
    va_list arguments; va_start(arguments, format); vfprintf(file, format, arguments); va_end(arguments);
    fputc('\n', file); fclose(file);
}
static int fake_fault(const char *name)
{
    const char *path = getenv("FLIP_AUDIO_TEST_FAIL"); char words[256] = " ";
    FILE *file = path ? fopen(path, "r") : NULL; if (!file) return 0;
    size_t size = fread(words + 1, 1, sizeof words - 3, file); fclose(file);
    for (size_t i = 1; i <= size; i++) if (words[i] == '\n' || words[i] == ',') words[i] = ' ';
    words[size + 1] = ' '; words[size + 2] = 0;
    char wanted[64]; snprintf(wanted, sizeof wanted, " %s ", name);
    return strstr(words, wanted) != NULL;
}
static void *fake_open(void *h, unsigned d, int *f, unsigned *c, unsigned *r, int *s) {
    (void)h; (void)f; (void)c; (void)r;
    if (fake_fault("open_stream")) { fake_log("open_stream %u failed", d); *s = -1; return NULL; }
    unsigned object = 0, place = 0;
    while (object < 8 && fake_objects[object]) object++;
    while (place < 8 && fake_streams[place]) place++;
    if (object == 8 || place == 8) { *s = -1; return NULL; }
    fake_objects[object] = (int)d; fake_streams[place] = &fake_objects[object];
    fake_log("open_stream %u", d); *s = 0; return &fake_objects[object];
}
static void fake_close(void *h, void *s) {
    (void)h;
    unsigned place = 0;
    while (place < 8 && fake_streams[place] != s) place++;
    if (place == 8) return;
    fake_log("close_stream %d", *fake_streams[place]); *fake_streams[place] = 0;
    for (; place < 7; place++) fake_streams[place] = fake_streams[place + 1];   /* a vector: the later ones move up */
    fake_streams[7] = NULL;
}
static int fake_set_mode(void *h, int mode) {
    (void)h;
    char name[32]; snprintf(name, sizeof name, "set_mode_%d", mode);
    if (fake_fault(name)) { fake_log("set_mode %d failed", mode); return -1; }
    if (mode == fake_mode) { fake_log("set_mode %d same", mode); return 0; }
    fake_log("set_mode %d", mode);
    if (fake_mode == 2 && fake_speech && !fake_fault("stuck_open")) { fake_speech = 0; fake_log("speech close"); }
    fake_mode = mode; fake_policy = mode == 2; return 0;
}
/* The Bluetooth parameters as the stock HAL keeps them: BT_SCO, the band (bt_wbs), the headset's NREC. A key the
 * stock HAL does not know is left over: it answers BAD_VALUE (-22), as AudioALSAHardware::setParameters does. */
static int fake_bt_sco, fake_bt_wbs, fake_bt_nrec = -1;
static void fake_string8_new(void *text, const char *pairs) { *(char **)text = strdup(pairs); }
static void fake_string8_delete(void *text) { free(*(char **)text); *(char **)text = NULL; }
static int fake_set_parameters(void *h, const void *text) {
    (void)h;
    const char *pairs = *(char *const *)text;
    if (!pairs) { fake_log("parameters without a string"); return -1; }
    if (fake_fault("parameters")) { fake_log("parameters %s failed", pairs); return -1; }
    char copy[256]; snprintf(copy, sizeof copy, "%s", pairs);
    int result = 0;
    for (char *save = NULL, *pair = strtok_r(copy, ";", &save); pair; pair = strtok_r(NULL, ";", &save)) {
        if (!strcmp(pair, "BT_SCO=on") || !strcmp(pair, "BT_SCO=off")) fake_bt_sco = pair[8] == 'n';
        else if (!strcmp(pair, "bt_wbs=on") || !strcmp(pair, "bt_wbs=off")) fake_bt_wbs = pair[8] == 'n';
        else if (!strcmp(pair, "bt_headset_nrec=on") || !strcmp(pair, "bt_headset_nrec=off")) fake_bt_nrec = pair[17] == 'n';
        else if (strncmp(pair, "bt_headset_name=", 16)) result = -22;
    }
    fake_log("parameters %s%s", pairs, result ? " LEFT OVER" : "");
    return result;
}
static int fake_route(void *m, unsigned d) {
    (void)m;
    if (!fake_policy || !d || fake_fault("route_ignored")) { fake_log("route %u ignored", d); return 0; }
    if (sco_device((int)d) && !fake_bt_sco) fake_log("route %u WITHOUT BT_SCO", d);
    if (sco_device((int)d)) fake_log("bt route %u %s nrec %d", d, fake_bt_wbs ? "16000" : "8000", fake_bt_nrec);
    if (fake_fault("route_drop")) { fake_speech = 0; fake_log("route %u dropped speech", d); return 0; }
    if (!fake_speech) fake_log("speech open %u", d); else if (fake_speech != (int)d) fake_log("speech route %u", d);
    fake_speech = (int)d; fake_log("gain %u", d); return 0;
}
/* The two stock level calls: analog (the stock function hands the index to the speech gain table only while a call
 * is open) and modem. */
static int fake_level(const char *kind, bool analog, int stream, int device, int index, int force) {
    if (fake_fault(kind)) { fake_log("%s failed", kind); return -1; }
    /* A SCO device's table has 16 entries (0 mutes), on the Bluetooth stream; the others 8, on the voice stream. */
    const char *stream_check = stream != (sco_device(device) ? 6 : 0) ? " WRONG STREAM" : "";
    if (analog)
        fake_log("analog_level stream %d device %d index %d force %d%s%s", stream, device, index, force,
                 !fake_speech ? " NO CALL: media gain" : index < 1 || index > (sco_device(device) ? 15 : 7) ? " OUTSIDE THE TABLE" : "",
                 stream_check);
    else
        fake_log("modem_level stream %d device %d index %d speech %s%s%s", stream, device, index, fake_speech ? "on" : "off",
                 !index && fake_speech ? " DOWNLINK MUTED" : "", stream_check);
    return 0;
}
static int fake_analog_level(void *m, int stream, int device, int index, int force) { (void)m; return fake_level("analog_level", true, stream, device, index, force); }
static int fake_modem_level(void *m, int stream, int device, int index) { (void)m; return fake_level("modem_level", false, stream, device, index, 0); }
static unsigned fake_is_open(void *m) { (void)m; return 0xabcdef00u | (fake_speech != 0); }   /* a bool: only the low byte counts */
/* FLIP_AUDIO_TEST_PCM appends every write to one file; FLIP_AUDIO_TEST_PCM_DIR appends it to <device>.pcm in a
 * directory (0.pcm: a write to a closed stream); FLIP_AUDIO_TEST_WRITE_US paces a write (default 10 ms, the
 * length of a 960-sample buffer); the fault word "write_stream" fails writes. */
static int fake_write(void *s, const void *p, unsigned n) {
    const char *pace = getenv("FLIP_AUDIO_TEST_WRITE_US"), *directory = getenv("FLIP_AUDIO_TEST_PCM_DIR");
    if (fake_fault("write_stream")) { fake_log("write_stream %u failed", n); return -1; }
    const char *path = getenv("FLIP_AUDIO_TEST_PCM");
    FILE *file = path ? fopen(path, "ab") : NULL;
    if (file) { fwrite(p, 1, n, file); fclose(file); }
    if (directory) {
        char name[512]; snprintf(name, sizeof name, "%s/%d.pcm", directory, *(int *)s);
        file = fopen(name, "ab"); if (file) { fwrite(p, 1, n, file); fclose(file); }
    }
    usleep(pace ? (useconds_t)atoi(pace) : 10000); return (int)n;
}
static int fake_standby(void *s, int force) {
    (void)s; (void)force;
    const char *path = getenv("FLIP_AUDIO_TEST_STANDBY");
    if (path) { FILE *file = fopen(path, "a"); if (file) { fputs("standby\n", file); fclose(file); } }
    return 0;
}
static void *fake_input_open(void *h, unsigned d, int *f, unsigned *c, unsigned *r, int *s, unsigned a) {
    (void)h; (void)f; (void)c; (void)r; (void)a;
    if (fake_fault("input_open")) { fake_log("input_open failed"); *s = -1; return NULL; }
    fake_log("input_open %x", d);
    *s = 0; return (void *)1;
}
static void fake_input_close(void *h, void *s) { (void)h; (void)s; fake_log("input_close"); }
static int fake_read(void *s, void *p, int n) { (void)s; memset(p, 0x10, (size_t)n); usleep(20000); return n; }
static int fake_volume(void *h, float v) {
    (void)h;
    if (fake_fault("volume")) { fake_log("voice_volume failed"); return -1; }
    /* The index the library derives from the float by itself (1..6); the level proper follows as analog_level. */
    fake_log("voice_volume %.2f device %d analog %d", (double)v, fake_streams[0] ? *fake_streams[0] : 2, (int)(v * 5.0f) + 1); return 0;
}
static int fake_mute(void *h, int m) {
    (void)h;
    if (fake_fault("mute")) { fake_log("mute failed"); return -1; }
    fake_log("mute %d", m); return 0;
}
#endif

#ifdef FLIP_AUDIO_ALSA
#include "flip-audiod-alsa.h"
#endif

static int audio_main(int argc, char **argv, char **environment)
{
    (void)argc; (void)argv; (void)environment;
    signal(SIGPIPE, SIG_IGN); umask(0077);
    if (pipe2(stop_pipe, O_CLOEXEC | O_NONBLOCK)) return 1;
    struct sigaction action = {.sa_handler = stop_signal};
    sigaction(SIGTERM, &action, NULL); sigaction(SIGINT, &action, NULL);
    const char *path = "/run/flip-audio.sock";
#ifdef FLIP_AUDIO_HOST_TEST
    if (getenv("FLIP_AUDIO_SOCK")) path = getenv("FLIP_AUDIO_SOCK");
#endif
    if (strlen(path) >= sizeof ((struct sockaddr_un *)0)->sun_path) return 1;
#ifdef FLIP_AUDIO_ALSA
    int server = alsa_listener();           /* one instance: systemd's socket unit starts only one */
    if (server < 0) { fprintf(stderr, "flip-audiod: start it through vortex-audio.socket\n"); return 1; }
#else
    char lock_path[128]; snprintf(lock_path, sizeof lock_path, "%s.lock", path);
    int lock = open(lock_path, O_CREAT | O_RDWR | O_CLOEXEC, 0600);
    struct flock ownership = {.l_type = F_WRLCK, .l_whence = SEEK_SET};
    if (lock < 0 || fcntl(lock, F_SETLK, &ownership)) return 1;
#endif
    audio_awake(0); /* Release only this owner's stale lock after a crash. */
    prctl(PR_SET_NAME, "flip-audiod", 0, 0, 0);
    const char *volume_path = "/etc/flip/volume";
#ifdef FLIP_AUDIO_HOST_TEST
    if (getenv("FLIP_AUDIO_VOLUME_CONFIG")) volume_path = getenv("FLIP_AUDIO_VOLUME_CONFIG");
#endif
    if (quiet()) output_device = 1;
    int saved = flip_read_setting_int(volume_path, -1);
    if (saved >= 0 && saved <= 100) { volume = saved; volume_saved = 1; }
#if defined(FLIP_AUDIO_ALSA)
    alsa_load();
#elif defined(FLIP_AUDIO_HOST_TEST)
    hardware = manager = (void *)1;
    output_open = fake_open; output_write = fake_write; output_close = fake_close;
    output_standby = fake_standby;
    input_open = fake_input_open; input_read = fake_read; input_close = fake_input_close;
    set_parameters = fake_set_parameters; string8_new = fake_string8_new; string8_delete = fake_string8_delete;
    set_mode = fake_set_mode; call_route = fake_route; call_is_open = fake_is_open; call_modem_level = fake_modem_level; call_analog_level = fake_analog_level; voice_volume = fake_volume; mic_mute = fake_mute;
#else
    void *library = dlopen("/vendor/lib/hw/audio.primary.mt6739.so", RTLD_NOW);
    if (!library) { fprintf(stderr, "%s\n", dlerror()); return 1; }
#define LOAD(variable, symbol) do { variable = dlsym(library, symbol); if (!variable) { fprintf(stderr, "missing %s\n", symbol); return 1; } } while (0)
    void *(*get_hardware)(void), *(*get_manager)(void);
    int (*init_check)(void *);
    LOAD(get_hardware, "_ZN7android17AudioALSAHardware11GetInstanceEv");
    LOAD(init_check, "_ZN7android17AudioALSAHardware9initCheckEv");
    LOAD(get_manager, "_ZN7android22AudioALSAStreamManager11getInstanceEv");
    LOAD(output_open, "_ZN7android17AudioALSAHardware16openOutputStreamEjPiPjS2_S1_");
    LOAD(output_write, "_ZN7android18AudioALSAStreamOut5writeEPKvj");
    LOAD(output_close, "_ZN7android17AudioALSAHardware17closeOutputStreamEP26AudioMTKStreamOutInterface");
    LOAD(output_standby, "_ZN7android18AudioALSAStreamOut7standbyEb");
    LOAD(input_open, "_ZN7android17AudioALSAHardware15openInputStreamEjPiPjS2_S1_20audio_in_acoustics_t");
    LOAD(input_read, "_ZN7android17AudioALSAStreamIn4readEPvi");
    LOAD(input_close, "_ZN7android17AudioALSAHardware16closeInputStreamEP25AudioMTKStreamInInterface");
    LOAD(set_mode, "_ZN7android17AudioALSAHardware7setModeEi");
    LOAD(call_route, "_ZN7android22AudioALSAStreamManager28routingOutputDevicePhoneCallEj");
    LOAD(call_is_open, "_ZN7android22AudioALSAStreamManager15isPhoneCallOpenEv");
    LOAD(call_modem_level, "_ZN7android22AudioALSAStreamManager14setVolumeIndexEiii");
    LOAD(call_analog_level, "_ZN7android22AudioALSAStreamManager15setAnalogVolumeEiiib");
    LOAD(voice_volume, "_ZN7android17AudioALSAHardware14setVoiceVolumeEf");
    LOAD(mic_mute, "_ZN7android17AudioALSAHardware10setMicMuteEb");
    LOAD(set_parameters, "_ZN7android17AudioALSAHardware13setParametersERKNS_7String8E");
    LOAD(string8_new, "_ZN7android7String8C1EPKc");          /* libutils, the HAL's own dependency */
    LOAD(string8_delete, "_ZN7android7String8D1Ev");
    hardware = get_hardware();
    if (!hardware || init_check(hardware)) return 1;
    manager = get_manager();
    if (!manager) return 1;
#endif
#ifndef FLIP_AUDIO_ALSA
    int server = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    snprintf(address.sun_path, sizeof address.sun_path, "%s", path);
    unlink(address.sun_path);
#endif
    if (pipe2(wake_pipe, O_CLOEXEC | O_NONBLOCK)) return 1;
    /* Generations continue across a restart of this service: each one starts above the boot-clock nanosecond it
     * started at, and an earlier instance admitted far fewer workers than nanoseconds passed since it started, so
     * no generation a client kept from a dead instance names a worker of this one. They mean nothing after a reboot. */
    struct timespec boot;
    if (clock_gettime(CLOCK_BOOTTIME, &boot)) return 1;
    next_generation = (unsigned long long)boot.tv_sec * 1000000000ull + (unsigned long long)boot.tv_nsec;
#ifndef FLIP_AUDIO_ALSA
    if (server < 0 || bind(server, (struct sockaddr *)&address, sizeof address) || listen(server, 8)) return 1;
    chmod(address.sun_path, 0660);
#endif
    jack_open();
    while (!stopping) {
        /* Requests and the jack, one at a time on this thread; nothing wakes it otherwise. */
        struct pollfd ready[3] = {{.fd = server, .events = POLLIN}, {.fd = stop_pipe[0], .events = POLLIN}, {.fd = jack_fd, .events = POLLIN}};
        if (poll(ready, jack_fd >= 0 ? 3 : 2, -1) < 0) { if (errno == EINTR) continue; return 1; }
        if (jack_fd >= 0 && ready[2].revents) jack_read();
        if (!(ready[0].revents & POLLIN)) continue;
        int fd = accept4(server, NULL, NULL, SOCK_CLOEXEC);
        if (fd < 0) { if (errno == EINTR) continue; return 1; }
        struct timeval timeout = {.tv_sec = 2};
        setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof timeout);
        char line[560]; size_t used = 0;
        long long deadline = now_ms() + 2000;
        while (used < sizeof line - 1 && !stopping) {
            struct pollfd ready = {fd, POLLIN, 0};
            long long remaining = deadline - now_ms();
            if (remaining <= 0 || poll(&ready, 1, (int)remaining) <= 0) break;
            char control[CMSG_SPACE(sizeof(int))];
            struct iovec part = {line + used, sizeof line - 1 - used};
            struct msghdr message = {.msg_iov = &part, .msg_iovlen = 1, .msg_control = control, .msg_controllen = sizeof control};
            ssize_t n = recvmsg(fd, &message, MSG_CMSG_CLOEXEC);
            for (struct cmsghdr *c = CMSG_FIRSTHDR(&message); n >= 0 && c; c = CMSG_NXTHDR(&message, c)) {
                if (c->cmsg_level != SOL_SOCKET || c->cmsg_type != SCM_RIGHTS) continue;
                int *files = (int *)CMSG_DATA(c);
                for (size_t i = 0; i < (c->cmsg_len - CMSG_LEN(0)) / sizeof(int); i++) {
                    if (passed_file < 0) passed_file = files[i];       /* one file per request; more are closed */
                    else close(files[i]);
                }
            }
            if (n <= 0) break;
            if (memchr(line + used, 0, (size_t)n)) { used = 0; break; }
            used += (size_t)n;
            if (memchr(line, '\n', used)) break;
        }
        line[used] = 0;
        if (!used || used == sizeof line - 1 || !strchr(line, '\n')) reply(fd, "ERROR incomplete audio command\n");
        else {
            line[strcspn(line, "\r\n")] = 0;
            jack_read();             /* a switch the client has already seen is applied before its request */
            execute(line, fd);
        }
        if (passed_file >= 0) close(take_passed_file());
        close(fd);
    }
    stop_playback();
    ringback_join();
    if (wake_pipe[0] >= 0) { close(wake_pipe[0]); close(wake_pipe[1]); wake_pipe[0] = wake_pipe[1] = -1; }
    if ((call_device || call_stream) && !call_leave()) flip_device_publish("earpiece",0);
#ifndef FLIP_AUDIO_ALSA
    unlink(path);                           /* systemd's socket outlives this service */
#endif
    close(server);
    return 0;
}

#if defined(FLIP_AUDIO_HOST_TEST) || defined(FLIP_AUDIO_ALSA)
int main(int argc, char **argv) { return audio_main(argc, argv, NULL); }
#else
#include "flip-bionic-entry.h"
FLIP_BIONIC_ENTRY(audio_main)
#endif

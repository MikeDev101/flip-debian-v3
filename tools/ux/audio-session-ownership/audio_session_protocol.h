/* Shared audio session ownership and acknowledgement protocol (board items 46 & 48).
 *
 * Wire requests accepted by flip-audiod on /run/flip-audio.sock:
 *   S:<32-lowercase-hex> <command>\n     client-minted 128-bit session token
 *   G:0 <start-command>\n                request daemon-assigned generation without client token
 *   G:<1..ULLONG_MAX> <control-cmd>\n    act only on the acknowledged daemon generation
 *
 * Generations increase for as long as the phone is up, across restarts of flip-audiod (each instance starts above
 * the CLOCK_BOOTTIME nanosecond it started at), so one kept from a dead instance is answered `SKIPPED stale`.
 * They mean nothing after a reboot: never store one. Tokens are minted per operation and never reused.
 *
 * Wire acknowledgements from flip-audiod:
 *   Owned stream (`G:0 stream R C` or `S:<tok> stream R C`):
 *     READY <gen>\n                      HAL output open; <gen> is active (> 0)
 *     PLAYING <monotonic_ms>\n           first PCM buffer written to HAL
 *     OK\n                               all received frames written after peer SHUT_WR
 *     ERROR playback cancelled\n         stopped, replaced, preempted (ring/call/alert) or peer gone
 *     ERROR pause timeout\n              single 70 s CLOCK_MONOTONIC pause bound expired
 *     ERROR playback failed\n            HAL open or write failure (including final partial buffer)
 *     ERROR call in progress\n           refused before READY: active speech route
 *     ERROR ringing\n                    refused before READY: active incoming ringtone
 *     ERROR alert in progress\n          refused before READY: active emergency alert WAV
 *
 *   Owned WAV/capture (`S:<tok>` or `G:0` on play, playat, alert, record):
 *     SESSION <gen>\n                    HAL stream open; <gen> is active (> 0)
 *     PLAYING <monotonic_ms>\n           first PCM buffer written (`playat`)
 *     RECORDING <monotonic_ms>\n         first PCM buffer captured (`record`)
 *     OK\n | ERROR <reason>\n            terminal outcome
 *
 *   Scoped controls (`S:<tok>` or `G:<gen>` on pause, resume, stream-pause, stream-resume,
 *   stop, media-stop, alert-stop, stream-stop, record-stop, ring-stop):
 *     OK\n                               matched live worker and applied state change
 *     SKIPPED stale\n                    worker ended or replaced; current audio untouched
 *     ERROR <reason>\n                   rejected (e.g. non-pausable owner or malformed command)
 */
#ifndef FLIP_AUDIO_SESSION_PROTOCOL_H
#define FLIP_AUDIO_SESSION_PROTOCOL_H

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

enum audio_control_reply {
    AUDIO_CONTROL_ERR = 0,
    AUDIO_CONTROL_OK = 1,
    AUDIO_CONTROL_STALE = 2,
};

static inline long long audio_session_now_ms(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

static inline bool audio_session_token_valid(const char *token)
{
    return token && strlen(token) == 32 && strspn(token, "0123456789abcdef") == 32;
}

static inline bool audio_session_token_new(char out[33])
{
    unsigned char random[16];
    int fd = open("/dev/urandom", O_RDONLY | O_CLOEXEC);
    bool ok = fd >= 0 && read(fd, random, sizeof random) == (ssize_t)sizeof random;
    if (fd >= 0) close(fd);
    if (!ok) { out[0] = 0; return false; }
    for (unsigned i = 0; i < sizeof random; i++) snprintf(out + i * 2, 3, "%02x", random[i]);
    return true;
}

static inline bool audio_session_parse_u64_line(const char *line, const char *prefix, unsigned long long *out)
{
    size_t plen = strlen(prefix);
    if (!line || strncmp(line, prefix, plen)) return false;
    const char *digits = line + plen;
    if (*digits < '1' || *digits > '9') return false;
    char *end = NULL;
    errno = 0;
    unsigned long long val = strtoull(digits, &end, 10);
    if (errno || !val || !end || (*end != '\0' && *end != '\n' && *end != '\r')) return false;
    *out = val;
    return true;
}

/* Parses `READY` (*generation_out = 0) or `READY <gen>` (*generation_out = gen > 0). */
static inline bool audio_session_parse_ready(const char *line, unsigned long long *generation_out)
{
    if (!line || !generation_out) return false;
    if (!strcmp(line, "READY") || !strcmp(line, "READY\n")) {
        *generation_out = 0;
        return true;
    }
    return audio_session_parse_u64_line(line, "READY ", generation_out);
}

/* Parses `SESSION <gen>` emitted by owned play/playat/alert/record workers and by flip-music. */
static inline bool audio_session_parse_session(const char *line, unsigned long long *generation_out)
{
    if (!line || !generation_out) return false;
    return audio_session_parse_u64_line(line, "SESSION ", generation_out);
}

/* Higher-priority owners that refuse admission of a media or Music stream without indicating a broken file. */
static inline bool audio_session_is_refused(const char *line)
{
    if (!line) return false;
    size_t n = strcspn(line, "\r\n");
    return (n == 22 && !strncmp(line, "ERROR call in progress", 22)) ||
           (n == 13 && !strncmp(line, "ERROR ringing", 13)) ||
           (n == 23 && !strncmp(line, "ERROR alert in progress", 23));
}

/* Formats `S:<token> stream <rate> <channels>\n` when token is provided, else `G:0 stream <rate> <channels>\n`. */
static inline int audio_session_format_stream_open(char *buf, size_t size, const char *token, unsigned rate, unsigned channels)
{
    if (token && token[0]) {
        if (!audio_session_token_valid(token)) return -1;
        int n = snprintf(buf, size, "S:%s stream %u %u\n", token, rate, channels);
        return (n > 0 && (size_t)n < size) ? n : -1;
    }
    int n = snprintf(buf, size, "G:0 stream %u %u\n", rate, channels);
    return (n > 0 && (size_t)n < size) ? n : -1;
}

/* Waits up to timeout_ms for the answer: for helper processes (flip-music, tests) only. flip-ui never waits on its
 * LVGL thread; it uses plat_audio_control_session(), which completes later as a job. */
static inline enum audio_control_reply audio_session_send(const char *sock_path, const char *command, int timeout_ms)
{
    if (!sock_path || !sock_path[0] || !command || !command[0]) return AUDIO_CONTROL_ERR;
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    if (strlen(sock_path) >= sizeof address.sun_path) return AUDIO_CONTROL_ERR;
    snprintf(address.sun_path, sizeof address.sun_path, "%s", sock_path);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0) return AUDIO_CONTROL_ERR;
    long long deadline = audio_session_now_ms() + (timeout_ms > 0 ? timeout_ms : 500);
    if (connect(fd, (const struct sockaddr *)&address, sizeof address) < 0) {
        if (errno != EINPROGRESS && errno != EAGAIN) { close(fd); return AUDIO_CONTROL_ERR; }
        struct pollfd wfd = {.fd = fd, .events = POLLOUT};
        long long rem = deadline - audio_session_now_ms();
        if (rem <= 0 || poll(&wfd, 1, (int)rem) <= 0) { close(fd); return AUDIO_CONTROL_ERR; }
        int err = 0; socklen_t len = sizeof err;
        if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &err, &len) < 0 || err) { close(fd); return AUDIO_CONTROL_ERR; }
    }
    size_t length = strlen(command), sent = 0;
    while (sent < length) {
        ssize_t n = send(fd, command + sent, length - sent, MSG_NOSIGNAL);
        if (n > 0) { sent += (size_t)n; continue; }
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
            struct pollfd wfd = {.fd = fd, .events = POLLOUT};
            long long rem = deadline - audio_session_now_ms();
            if (rem > 0 && poll(&wfd, 1, (int)rem) > 0) continue;
        }
        close(fd); return AUDIO_CONTROL_ERR;
    }
    (void)shutdown(fd, SHUT_WR);
    char reply[128];
    size_t used = 0;
    while (used + 1 < sizeof reply) {
        long long rem = deadline - audio_session_now_ms();
        struct pollfd rfd = {.fd = fd, .events = POLLIN};
        if (rem <= 0) { close(fd); return AUDIO_CONTROL_ERR; }
        int pr = poll(&rfd, 1, (int)rem);
        if (pr < 0 && errno == EINTR) continue;
        if (pr <= 0) { close(fd); return AUDIO_CONTROL_ERR; }
        ssize_t n = read(fd, reply + used, sizeof reply - 1 - used);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) continue;
        if (n <= 0) break;
        used += (size_t)n;
        if (memchr(reply, '\n', used)) break;
    }
    close(fd);
    reply[used] = 0;
    if (!strcmp(reply, "OK\n")) return AUDIO_CONTROL_OK;
    if (!strcmp(reply, "SKIPPED stale\n")) return AUDIO_CONTROL_STALE;
    return AUDIO_CONTROL_ERR;
}

/* Never degrades an absent or malformed token into an unscoped global command. */
static inline enum audio_control_reply audio_session_control_token(const char *sock_path, const char *token, const char *command, int timeout_ms)
{
    if (!audio_session_token_valid(token) || !command || !command[0]) return AUDIO_CONTROL_STALE;
    char buf[576];
    int n = snprintf(buf, sizeof buf, "S:%s %s", token, command);
    if (n < 0 || (size_t)n >= sizeof buf) return AUDIO_CONTROL_ERR;
    return audio_session_send(sock_path, buf, timeout_ms);
}

/* Never degrades generation 0 into an unscoped global command. */
static inline enum audio_control_reply audio_session_control_generation(const char *sock_path, unsigned long long generation, const char *command, int timeout_ms)
{
    if (!generation || !command || !command[0]) return AUDIO_CONTROL_STALE;
    char buf[576];
    int n = snprintf(buf, sizeof buf, "G:%llu %s", generation, command);
    if (n < 0 || (size_t)n >= sizeof buf) return AUDIO_CONTROL_ERR;
    return audio_session_send(sock_path, buf, timeout_ms);
}

#endif /* FLIP_AUDIO_SESSION_PROTOCOL_H */

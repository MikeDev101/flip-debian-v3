/* flip-music: play one music file, or a station (internet radio), through the single audio owner (flip-audiod).
 *
 *   flip-music play [--session TOKEN] [--identity INODE:SIZE:MTIME_NS] OFFSET_MS PATH      decoded by flip-ffmpeg
 *   flip-music live [--session TOKEN] URL                                                  received by flip-ffmpeg-live
 *
 * TOKEN (32 lowercase hex, minted by the caller for this start and never reused) owns the stream: the daemon
 * applies stream-pause / stream-resume / stream-stop only when they carry it (tools/ux/audio-session-ownership,
 * section 4), so a late control for an earlier song can never touch this one. Without it the start is `G:0`.
 * IDENTITY: the file the library read; the opened file must still be it (else exit 3, nothing played).
 *
 * The decoder writes 48 kHz stereo 16-bit PCM straight into the audio daemon's connection (`stream 48000 2`);
 * nothing is copied here (a station's sound is, see live) and nothing is decoded ahead into RAM or onto a disk. When the daemon pauses the music it
 * stops reading, the connection fills and the decoder blocks: a paused song costs no CPU. This process stays only
 * to report, one line each on standard output:
 *   SESSION <gen>   the daemon's generation of this stream (for correlation)
 *   PLAYING <ms>    the daemon wrote the first buffer at CLOCK_MONOTONIC <ms> (the position clock starts here)
 *   STATION <text>  live: the station's own name                (UTF-8, at most TEXT_MAX bytes, no control characters)
 *   TITLE <text>    live: what it plays now, may be empty       (the same)
 *   OK              played to the end                                                    exit 0
 *   ERROR <why>     audio service unavailable (not running, refused the request)          exit 1
 *                   stopped: stream-stop / stop, a newer sound, a ring or call took the
 *                   speaker, a pause left longer than the daemon's bound, SIGTERM          exit 2
 *                   nothing could be decoded, or the file is not the one asked for       exit 3
 *                   refused: a call or a ring holds the audio                             exit 4
 *                   the decoder failed after part of the song was played                  exit 5
 *                   the output failed (the daemon's HAL write or open failed)              exit 6
 *                   the audio service ended in the middle (daemon restart)                exit 7
 *                   refused: an emergency alert or a ringing alarm holds the loudspeaker  exit 8
 * live: flip-ffmpeg-live (tools/build-media.sh) receives and decodes, whatever format the station sends; it checks the
 * certificate of an https:// address, and runs as the media parser's own user through flip-hookd. Its pipe holds
 * AHEAD bytes of sound and is heard once a quarter of it is there, or PRELOAD_MS after the first; the same again after
 * it ran dry, so a poor connection gives a pause and not a stutter. An address that names a list (.m3u, .pls, .asx, .xspf)
 * is looked up first (flip-stations address). A station that ends or breaks off after it was
 * heard is exit 0 or 5, one that never played exit 3. One that sends nothing for STALL_MS, or a quarter of it once
 * it was heard (its sound ahead is played by then), is ended here: a dead connection has no end of its own.
 * A connection does not outlive its network, and a receiver cannot move to another. So when the phone's way out changes
 * (Wi-Fi to mobile data, or back), a second one joins the station by the new one while the first plays what it holds
 * ahead; it takes over when the first runs dry, or after HANDOVER_MS. That is why a station's sound passes through here.
 * SIGTERM ends the decoder and exits 2 (the caller also sends stream-stop, so the daemon drops what it holds).
 * The file is opened once and the decoder reads that open file (/proc/self/fd), so a rename or replace between the
 * check and the decode cannot substitute another file.
 *
 * Environment (tests): FLIP_AUDIO_SOCK (default /run/flip-audio.sock), FLIP_FFMPEG (default
 * /usr/local/bin/flip-ffmpeg), FLIP_FFMPEG_LIVE (a receiver run directly), FLIP_MUSIC_STALL_MS, FLIP_AUDIO_NATIVE (default flip-audio-native, used once to start the service). */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <arpa/inet.h>
#include <linux/rtnetlink.h>
#include <linux/sockios.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "audio_session_protocol.h"
#include "../../../build/tools/flip-ui-hook.h"

#define FILE_FD 3
#define TEXT_MAX 200
#define STALL_MS 20000
#define STALL_CHECKS 8
#define STALL_CHECKS_HEARD 2
#define HANDOVER_MS 6000
#define AHEAD (1 << 20)                /* 5.5 s of sound */
#define PRELOAD_MS 2000
#define NEARLY_DRY 65536               /* bytes the daemon still has to read, as the socket counts them: about 0.2 s */

static int wake[2] = {-1, -1};
static volatile sig_atomic_t terminated;
static void on_signal(int number)
{
    int saved = errno;
    if (number == SIGTERM || number == SIGINT || number == SIGHUP) terminated = 1;
    if (wake[1] >= 0) { char byte = 1; ssize_t n = write(wake[1], &byte, 1); (void)n; }
    errno = saved;
}

static void say(const char *line)
{
    /* The caller may be gone (an interface restart): the music then simply plays to its end. */
    ssize_t n = write(1, line, strlen(line)); (void)n;
}

static long long monotonic_ms(void)
{
    struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

static int connect_audio(const char *path)
{
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    if (fd < 0 || strlen(path) >= sizeof address.sun_path) { if (fd >= 0) close(fd); return -1; }
    strcpy(address.sun_path, path);
    if (connect(fd, (struct sockaddr *)&address, sizeof address)) { close(fd); return -1; }
    return fd;
}

/* The service is started on demand by its client tool, as for every other sound; then connect again. */
static int connect_or_start(const char *path)
{
    int fd = connect_audio(path);
    if (fd >= 0) return fd;
    const char *native = getenv("FLIP_AUDIO_NATIVE"); if (!native) native = "flip-audio-native";
    pid_t pid = fork();
    if (pid == 0) {
        int null = open("/dev/null", O_RDWR | O_CLOEXEC);
        if (null < 0 || dup2(null, 0) < 0 || dup2(null, 1) < 0 || dup2(null, 2) < 0) _exit(127);
        execlp(native, native, "status", (char *)NULL); _exit(127);
    }
    if (pid < 0) return -1;
    int status; while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
    return connect_audio(path);
}

/* One reply line, at most `size` - 1 bytes, within `deadline_ms` (monotonic). Returns its length, -1 if none. */
static int read_line(int fd, char *line, size_t size, long long deadline_ms)
{
    size_t used = 0;
    while (used + 1 < size) {
        long long left = deadline_ms - monotonic_ms();
        struct pollfd ready = {fd, POLLIN, 0};
        if (left <= 0 || poll(&ready, 1, (int)left) <= 0) return -1;
        ssize_t n = read(fd, line + used, 1);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return -1;
        if (line[used] == '\n') { line[used] = 0; return (int)used; }
        used++;
    }
    return -1;
}

/* The decoder's process: its sound goes to `audio`, its messages to `messages` (-1: nowhere). In the child, `null` is
 * /dev/null, opened. */
static pid_t decoder_fork(int audio, int messages, int *null)
{
    pid_t pid = fork();
    if (pid) return pid;
    signal(SIGPIPE, SIG_DFL); signal(SIGTERM, SIG_DFL); signal(SIGINT, SIG_DFL); signal(SIGHUP, SIG_DFL);
    signal(SIGCHLD, SIG_DFL);
    *null = open("/dev/null", O_RDWR | O_CLOEXEC);
    if (*null < 0 || dup2(*null, 0) < 0 || dup2(audio, 1) < 0 || dup2(messages < 0 ? *null : messages, 2) < 0) _exit(127);
    return 0;
}

/* An FFmpeg command line that turns INPUT into the daemon's sound; OPTIONS are the input's own. */
static void arguments(const char **argv, const char *program, const char *says, const char *protocols, const char *const *options, const char *input)
{
    /* The build has no s16le muxer; rawvideo writes the packets of the one PCM stream as they are. */
    const char *const start[] = {program, "-nostdin", "-hide_banner", "-nostats", "-v", says, "-threads", "1", "-protocol_whitelist", protocols,
                                 "-max_alloc", "33554432", NULL};
    const char *const end[] = {"-i", input, "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le",
                               "-f", "rawvideo", "pipe:1", NULL}, *const *parts[] = {start, options, end};
    for (unsigned i = 0; i < 3; i++) for (const char *const *word = parts[i]; *word; word++) *argv++ = *word;
    *argv = NULL;
}

static pid_t decoder(int audio, unsigned offset_ms)
{
    char seek[32]; snprintf(seek, sizeof seek, "%u.%03u", offset_ms / 1000, offset_ms % 1000);
    int null; pid_t pid = decoder_fork(audio, -1, &null);
    if (pid) return pid;
    /* On the phone flip-hookd runs the decoder as the parser's own user, bounded there (ui_hook_parse); these bounds
     * hold the tests' decoder, run directly: address space and a generous CPU ceiling, since a song may be long. */
    struct rlimit memory = {192u << 20, 192u << 20}, cpu = {1800, 1800};
#ifndef FLIP_MUSIC_HOST_TEST
    if (setrlimit(RLIMIT_AS, &memory)) _exit(127);
#else
    (void)memory;      /* host tests run the ARM decoder under qemu-user, which reserves the guest's 4 GiB */
#endif
    if (setrlimit(RLIMIT_CPU, &cpu)) _exit(127);
    const char *argv[40], *from[] = {"-fd", "3", offset_ms ? "-ss" : NULL, seek, NULL};
    arguments(argv, "flip-ffmpeg", "error", "fd", from, "fd:");
    ui_hook_parse((char *const *)argv, FILE_FD, null);
    _exit(127);
}

/* ---- a station ---- */
static bool web_address(const char *url) { return !strncmp(url, "http://", 7) || !strncmp(url, "https://", 8); }
static bool list_address(const char *url)              /* the list names the stream */
{
    static const char *const ENDINGS[] = {".m3u", ".pls", ".asx", ".xspf"};
    size_t length = strcspn(url, "?#");
    for (size_t i = 0; i < sizeof ENDINGS / sizeof *ENDINGS; i++) {
        size_t n = strlen(ENDINGS[i]);
        if (length > n && !strncasecmp(url + length - n, ENDINGS[i], n)) return true;
    }
    return false;
}
/* In the receiver's own process: the stream a list names, one line of `flip-stations address`; false: none found. */
static bool list_first(const char *list, char *url, size_t size, int null)
{
    int out[2]; const char *helper = getenv("FLIP_STATIONS"); if (!helper) helper = "flip-stations";
    if (pipe2(out, O_CLOEXEC)) return false;
    pid_t pid = fork();
    if (pid == 0) {
        if (dup2(out[1], 1) < 0 || dup2(null, 2) < 0) _exit(127);
        execlp(helper, helper, "address", list, (char *)NULL); _exit(127);
    }
    close(out[1]);
    int length = pid < 0 ? -1 : read_line(out[0], url, size, monotonic_ms() + STALL_MS / 2);
    close(out[0]);
    if (pid > 0) { kill(pid, SIGKILL); while (waitpid(pid, NULL, 0) < 0 && errno == EINTR) {} }
    return length > 0 && web_address(url);
}
static pid_t receiver(int audio, int messages, const char *url)
{
    int null; pid_t pid = decoder_fork(audio, messages, &null);
    if (pid) return pid;
    char stream[2048];
    if (list_address(url)) { if (!list_first(url, stream, sizeof stream, null)) _exit(1); url = stream; }
    /* "verbose": where FFmpeg says the station's name and titles (message_line) */
    const char *argv[40];
    arguments(argv, "flip-ffmpeg-live", "verbose", "http,https,tls,tcp,crypto", (const char *const[]){NULL}, url);
    const char *direct = getenv("FLIP_FFMPEG_LIVE");
    if (direct) { execv(direct, (char *const *)argv); _exit(127); }
    _exit(ui_hook_exit_code(ui_hook_run((char *const *)argv, NULL, 0)));
}

/* One byte sequence of UTF-8 at `in` (`left` bytes): its length, 0 when it is not one. */
static size_t utf8_length(const unsigned char *in, size_t left)
{
    size_t n = in[0] < 0x80 ? 1 : in[0] >= 0xc2 && in[0] < 0xe0 ? 2 : in[0] >= 0xe0 && in[0] < 0xf0 ? 3 : in[0] >= 0xf0 && in[0] < 0xf5 ? 4 : 0;
    if (!n || n > left) return 0;
    for (size_t i = 1; i < n; i++) if ((in[i] & 0xc0) != 0x80) return 0;
    if ((in[0] == 0xe0 && in[1] < 0xa0) || (in[0] == 0xed && in[1] > 0x9f) || (in[0] == 0xf0 && in[1] < 0x90) || (in[0] == 0xf4 && in[1] > 0x8f)) return 0;
    return n;
}
/* What a station sends is anybody's text: control characters become spaces, spaces at the ends go, bytes that are not
 * UTF-8 are read as Latin-1 (what such stations send), and it is cut at TEXT_MAX bytes between characters. */
static void say_text(const char *word, const char *text, size_t length)
{
    char out[16 + TEXT_MAX + 2]; size_t head = (size_t)snprintf(out, 16, "%s ", word), used = head;
    const unsigned char *in = (const unsigned char *)text;
    while (length && in[0] <= ' ') { in++; length--; }
    while (length) {
        size_t n = utf8_length(in, length), size = n ? n : 2;
        if (used - head + size > TEXT_MAX) break;
        if (!n) { out[used++] = (char)(0xc0 | in[0] >> 6); out[used++] = (char)(0x80 | (in[0] & 0x3f)); n = 1; }
        else if (in[0] < ' ' || in[0] == 0x7f || (in[0] == 0xc2 && in[1] < 0xa0)) out[used++] = ' ';
        else { memcpy(out + used, in, n); used += n; }
        in += n; length -= n;
    }
    while (used > head && out[used - 1] == ' ') used--;
    out[used++] = '\n'; out[used] = 0;
    say(out);
}
/* FFmpeg's lines: "    icy-name        : <name>" where it describes the station, and at every change
 * "[http @ 0x...] Metadata update for StreamTitle: <title>". */
static void message_line(const char *line, bool *named)
{
    static const char NAME[] = "icy-name", TITLE[] = "Metadata update for StreamTitle: ";
    const char *text = line + strspn(line, " "), *title = line[0] == '[' ? strstr(line, TITLE) : NULL;
    if (title) say_text("TITLE", title + sizeof TITLE - 1, strlen(title + sizeof TITLE - 1));
    else if (!*named && text > line && !strncasecmp(text, NAME, sizeof NAME - 1) && (text = strchr(text, ':'))) {
        *named = true; say_text("STATION", text + 1, strlen(text + 1));
    }
}
/* What the decoder wrote; false: it closed. A line longer than the buffer (4080 bytes is the most a title can be) is
 * dropped whole. */
struct receiver {
    pid_t pid;                         /* 0: none, or ended (then `ok`: it said it went well) */
    bool ok;
    int sound, messages;               /* what it writes; -1: closed */
    int preload; long long first;      /* heard once so many bytes wait, or PRELOAD_MS after the first came (0: none yet) */
    bool ready, named;
    char way[2 * INET6_ADDRSTRLEN];    /* the phone's own addresses when it joined: the network it depends on */
    char text[4608]; size_t used; bool skipping;
};
static bool messages_read(struct receiver *r)
{
    char *text = r->text; size_t used = r->used; bool skipping = r->skipping;
    ssize_t n = read(r->messages, text + used, sizeof r->text - 1 - used);
    if (n <= 0) return n < 0 && (errno == EINTR || errno == EAGAIN);
    used += (size_t)n; text[used] = 0;
    for (size_t i = 0; i < used; i++) if (!text[i]) text[i] = ' ';
    char *newline;
    while ((newline = strpbrk(text, "\r\n"))) {
        *newline = 0;
        if (!skipping) message_line(text, &r->named);
        skipping = false; used -= (size_t)(newline + 1 - text);
        memmove(text, newline + 1, used + 1);
    }
    if (used == sizeof r->text - 1) { used = 0; skipping = true; }
    r->used = used; r->skipping = skipping;
    return true;
}

/* The station that plays: the receiver heard now, and the one that joins by a new network. */
static struct {
    const char *url;
    struct receiver now, next;
    bool next_sounds, given_up;
    long long next_due, next_until, handover_by; int next_failed;   /* next_due 0: nothing to try */
    int routes;                        /* says when the phone's routes change; -1: nothing does */
    char sound[16384 + 4]; size_t have, sent; unsigned frame;       /* on its way to the daemon; bytes of a torn frame */
} station = {.now = {.sound = -1, .messages = -1}, .next = {.sound = -1, .messages = -1}, .routes = -1};

/* The phone's own address on its way out, IPv4 and IPv6; empty: no way out. Nothing is sent (documentation addresses). */
static void way_out(char *out, size_t size)
{
    struct sockaddr_in v4 = {.sin_family = AF_INET, .sin_port = htons(9)};
    struct sockaddr_in6 v6 = {.sin6_family = AF_INET6, .sin6_port = htons(9)};
    inet_pton(AF_INET, "192.0.2.1", &v4.sin_addr); inet_pton(AF_INET6, "2001:db8::1", &v6.sin6_addr);
    char a4[INET6_ADDRSTRLEN] = "", a6[INET6_ADDRSTRLEN] = "";
    int fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0); socklen_t length = sizeof v4;
    if (fd >= 0 && !connect(fd, (struct sockaddr *)&v4, sizeof v4) && !getsockname(fd, (struct sockaddr *)&v4, &length)) inet_ntop(AF_INET, &v4.sin_addr, a4, sizeof a4);
    if (fd >= 0) close(fd);
    fd = socket(AF_INET6, SOCK_DGRAM | SOCK_CLOEXEC, 0); length = sizeof v6;
    if (fd >= 0 && !connect(fd, (struct sockaddr *)&v6, sizeof v6) && !getsockname(fd, (struct sockaddr *)&v6, &length)) inet_ntop(AF_INET6, &v6.sin6_addr, a6, sizeof a6);
    if (fd >= 0) close(fd);
    snprintf(out, size, a4[0] || a6[0] ? "%s %s" : "", a4, a6);
}
static bool receiver_start(struct receiver *r)
{
    int sound[2] = {-1, -1}, messages[2] = {-1, -1};
    *r = (struct receiver){.sound = -1, .messages = -1};
    way_out(r->way, sizeof r->way);
    if (pipe2(sound, O_CLOEXEC)) return false;
    if (pipe2(messages, O_CLOEXEC)) { close(sound[0]); close(sound[1]); return false; }
    pid_t pid = receiver(sound[1], messages[1], station.url);
    close(sound[1]); close(messages[1]);
    if (pid < 0 || fcntl(sound[0], F_SETFL, O_NONBLOCK)) {
        if (pid > 0) { kill(pid, SIGKILL); waitpid(pid, NULL, 0); }
        close(sound[0]); close(messages[0]); return false;
    }
    fcntl(sound[0], F_SETPIPE_SZ, AHEAD);
    r->pid = pid; r->sound = sound[0]; r->messages = messages[0]; r->preload = fcntl(sound[0], F_GETPIPE_SZ) / 4;
    return true;
}
static int receiver_waiting(const struct receiver *r) { int n = 0; return r->sound < 0 || ioctl(r->sound, FIONREAD, &n) ? 0 : n; }
static bool receiver_filling(const struct receiver *r) { return r->sound >= 0 && r->first && !r->ready; }
static bool receiver_ready(struct receiver *r, long long now)
{
    if (r->ready || r->sound < 0) return r->ready;
    int waiting = receiver_waiting(r); struct pollfd end = {r->sound, POLLIN, 0};
    if (waiting && !r->first) r->first = now;
    r->ready = waiting >= r->preload || (r->first && now >= r->first + PRELOAD_MS) || (poll(&end, 1, 0) > 0 && (end.revents & POLLHUP));
    return r->ready;
}
static void receiver_end(struct receiver *r)
{
    if (r->pid) { kill(r->pid, SIGKILL); while (waitpid(r->pid, NULL, 0) < 0 && errno == EINTR) {} }
    if (r->sound >= 0) close(r->sound);
    if (r->messages >= 0) close(r->messages);
    *r = (struct receiver){.sound = -1, .messages = -1};
}
static void receiver_reap(struct receiver *r)
{
    int status;
    if (r->pid && waitpid(r->pid, &status, WNOHANG) == r->pid) { r->pid = 0; r->ok = WIFEXITED(status) && !WEXITSTATUS(status); }
}
static int routes_open(void)
{
    struct sockaddr_nl address = {.nl_family = AF_NETLINK, .nl_groups = RTMGRP_IPV4_ROUTE | RTMGRP_IPV6_ROUTE};
    int fd = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC | SOCK_NONBLOCK, NETLINK_ROUTE);
    if (fd >= 0 && bind(fd, (struct sockaddr *)&address, sizeof address)) { close(fd); fd = -1; }
    return fd;
}
static bool station_start(const char *url)
{
    station.url = url; station.routes = routes_open();
    return receiver_start(&station.now);
}
static void station_end(void) { receiver_end(&station.now); receiver_end(&station.next); }
/* It is silent, or its caller is done: nothing more is joined, and what was heard is its end. */
static void station_give_up(void)
{
    station.given_up = true; station.next_due = 0; station.next_sounds = false;
    receiver_end(&station.next);
    if (station.now.pid) kill(station.now.pid, SIGKILL);         /* SIGCHLD goes on from here */
}
static void next_failed(long long now)
{
    receiver_end(&station.next); station.next_sounds = false;
    station.next_due = now + (1000LL << (station.next_failed < 5 ? station.next_failed++ : 5));
}
/* The way out may have changed: join by the new one, unless the receiver at hand came by it. */
static void station_follow(long long now)
{
    station.next_due = 0;
    char way[sizeof station.now.way]; way_out(way, sizeof way);
    if (station.given_up || !way[0] || !strcmp(way, station.next.pid || station.next_sounds ? station.next.way : station.now.way)) return;
    receiver_end(&station.next); station.next_sounds = false;
    if (!receiver_start(&station.next)) { next_failed(now); return; }
    station.next_until = now + STALL_MS;
}
static int unread(int audio) { int bytes = 0; return ioctl(audio, SIOCOUTQ, &bytes) ? 0 : bytes; }
static bool nearly_dry(int audio)
{
    return (!receiver_waiting(&station.now) || !station.now.ready) && station.sent == station.have && unread(audio) < NEARLY_DRY;
}
static void frame_complete(void)                            /* a receiver stopped inside a frame: never shift the next */
{
    if (!station.frame) return;
    memset(station.sound + station.have, 0, 4 - station.frame); station.have += 4 - station.frame; station.frame = 0;
}
/* Everything there is, until the receiver has no more or the daemon takes no more. */
static void station_pass(int audio, long long now)
{
    for (;;) {
        while (station.sent < station.have) {
            ssize_t n = send(audio, station.sound + station.sent, station.have - station.sent, MSG_DONTWAIT | MSG_NOSIGNAL);
            if (n < 0 && errno == EINTR) continue;
            if (n < 0 && errno == EAGAIN) return;
            if (n < 0) { station_give_up(); station.have = station.sent = station.frame = 0; break; }   /* its answer says why */
            station.sent += (size_t)n;
        }
        station.have = station.sent = 0;
        if (station.now.sound < 0 || !receiver_ready(&station.now, now)) return;
        ssize_t n = read(station.now.sound, station.sound, sizeof station.sound - 4);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && errno == EAGAIN) {
            if (!unread(audio)) { station.now.ready = false; station.now.first = 0; }      /* it ran dry */
            return;
        }
        if (n <= 0) { close(station.now.sound); station.now.sound = -1; frame_complete(); continue; }
        station.have = (size_t)n; station.frame = (station.frame + (unsigned)n) % 4;
    }
}
/* One round: who ended, who takes over, what is due. True: the station is over, and everything it sent is passed on. */
static bool station_round(int audio, long long now)
{
    receiver_reap(&station.now); receiver_reap(&station.next);
    station_pass(audio, now);
    if (station.next.sound >= 0 && !station.next_sounds) {
        if (receiver_ready(&station.next, now) && receiver_waiting(&station.next)) { station.next_sounds = true; station.next_failed = 0; station.handover_by = now + HANDOVER_MS; }
        else if (!station.next.pid || now >= station.next_until) next_failed(now);
    }
    if (station.next_due && now >= station.next_due) station_follow(now);
    bool ended = !station.now.pid && station.now.sound < 0 && station.sent == station.have;
    if (station.next_sounds && (ended || nearly_dry(audio) || now >= station.handover_by)) {
        frame_complete();
        receiver_end(&station.now); station.now = station.next; station.next_sounds = false;
        station.next = (struct receiver){.sound = -1, .messages = -1};
        station_pass(audio, now); station_follow(now);           /* the way may have changed again meanwhile */
        return false;
    }
    return ended && !station.next.pid && !station.next_due;
}
static int station_wait(long long now, long long due)       /* how long nothing has to be looked at */
{
    if (due > now + 100 && (station.next_sounds || receiver_filling(&station.now) || receiver_filling(&station.next))) due = now + 100;
    if (station.next_due && due > station.next_due) due = station.next_due;
    if (station.next.pid && !station.next_sounds && due > station.next_until) due = station.next_until;
    return due > now ? (int)(due - now) : 0;
}

static int usage(void)
{
    fputs("usage: flip-music play [--session TOKEN] [--identity INODE:SIZE:MTIME_NS] OFFSET_MS PATH\n"
          "       flip-music live [--session TOKEN] URL\n", stderr);
    return 64;
}

/* The song: opened once, a regular file, the one the library read (WANT: inode, size, mtime; NULL: any), and moved to
 * the descriptor the decoder is told to read. 0, or the exit status, said. */
static int file_open(const char *path, const unsigned long long *want)
{
    int file = open(path, O_RDONLY | O_CLOEXEC | O_NOCTTY | O_NONBLOCK);
    struct stat info;
    if (file < 0 || fstat(file, &info) || !S_ISREG(info.st_mode)) { say("ERROR file unavailable\n"); return 3; }
    if (want && ((unsigned long long)info.st_ino != want[0] || (unsigned long long)info.st_size != want[1] ||
                 (unsigned long long)info.st_mtim.tv_sec * 1000000000ULL + (unsigned long long)info.st_mtim.tv_nsec != want[2])) {
        say("ERROR file changed\n"); return 3;           /* replaced since the library read it: never played */
    }
    if (file != FILE_FD) {
        if (dup3(file, FILE_FD, O_CLOEXEC) < 0) { say("ERROR file unavailable\n"); return 1; }
        close(file);
    }
    if (fcntl(FILE_FD, F_SETFL, 0) < 0) { say("ERROR file unavailable\n"); return 1; }
    return 0;
}

int main(int argc, char **argv)
{
    bool live = argc > 2 && !strcmp(argv[1], "live");
    if (!live && (argc < 4 || strcmp(argv[1], "play"))) return usage();
    const char *token = NULL; bool identity = false; unsigned long long want[3] = {0, 0, 0};
    int at = 2;
    while (at + 2 < argc && !strncmp(argv[at], "--", 2)) {
        if (!strcmp(argv[at], "--session") && audio_session_token_valid(argv[at + 1])) token = argv[at + 1];
        else if (!live && !strcmp(argv[at], "--identity") &&
                 sscanf(argv[at + 1], "%llu:%llu:%llu", &want[0], &want[1], &want[2]) == 3) identity = true;
        else return usage();
        at += 2;
    }
    unsigned long offset = 0; const char *url = NULL;
    signal(SIGPIPE, SIG_IGN);
    if (live) {
        url = argc - at == 1 ? argv[at] : "";
        if (!web_address(url)) return usage();
    } else {
        if (argc - at != 2) return usage();
        char *end; errno = 0;
        offset = strtoul(argv[at], &end, 10);
        if (errno || !argv[at][0] || *end || argv[at][0] == '-' || offset > 86400000UL || argv[at + 1][0] != '/') return usage();
        int failed = file_open(argv[at + 1], identity ? want : NULL);
        if (failed) return failed;
    }

    if (pipe2(wake, O_CLOEXEC | O_NONBLOCK)) { say("ERROR audio unavailable\n"); return 1; }
    struct sigaction action = {.sa_handler = on_signal};
    sigemptyset(&action.sa_mask);
    sigaction(SIGCHLD, &action, NULL); sigaction(SIGTERM, &action, NULL);
    sigaction(SIGINT, &action, NULL); sigaction(SIGHUP, &action, NULL);

    const char *socket_path = getenv("FLIP_AUDIO_SOCK"); if (!socket_path) socket_path = "/run/flip-audio.sock";
    int audio = connect_or_start(socket_path);
    if (audio < 0) { say("ERROR audio unavailable\n"); return 1; }
    char command[128];
    int length = audio_session_format_stream_open(command, sizeof command, token, 48000, 2);
    if (length < 0 || send(audio, command, (size_t)length, MSG_NOSIGNAL) != length) { say("ERROR audio unavailable\n"); return 1; }
    char line[256]; unsigned long long generation = 0;
    if (read_line(audio, line, sizeof line, monotonic_ms() + 5000) < 0) { say("ERROR audio unavailable\n"); return 1; }
    if (!audio_session_parse_ready(line, &generation)) {
        bool alert = !strcmp(line, "ERROR alert in progress") || !strcmp(line, "ERROR alarm");   /* the loudspeaker is theirs */
        bool refused = audio_session_is_refused(line);
        char out[300]; snprintf(out, sizeof out, "%s\n", !strncmp(line, "ERROR ", 6) ? line : "ERROR audio unavailable");
        say(out);
        return alert ? 8 : refused ? 4 : 1;
    }
    if (generation) { char out[64]; snprintf(out, sizeof out, "SESSION %llu\n", generation); say(out); }
    if (terminated) { say("ERROR stopped\n"); return 2; }

    pid_t child = live ? 0 : decoder(audio, (unsigned)offset);
    if (child < 0 || (live && !station_start(url))) { say("ERROR decoder unavailable\n"); return 1; }
    if (!live) close(FILE_FD);
    const char *stall = getenv("FLIP_MUSIC_STALL_MS");
    int check = live ? (stall && atoi(stall) >= STALL_CHECKS ? atoi(stall) : STALL_MS) / STALL_CHECKS : -1, silent = 0;
    long long next_check = monotonic_ms() + check;

    bool played = false, finished = false, decoder_done = false, decoder_ok = false;
    char final[256] = "", buffer[256]; size_t used = 0;
    while (!finished) {
        if (terminated) break;
        if (!decoder_done) {
            int status = 0; long long now = monotonic_ms();
            if (live ? station_round(audio, now) : waitpid(child, &status, WNOHANG) == child) {
                decoder_done = true;
                decoder_ok = live ? station.now.ok : WIFEXITED(status) && WEXITSTATUS(status) == 0;   /* kept: OK below needs it too */
                shutdown(audio, SHUT_WR);      /* all PCM is sent: the daemon plays what it holds, then answers */
            }
        }
        int wait = -1;
        if (live && !decoder_done && monotonic_ms() >= next_check) {
            /* The sound the daemon has not read yet: a receiver that is fed always keeps some there. */
            silent = unread(audio) ? 0 : silent + 1;
            if (silent >= (played ? STALL_CHECKS_HEARD : STALL_CHECKS)) station_give_up();
            next_check = monotonic_ms() + check;
        }
        bool full = station.sent < station.have;       /* the daemon has enough: it says when it takes more */
        if (live && !decoder_done) wait = station_wait(monotonic_ms(), next_check);
        struct pollfd ready[6] = {{audio, POLLIN | (full ? POLLOUT : 0), 0}, {wake[0], POLLIN, 0}, {station.now.messages, POLLIN, 0},
                                  {full || receiver_filling(&station.now) ? -1 : station.now.sound, POLLIN, 0},
                                  {station.next_sounds || receiver_filling(&station.next) ? -1 : station.next.sound, POLLIN, 0},
                                  {decoder_done ? -1 : station.routes, POLLIN, 0}};
        if (poll(ready, 6, wait) < 0 && errno != EINTR) break;
        if (ready[2].revents && !messages_read(&station.now)) { close(station.now.messages); station.now.messages = -1; }
        if (ready[5].revents) {                        /* several come with one change: looked at once, a moment later */
            char change[8192]; while (recv(station.routes, change, sizeof change, 0) > 0 || errno == ENOBUFS || errno == EINTR) {}
            if (!station.given_up) { station.next_due = monotonic_ms() + 300; station.next_failed = 0; }
        }
        if (ready[1].revents) { char drain[16]; while (read(wake[0], drain, sizeof drain) > 0) {} }
        if (!(ready[0].revents & (POLLIN | POLLHUP | POLLERR))) continue;
        ssize_t n = read(audio, buffer + used, sizeof buffer - 1 - used);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) break;                    /* the daemon went away without a result */
        used += (size_t)n; buffer[used] = 0;
        char *newline;
        while ((newline = strchr(buffer, '\n'))) {
            *newline = 0;
            if (!strncmp(buffer, "PLAYING ", 8)) {
                played = true;
                char out[64]; snprintf(out, sizeof out, "PLAYING %lld\n", atoll(buffer + 8)); say(out);
            } else { snprintf(final, sizeof final, "%s", buffer); finished = true; }
            size_t rest = used - (size_t)(newline + 1 - buffer);
            memmove(buffer, newline + 1, rest); used = rest; buffer[used] = 0;
            if (finished) break;
        }
        if (used == sizeof buffer - 1) used = 0;  /* a line longer than any reply: drop it */
    }
    station_end();
    if (!live && !decoder_done) {
        kill(child, SIGKILL);
        int status; while (waitpid(child, &status, 0) < 0 && errno == EINTR) {}
    }
    close(audio);
    if (terminated && !finished) { say("ERROR stopped\n"); return 2; }
    if (!finished) { say("ERROR audio service ended\n"); return 7; }
    if (!strcmp(final, "OK")) {
        /* The daemon played every byte it got. Whether that was the whole song is the decoder's to say. */
        if (!decoder_ok) {
            if (played) { say("ERROR decoder failed\n"); return 5; }
            say("ERROR cannot decode\n"); return 3;
        }
        if (!played && !offset) { say("ERROR cannot decode\n"); return 3; }   /* a seek past the end is the end */
        say("OK\n"); return 0;
    }
    char out[300]; snprintf(out, sizeof out, "%s\n", final);
    if (!strcmp(final, "ERROR playback cancelled") || !strcmp(final, "ERROR pause timeout")) { say(out); return 2; }
    if (!strcmp(final, "ERROR playback failed")) { say(out); return 6; }
    if (!strcmp(final, "ERROR alert in progress")) { say(out); return 8; }
    if (audio_session_is_refused(final)) { say(out); return 4; }
    say("ERROR audio unavailable\n");
    return 1;
}

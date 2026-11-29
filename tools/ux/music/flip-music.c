/* flip-music: play one music file through the single audio owner (flip-audiod), decoded by flip-ffmpeg.
 *
 *   flip-music play [--session TOKEN] [--identity INODE:SIZE:MTIME_NS] OFFSET_MS PATH
 *
 * TOKEN (32 lowercase hex, minted by the caller for this start and never reused) owns the stream: the daemon
 * applies stream-pause / stream-resume / stream-stop only when they carry it (tools/ux/audio-session-ownership,
 * section 4), so a late control for an earlier song can never touch this one. Without it the start is `G:0`.
 * IDENTITY: the file the library read; the opened file must still be it (else exit 3, nothing played).
 *
 * The decoder writes 48 kHz stereo 16-bit PCM straight into the audio daemon's connection (`stream 48000 2`);
 * nothing is copied here and nothing is decoded ahead into RAM or onto a disk. When the daemon pauses the music it
 * stops reading, the connection fills and the decoder blocks: a paused song costs no CPU. This process stays only
 * to report, one line each on standard output:
 *   SESSION <gen>   the daemon's generation of this stream (for correlation)
 *   PLAYING <ms>    the daemon wrote the first buffer at CLOCK_MONOTONIC <ms> (the position clock starts here)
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
 * SIGTERM ends the decoder and exits 2 (the caller also sends stream-stop, so the daemon drops what it holds).
 * The file is opened once and the decoder reads that open file (/proc/self/fd), so a rename or replace between the
 * check and the decode cannot substitute another file.
 *
 * Environment (tests): FLIP_AUDIO_SOCK (default /run/flip-audio.sock), FLIP_FFMPEG (default
 * /usr/local/bin/flip-ffmpeg), FLIP_AUDIO_NATIVE (default flip-audio-native, used once to start the service). */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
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

static pid_t decoder(int audio, unsigned offset_ms)
{
    char seek[32]; snprintf(seek, sizeof seek, "%u.%03u", offset_ms / 1000, offset_ms % 1000);
    pid_t pid = fork();
    if (pid) return pid;
    signal(SIGPIPE, SIG_DFL); signal(SIGTERM, SIG_DFL); signal(SIGINT, SIG_DFL); signal(SIGHUP, SIG_DFL);
    signal(SIGCHLD, SIG_DFL);
    int null = open("/dev/null", O_RDWR | O_CLOEXEC);
    if (null < 0 || dup2(null, 0) < 0 || dup2(audio, 1) < 0 || dup2(null, 2) < 0) _exit(127);
    /* On the phone flip-hookd runs the decoder as the parser's own user, bounded there (ui_hook_parse); these bounds
     * hold the tests' decoder, run directly: address space and a generous CPU ceiling, since a song may be long. */
    struct rlimit memory = {192u << 20, 192u << 20}, cpu = {1800, 1800};
#ifndef FLIP_MUSIC_HOST_TEST
    if (setrlimit(RLIMIT_AS, &memory)) _exit(127);
#else
    (void)memory;      /* host tests run the ARM decoder under qemu-user, which reserves the guest's 4 GiB */
#endif
    if (setrlimit(RLIMIT_CPU, &cpu)) _exit(127);
    const char *argv[32]; unsigned n = 0;
    argv[n++] = "flip-ffmpeg"; argv[n++] = "-nostdin"; argv[n++] = "-hide_banner"; argv[n++] = "-v"; argv[n++] = "error";
    argv[n++] = "-threads"; argv[n++] = "1"; argv[n++] = "-protocol_whitelist"; argv[n++] = "fd";
    argv[n++] = "-max_alloc"; argv[n++] = "33554432";
    if (offset_ms) { argv[n++] = "-ss"; argv[n++] = seek; }
    argv[n++] = "-fd"; argv[n++] = "3"; argv[n++] = "-i"; argv[n++] = "fd:";
    argv[n++] = "-map"; argv[n++] = "0:a:0"; argv[n++] = "-vn"; argv[n++] = "-sn"; argv[n++] = "-dn";
    argv[n++] = "-ac"; argv[n++] = "2"; argv[n++] = "-ar"; argv[n++] = "48000";
    /* The build has no s16le muxer; rawvideo writes the packets of the one PCM stream as they are. */
    argv[n++] = "-c:a"; argv[n++] = "pcm_s16le"; argv[n++] = "-f"; argv[n++] = "rawvideo"; argv[n++] = "pipe:1";
    argv[n] = NULL;
    ui_hook_parse((char *const *)argv, FILE_FD, null);
    _exit(127);
}

static int usage(void)
{
    fputs("usage: flip-music play [--session TOKEN] [--identity INODE:SIZE:MTIME_NS] OFFSET_MS PATH\n", stderr);
    return 64;
}

int main(int argc, char **argv)
{
    if (argc < 4 || strcmp(argv[1], "play")) return usage();
    const char *token = NULL; bool identity = false; unsigned long long want[3] = {0, 0, 0};
    int at = 2;
    while (at + 2 < argc && !strncmp(argv[at], "--", 2)) {
        if (!strcmp(argv[at], "--session") && audio_session_token_valid(argv[at + 1])) token = argv[at + 1];
        else if (!strcmp(argv[at], "--identity") &&
                 sscanf(argv[at + 1], "%llu:%llu:%llu", &want[0], &want[1], &want[2]) == 3) identity = true;
        else return usage();
        at += 2;
    }
    if (argc - at != 2) return usage();
    char *end; errno = 0;
    unsigned long offset = strtoul(argv[at], &end, 10);
    if (errno || !argv[at][0] || *end || argv[at][0] == '-' || offset > 86400000UL) return usage();
    const char *path = argv[at + 1];
    if (path[0] != '/') return usage();

    signal(SIGPIPE, SIG_IGN);
    /* The file: opened once, a regular file, and moved to the descriptor the decoder is told to read. */
    int file = open(path, O_RDONLY | O_CLOEXEC | O_NOCTTY | O_NONBLOCK);
    struct stat info;
    if (file < 0 || fstat(file, &info) || !S_ISREG(info.st_mode)) { say("ERROR file unavailable\n"); return 3; }
    if (identity && ((unsigned long long)info.st_ino != want[0] || (unsigned long long)info.st_size != want[1] ||
                     (unsigned long long)info.st_mtim.tv_sec * 1000000000ULL + (unsigned long long)info.st_mtim.tv_nsec != want[2])) {
        say("ERROR file changed\n"); return 3;           /* replaced since the library read it: never played */
    }
    if (file != FILE_FD) {
        if (dup3(file, FILE_FD, O_CLOEXEC) < 0) { say("ERROR file unavailable\n"); return 1; }
        close(file);
    }
    if (fcntl(FILE_FD, F_SETFL, 0) < 0) { say("ERROR file unavailable\n"); return 1; }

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

    pid_t child = decoder(audio, (unsigned)offset);
    if (child < 0) { say("ERROR decoder unavailable\n"); return 1; }
    close(FILE_FD);

    bool played = false, finished = false, decoder_done = false, decoder_ok = false;
    char final[256] = "", buffer[256]; size_t used = 0;
    while (!finished) {
        if (terminated) break;
        if (!decoder_done) {
            int status; pid_t gone = waitpid(child, &status, WNOHANG);
            if (gone == child) {
                decoder_done = true;
                decoder_ok = WIFEXITED(status) && WEXITSTATUS(status) == 0;   /* kept: OK below needs it too */
                shutdown(audio, SHUT_WR);      /* all PCM is sent: the daemon plays what it holds, then answers */
            }
        }
        struct pollfd ready[2] = {{audio, POLLIN, 0}, {wake[0], POLLIN, 0}};
        if (poll(ready, 2, -1) < 0 && errno != EINTR) break;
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
    if (!decoder_done) {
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

/* Test fixture for board items 46/48 (never shipped). Links the private flip-ui objects; every audio control the GUI
 * sends goes to a reply proxy (the session test, FLIP_AUDIO_SOCK) that forwards it to the real test daemon and can delay,
 * split, withhold or replace the reply. flip-audio-native children talk to the daemon directly (Q46_REAL_SOCK).
 *   viewer   the released checks: unreachable socket, acknowledged pause/resume, inline replacement, alert popup
 *   async    slow, split, silent and malformed replies; destruction, replacement, a call and an alert before the
 *            reply; repeated keys; Pause while starting; key and loop latency under a 500 ms acknowledgement
 * Prints "LATENCY <name> <microseconds>" lines (key: handled and redrawn; loop pass: one poll, job and LVGL pass);
 * any failed CHECK exits 3. */
#define _GNU_SOURCE
#include "flipui.h"
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

void __real_shell_toast(const char *msg);
void __real_job_run_argv(const char *const argv[], job_cb cb, void *user, bool finish_on_home);
void __real_job_run_argv_progress(const char *const argv[], job_cb cb, job_cb progress, void *user, bool finish_on_home);
void __real_job_cancel_user(void *user);

static char last_toast[128];
static int toasts;
static long long now_us(void);
static const char *sk(void);
void __wrap_shell_toast(const char *msg)
{
    snprintf(last_toast, sizeof last_toast, "%s", msg ? msg : ""); toasts++;
    fprintf(stderr, "toast %lld %s (softkey %s)\n", now_us() / 1000, last_toast, sk());
    __real_shell_toast(msg);
}

static long long now_us(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1000000LL + t.tv_nsec / 1000; }
static const char *sk(void) { page_t *p = page_top(); return p && p->sk_mid ? p->sk_mid : ""; }
#define CHECK(cond) do { if (!(cond)) { fprintf(stderr, "CHECK failed line %d: %s (softkey=%s toast=%s)\n", __LINE__, #cond, sk(), last_toast); exit(3); } } while (0)

/* flip-audio-native children: the real Python client against the real daemon, read without blocking */
struct child_slot { bool active; pid_t pid; int fd; char out[2048]; size_t len; job_cb cb, progress; void *user; };
static struct child_slot slots[8];
static void spawn_native(const char *const argv[], job_cb cb, job_cb progress, void *user)
{
    int idx = -1;
    for (int i = 0; i < 8; i++) if (!slots[i].active) { idx = i; break; }
    CHECK(idx >= 0);
    int p[2]; CHECK(pipe2(p, O_CLOEXEC) == 0);
    const char *eargv[16] = {"python3", "-B", getenv("Q46_CLIENT_BIN")};
    unsigned n = 3;
    for (unsigned i = 1; argv[i] && n < 15; i++) eargv[n++] = argv[i];
    eargv[n] = NULL;
    pid_t pid = fork(); CHECK(pid >= 0);
    if (!pid) {
        dup2(p[1], 1); dup2(p[1], 2); close(p[0]); close(p[1]); setsid();
        setenv("FLIP_AUDIO_SOCK", getenv("Q46_REAL_SOCK"), 1);
        execvp("python3", (char *const *)eargv); _exit(127);
    }
    close(p[1]); fcntl(p[0], F_SETFL, O_NONBLOCK);
    slots[idx] = (struct child_slot){.active = true, .pid = pid, .fd = p[0], .cb = cb, .progress = progress, .user = user};
}
static void poll_native(void)
{
    for (int i = 0; i < 8; i++) {
        struct child_slot *s = &slots[i]; if (!s->active) continue;
        char buf[512]; size_t before = s->len; ssize_t n;
        while ((n = read(s->fd, buf, sizeof buf)) > 0) {
            size_t room = sizeof s->out - 1 - s->len, cp = (size_t)n < room ? (size_t)n : room;
            memcpy(s->out + s->len, buf, cp); s->len += cp; s->out[s->len] = 0;
        }
        if (s->progress && s->len != before) s->progress(0, s->out, s->user);
        if (!s->active) continue;
        if (n == 0) {
            int st = 0; waitpid(s->pid, &st, 0); close(s->fd);
            job_cb cb = s->cb; void *u = s->user; char out[2048]; memcpy(out, s->out, sizeof out);
            memset(s, 0, sizeof *s);
            if (cb) cb(WIFEXITED(st) ? WEXITSTATUS(st) : 1, out, u);
        }
    }
}
void __wrap_job_cancel_user(void *user)
{
    for (int i = 0; i < 8; i++) {
        struct child_slot *s = &slots[i]; if (!s->active || s->user != user) continue;
        kill(-s->pid, SIGKILL); kill(s->pid, SIGKILL); waitpid(s->pid, NULL, 0); close(s->fd);
        job_cb cb = s->cb; char out[2048]; memcpy(out, s->out, sizeof out); memset(s, 0, sizeof *s);
        if (cb) cb(130, out, user);
    }
    __real_job_cancel_user(user);
}
void __wrap_job_run_argv(const char *const argv[], job_cb cb, void *user, bool finish_on_home)
{
    if (!strcmp(argv[0], "flip-audio-native")) { spawn_native(argv, cb, NULL, user); return; }
    if (!strcmp(argv[0], "flip-media") && argv[1] && !strcmp(argv[1], "prepare")) {
        char row[768]; snprintf(row, sizeof row, "audio/wav\t\t%s\t6000\t\t\n", getenv("Q46_WAV"));
        if (cb) cb(0, row, user);
        return;
    }
    if (!strcmp(argv[0], "flip-alert") && argv[1] && !strcmp(argv[1], "snapshot-ui")) {
        const char *snap = getenv("Q46_FIRE_ALERT")
            ? "1\n0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\tdefault\tEmergency alert\t12:00\t1\tTest warning\n" : "0\n";
        if (cb) cb(0, snap, user);
        return;
    }
    if (!strcmp(argv[0], "flip-alert")) { if (cb) cb(0, "", user); return; }
    __real_job_run_argv(argv, cb, user, finish_on_home);
}
void __wrap_job_run_argv_progress(const char *const argv[], job_cb cb, job_cb progress, void *user, bool finish_on_home)
{
    if (!strcmp(argv[0], "flip-audio-native")) { spawn_native(argv, cb, progress, user); return; }
    __real_job_run_argv_progress(argv, cb, progress, user, finish_on_home);
}

/* The loop as main.c runs it, without the idle wait; the longest pass is the worst key/screen delay meanwhile. */
static long long worst_pass;
static void pump(unsigned ms)
{
    long long end = now_us() + ms * 1000LL;
    do {
        long long t = now_us();
        plat_poll(0); poll_native(); lv_timer_handler();
        long long d = now_us() - t; if (d > worst_pass) worst_pass = d;
        usleep(2000);
    } while (now_us() < end);
}
static bool pump_until(bool (*done)(void), unsigned ms)
{
    long long end = now_us() + ms * 1000LL;
    while (!done() && now_us() < end) pump(1);
    return done();
}
static long long press(int code)              /* key handled and the screen redrawn: key-to-screen */
{
    long long t = now_us();
    shell_key(code, 1); shell_key(code, 0); lv_refr_now(NULL);
    return now_us() - t;
}
static void mode(const char *text)
{
    FILE *f = fopen(getenv("Q46_PROXY_MODE"), "w"); CHECK(f); fputs(text, f); fclose(f);
}
static int requests(const char *suffix)       /* control lines the proxy received that end in " <suffix>" */
{
    FILE *f = fopen(getenv("Q46_PROXY_LOG"), "r"); if (!f) return 0;
    char line[700]; int n = 0; size_t want = strlen(suffix);
    while (fgets(line, sizeof line, f)) {
        line[strcspn(line, "\n")] = 0; size_t len = strlen(line);
        if (len > want && line[len - want - 1] == ' ' && !strcmp(line + len - want, suffix)) n++;
    }
    fclose(f); return n;
}
static void daemon_cmd(const char *cmd, char *out, size_t size)
{
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0); CHECK(fd >= 0);
    struct sockaddr_un a = {.sun_family = AF_UNIX}; snprintf(a.sun_path, sizeof a.sun_path, "%s", getenv("Q46_REAL_SOCK"));
    CHECK(!connect(fd, (struct sockaddr *)&a, sizeof a));
    CHECK(write(fd, cmd, strlen(cmd)) == (ssize_t)strlen(cmd)); shutdown(fd, SHUT_WR);
    size_t used = 0; ssize_t n;
    while (used + 1 < size && (n = read(fd, out + used, size - 1 - used)) > 0) used += (size_t)n;
    out[used] = 0; close(fd);
}
static bool status_has(const char *text) { char s[256]; daemon_cmd("status\n", s, sizeof s); return strstr(s, text) != NULL; }
static bool is_play(void) { return !strcmp(sk(), "Play"); }
static bool is_pause(void) { return !strcmp(sk(), "Pause"); }
static bool is_resume(void) { return !strcmp(sk(), "Resume"); }
static int toasts_seen;
static bool toasted(void) { return toasts > toasts_seen; }
static bool playing_reported(void)
{
    for (int i = 0; i < 8; i++) if (slots[i].active && strstr(slots[i].out, "PLAYING ")) return true;
    return false;
}
static int inline_state;
static bool inline_playing(void) { return inline_state == 2; }
static void inline_cb(void *u, int st, unsigned el, unsigned dur) { (void)u; (void)el; (void)dur; inline_state = st; }

static void open_viewer(void)
{
    media_view(getenv("Q46_WAV"), "Voice note"); pump(30);
    CHECK(is_play());
}
static void open_playing(void)
{
    mode("pass");
    open_viewer();
    press(K_OK);
    CHECK(pump_until(playing_reported, 3000));
    CHECK(pump_until(is_pause, 500));
    CHECK(status_has("paused=0 generation="));
}
static bool daemon_idle(void) { return status_has("generation=0"); }
static void leave_viewer(void)
{
    mode("pass");
    page_pop();
    CHECK(pump_until(daemon_idle, 2000));
}

static void scenario_viewer(void)
{
    open_playing();
    /* An unreachable daemon never flips Pause to Resume. */
    const char *proxy = strdup(getenv("FLIP_AUDIO_SOCK"));
    last_toast[0] = 0;
    setenv("FLIP_AUDIO_SOCK", "/nonexistent/q46-unreachable-sock", 1);
    press(K_OK); pump(40);
    CHECK(is_pause());
    CHECK(!strcmp(last_toast, "Audio unavailable"));
    /* Acknowledged pause and resume. */
    setenv("FLIP_AUDIO_SOCK", proxy, 1);
    press(K_OK); CHECK(pump_until(is_resume, 1000));
    press(K_OK); CHECK(pump_until(is_pause, 1000));
    /* Inline clip replaces the viewer; the viewer's Back sends a stale stop that leaves the inline clip playing. */
    media_inline_toggle(getenv("Q46_WAV"), inline_cb, NULL);
    CHECK(pump_until(inline_playing, 3000));
    page_pop(); pump(60);
    CHECK(inline_state == 2);
    media_inline_stop(); pump(60);
    CHECK(inline_state == 0);
    /* The emergency alert popup starts and stops its own alert session. */
    setenv("Q46_FIRE_ALERT", "1", 1);
    alerts_refresh(); alerts_tick(); pump(200);
    CHECK(alerts_foreground());
    press(K_OK); pump(80);
    CHECK(!alerts_foreground());
}

static void scenario_async(void)
{
    char s[256];
    /* Baseline: an immediate acknowledgement. */
    open_playing();
    long long base_pause = press(K_OK);
    CHECK(pump_until(is_resume, 1000));
    CHECK(status_has("paused=1"));
    long long base_resume = press(K_OK);
    CHECK(pump_until(is_pause, 1000));
    printf("LATENCY key_pause_immediate_ack %lld\nLATENCY key_resume_immediate_ack %lld\n", base_pause, base_resume);

    /* Slow: 500 ms acknowledgement. The key returns at once, the screen waits for the answer, five more presses
     * meanwhile are taken without a second request, and no loop pass blocks. */
    mode("delay 500");
    int pauses = requests("pause");
    worst_pass = 0;
    long long sent = now_us();
    long long slow = press(K_OK);
    printf("LATENCY key_pause_500ms_ack %lld\n", slow); fflush(stdout);
    CHECK(is_pause());
    long long repeat = 0;
    for (int i = 0; i < 5; i++) { pump(20); long long r = press(K_OK); if (r > repeat) repeat = r; CHECK(is_pause()); }
    CHECK(pump_until(is_resume, 2000));
    long long acknowledged = now_us() - sent;
    CHECK(requests("pause") == pauses + 1);
    CHECK(status_has("paused=1"));
    printf("LATENCY key_repeat_while_pending %lld\nLATENCY loop_pass_worst_while_pending %lld\n"
           "LATENCY screen_after_500ms_ack %lld\n", repeat, worst_pass, acknowledged);
    CHECK(slow < 50000 && repeat < 50000 && worst_pass < 50000);
    CHECK(acknowledged >= 450000);
    int resumes = requests("resume");
    press(K_OK); press(K_OK); press(K_OK);
    CHECK(is_resume());
    CHECK(pump_until(is_pause, 2000));
    CHECK(requests("resume") == resumes + 1);
    CHECK(status_has("paused=0"));

    /* Split: the first byte alone is no answer. */
    mode("split 250");
    press(K_OK); pump(120);
    CHECK(is_pause());
    CHECK(pump_until(is_resume, 2000));
    mode("pass");
    press(K_OK); CHECK(pump_until(is_pause, 1000));

    /* Silent: nothing changes until the bound, then the failure is reported and the screen stays truthful. */
    mode("silent");
    toasts_seen = toasts; pauses = requests("pause");
    sent = now_us(); worst_pass = 0;
    long long silent = press(K_OK);
    pump(1000);
    CHECK(is_pause() && !toasted());
    press(K_OK);
    CHECK(requests("pause") == pauses + 1);
    CHECK(pump_until(toasted, 3000));
    long long gave_up = now_us() - sent;
    CHECK(!strcmp(last_toast, "Audio unavailable") && is_pause());
    CHECK(status_has("paused=0"));
    printf("LATENCY key_pause_silent_daemon %lld\nLATENCY loop_pass_worst_while_silent %lld\nLATENCY silent_reported_after %lld\n",
           silent, worst_pass, gave_up);
    CHECK(silent < 50000 && worst_pass < 50000 && gave_up >= 2400000);
    mode("pass");
    press(K_OK); CHECK(pump_until(is_resume, 1000));
    press(K_OK); CHECK(pump_until(is_pause, 1000));

    /* Malformed answers are failures, never acknowledgements. */
    const char *bad[] = {"reply OKAY\\n", "reply OK\\nOK\\n", "reply OK", "reply SKIPPED stale"};
    for (unsigned i = 0; i < sizeof bad / sizeof *bad; i++) {
        mode(bad[i]); toasts_seen = toasts;
        press(K_OK);
        CHECK(pump_until(toasted, 1000));
        CHECK(is_pause() && !strcmp(last_toast, "Audio unavailable"));
    }
    CHECK(status_has("paused=0"));

    /* A call's ring-stop (plat_audio_control) never waits either. */
    mode("silent");
    long long t = now_us(); bool queued = plat_audio_control("ring-stop\n"); long long ring_stop = now_us() - t;
    printf("LATENCY ring_stop_silent_daemon %lld\n", ring_stop);
    CHECK(queued && ring_stop < 50000);

    /* Destroyed before the answer: Back leaves, the late answer touches nothing. */
    mode("delay 500"); toasts_seen = toasts;
    press(K_OK);
    page_pop(); pump(900);
    CHECK(strcmp(sk(), "Resume") && strcmp(sk(), "Pause"));
    CHECK(!toasted());
    CHECK(status_has("generation=0"));

    /* Ended and started again before the answer: the old session's late answer never moves the new one. */
    open_playing();
    mode("delay 500");
    press(K_OK);
    daemon_cmd("media-stop\n", s, sizeof s); CHECK(!strcmp(s, "OK\n"));
    CHECK(pump_until(is_play, 2000));
    press(K_OK);
    CHECK(is_pause());
    pump(900);
    CHECK(is_pause() && status_has("paused=0") && !status_has("generation=0"));
    leave_viewer();

    /* Replaced before the answer: an inline clip takes over; the viewer shows it stopped, never Resume. */
    open_playing();
    mode("delay 500"); toasts_seen = toasts;
    press(K_OK);
    media_inline_toggle(getenv("Q46_WAV"), inline_cb, NULL);
    CHECK(is_play());
    CHECK(pump_until(inline_playing, 3000));
    pump(700);
    CHECK(is_play() && !toasted() && inline_state == 2);
    CHECK(status_has("paused=0"));
    media_inline_stop(); pump(700);
    leave_viewer();

    /* A call begins before the answer: the interrupt stops the viewer and the late answer is dropped. */
    open_playing();
    mode("delay 500"); toasts_seen = toasts;
    press(K_OK);
    daemon_cmd("call receiver\n", s, sizeof s); CHECK(!strcmp(s, "OK\n"));
    media_interrupt();
    CHECK(is_play());
    pump(800);
    CHECK(is_play() && !toasted());
    CHECK(status_has("call=1") && status_has("generation=0"));
    daemon_cmd("idle\n", s, sizeof s); CHECK(!strcmp(s, "OK\n"));
    leave_viewer();

    /* An alert begins before the answer: its popup covers the viewer, the alert keeps the loudspeaker, and its
     * dismissal (a delayed alert-stop) returns at once. */
    open_playing();
    mode("delay 500"); toasts_seen = toasts;
    press(K_OK);
    setenv("Q46_FIRE_ALERT", "1", 1);
    alerts_refresh(); alerts_tick();
    CHECK(alerts_foreground());
    pump(900);
    CHECK(alerts_foreground() && !toasted());
    CHECK(status_has("paused=0") && !status_has("generation=0"));
    long long dismiss = press(K_OK);
    printf("LATENCY key_alert_dismiss_500ms_ack %lld\n", dismiss);
    CHECK(dismiss < 50000);
    CHECK(!alerts_foreground());
    CHECK(is_play());
    pump(900);
    CHECK(status_has("generation=0"));
    unsetenv("Q46_FIRE_ALERT");
    leave_viewer();

    /* Pause pressed while it is still starting: sent once it plays, shown once acknowledged. */
    mode("pass");
    open_viewer();
    press(K_OK); press(K_OK);
    CHECK(is_pause());
    CHECK(pump_until(is_resume, 4000));
    CHECK(status_has("paused=1"));
    leave_viewer();
}

int main(int argc, char **argv)
{
    plat_init(); shell_init(); apps_start(); shell_key(K_LID, 0); pump(30);
    if (argc == 2 && !strcmp(argv[1], "viewer")) scenario_viewer();
    else if (argc == 2 && !strcmp(argv[1], "async")) scenario_async();
    else { fputs("usage: ui_controls_fixture viewer|async\n", stderr); return 2; }
    pump(100);
    fflush(stdout);
    return 0;
}

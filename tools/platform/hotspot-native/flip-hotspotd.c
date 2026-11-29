/* flip-hotspotd: the Wi-Fi hotspot's resident supervisor (native).
 *
 * Started by `flip-hotspot start` (tools/platform/hotspot/flip_hotspot.py) and alive exactly as long as the
 * hotspot: nothing runs while it is off. It owns hostapd and dnsmasq (its children, killed with it through
 * PR_SET_PDEATHSIG) and runs the tool's one-shot steps (`flip-hotspot stage STEP`) for everything that changes
 * the machine. The tool journals every change before making it, so the teardown step replays whatever any step,
 * or a crash of this process, left behind. Each step runs in its own process group, recorded in the run directory
 * before it can start anything (step_record); a group this process can no longer end (it was SIGKILLed) is ended
 * by the next recover (LinuxSystem.reclaim_steps) before anything is undone.
 *
 * Wakes only for: signalfd (TERM/INT stop, HUP settings changed, CHLD), hostapd's control socket (stations,
 * access point disabled), inotify (the upstream data context's state file; hostapd's control directory while it
 * starts), the pipe of a running step, and one timerfd armed at the nearest deadline (auto-off, no upstream,
 * the 24 h entitlement re-check, and the bounds of a start, a step and a child's exit). The timer clock is
 * CLOCK_BOOTTIME_ALARM where allowed, so a deadline wakes a suspended phone as stock's WakeupMessage does;
 * CLOCK_BOOTTIME otherwise. Memory is fixed: no allocation after start.
 *
 *     flip-hotspotd [--report-fd N]      N receives one line: "ok" once on, else the reason (after teardown)
 * Environment: FLIP_HOTSPOT_RUN (/run/flip-hotspot), FLIP_HOTSPOT_HELPER (/usr/local/sbin/flip-hotspot),
 * FLIP_HOTSPOT_POWER (/sys/power: wake_lock while a transition runs). hostapd and dnsmasq are found on PATH.
 */
#define _GNU_SOURCE
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/epoll.h>
#include <sys/file.h>
#include <sys/inotify.h>
#include <sys/prctl.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/timerfd.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#ifndef TIME_SCALE                   /* host tests of the bounds build with a divisor; the product with 1 */
#define TIME_SCALE 1
#endif
#define MAX_STATIONS 32              /* hostapd allows at most 10 (max_num_sta); more are ignored, never stored */
#define OUTPUT_MAX 4096              /* one step's whole output */
#define MAX_ARGS 40
#define STOP_GRACE_MS (3000 / TIME_SCALE)    /* TERM, then KILL */
#define KILL_WAIT_MS (2000 / TIME_SCALE)     /* after KILL: stop waiting (an unkillable child is not waited on) */
#define READY_MS (10000 / TIME_SCALE)        /* hostapd: control socket up and the access point enabled */
#define LOCK_TRIES 50                         /* x 10 ms: a status probe holds supervisor.lock for microseconds */
#define REQUEST_MS 1000                      /* one control request (only while hostapd starts) */

enum phase { STARTING, ON, ENDING };
enum step { NONE, PREPARE, SERVICES, ACTIVATE, UPSTREAM, RECHECK, RECONFIGURE, TEARDOWN };
static const char *const step_name[] = {"", "prepare", "services", "activate", "upstream", "recheck",
                                        "reconfigure", "teardown"};
/* Hang guards, far above the steps' own command timeouts (flip-data up 160 s, flip-wifi up 90 s, ...). */
static const long long step_bound_ms[] = {0, 600000, 30000, 60000, 60000, 60000, 30000, 600000};

struct child { pid_t pid; bool stopping, killed; long long kill_at; };

static struct {
	enum phase phase;
	bool was_on, done, reported;
	const char *reason;
	char run[PATH_MAX], helper_path[PATH_MAX], power[PATH_MAX];
	char ctrl[sizeof(((struct sockaddr_un *)0)->sun_path)], conf[PATH_MAX], upstream_state[PATH_MAX];
	char args[OUTPUT_MAX]; char *argv[MAX_ARGS + 1];
	long long auto_off_ms, recheck_ms, no_upstream_ms;
	long long auto_off_at, recheck_at, no_upstream_at, ready_at, armed;     /* 0 = not armed */
	bool ready, restarting, upstream, pending_upstream, pending_recheck, pending_reconfigure, wake_held;
	char stations[MAX_STATIONS][18]; int nstations;
	struct child hostapd, dnsmasq, helper;
	enum step step; int out_fd; size_t out_len; bool out_eof, out_overflow, helper_timed_out; long long step_at;
	char out[OUTPUT_MAX];
	int report_fd, ep, sfd, tfd, ifd, mon, ctl, ctrl_wd, up_wd;
	bool up_dir;
} S = {.report_fd = -1, .out_fd = -1, .mon = -1, .ctl = -1, .ctrl_wd = -1, .up_wd = -1};

static void note(const char *what, const char *detail)
{
	fprintf(stderr, "flip-hotspotd: %s%s%s\n", what, detail ? " " : "", detail ? detail : "");
}

static long long now_ms(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_BOOTTIME, &ts);
	return ts.tv_sec * 1000LL + ts.tv_nsec / 1000000;
}

static bool join(char *out, size_t size, const char *a, const char *b)
{
	int n = snprintf(out, size, "%s/%s", a, b);
	return n > 0 && (size_t)n < size;
}

/* run-directory files: written whole and renamed in, never through a link */
static bool put_file(const char *name, const char *text)
{
	char path[PATH_MAX], temporary[PATH_MAX], hidden[NAME_MAX];
	snprintf(hidden, sizeof hidden, ".%s.new", name);
	if (!join(path, sizeof path, S.run, name) || !join(temporary, sizeof temporary, S.run, hidden)) return false;
	int fd = open(temporary, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0600);
	if (fd < 0) return false;
	size_t size = strlen(text);
	bool ok = write(fd, text, size) == (ssize_t)size;
	if (close(fd)) ok = false;
	if (!ok || rename(temporary, path)) { unlink(temporary); return false; }
	return true;
}

static void drop_file(const char *name)
{
	char path[PATH_MAX];
	if (join(path, sizeof path, S.run, name)) unlink(path);
}

static void report(const char *word)
{
	if (S.reported || S.report_fd < 0) { S.reported = true; return; }
	char line[64];
	int n = snprintf(line, sizeof line, "%s\n", word);
	(void)!write(S.report_fd, line, (size_t)n);
	close(S.report_fd);
	S.report_fd = -1;
	S.reported = true;
}

/* A kernel wake lock while a transition runs (a step, a child stopping, hostapd starting): opportunistic suspend
 * must not freeze a teardown half way. Never held while the hotspot is simply on. */
static void wake(bool hold)
{
	if (hold == S.wake_held) return;
	char path[PATH_MAX];
	if (!join(path, sizeof path, S.power, hold ? "wake_lock" : "wake_unlock")) return;
	int fd = open(path, O_WRONLY | O_APPEND | O_CLOEXEC | O_NOFOLLOW);
	if (fd >= 0) {
		(void)!write(fd, "flip-hotspotd", 13);
		close(fd);
	}
	S.wake_held = hold;
}

static void watch_fd(int fd, bool on)
{
	struct epoll_event event = {.events = EPOLLIN | EPOLLWAKEUP, .data.fd = fd};
	epoll_ctl(S.ep, on ? EPOLL_CTL_ADD : EPOLL_CTL_DEL, fd, &event);
}

/* ------------------------------------------------------------------------------------------- children */
/* A run-directory file holding one number, or removed (0). */
static bool number_file(const char *file, long value)
{
	if (!value) { drop_file(file); return true; }
	char text[24];
	snprintf(text, sizeof text, "%ld\n", value);
	return put_file(file, text);
}

/* "step-<group>.sid": a step's process group and the session it is in. Written by the step itself before exec,
 * so no command of it can exist unrecorded; dropped when the step ends by itself. Kept when it was stopped or
 * killed, and when this process dies with it: the next recover ends whatever of the group is still running. */
static bool step_record(pid_t group, pid_t session)
{
	char file[40];
	snprintf(file, sizeof file, "step-%d.sid", (int)group);
	return number_file(file, session);
}

static pid_t start_child(char *const argv[], bool search, int out)
{
	pid_t parent = getpid(), pid = fork();
	if (pid != 0) return pid;
	sigset_t none;
	sigemptyset(&none);
	sigprocmask(SIG_SETMASK, &none, NULL);
	signal(SIGPIPE, SIG_DFL);
	if (prctl(PR_SET_PDEATHSIG, SIGTERM) || getppid() != parent) _exit(127);    /* never outlive the owner */
	/* a step: its own group (a bound or a stop ends its commands too), recorded before anything runs in it */
	if (out >= 0 && (setpgid(0, 0) || !step_record(getpid(), getsid(0)))) _exit(127);
	int null = open("/dev/null", O_RDWR | O_CLOEXEC);
	if (null < 0 || dup2(null, 0) < 0 || dup2(out >= 0 ? out : null, 1) < 0) _exit(127);
	if (search) execvp(argv[0], argv);
	else execv(argv[0], argv);
	_exit(127);
}

static pid_t spawn(char *const argv[], bool search, int out)
{
	pid_t pid = start_child(argv, search, out);
	if (pid > 0 && out >= 0) setpgid(pid, pid);   /* both sides: the group exists before any kill(-pid) */
	return pid;
}

static void stop_child(struct child *c)
{
	if (!c->pid || c->stopping) return;
	kill(c == &S.helper ? -c->pid : c->pid, SIGTERM);
	c->stopping = true;
	c->kill_at = now_ms() + STOP_GRACE_MS;
}

static void pidfile(const char *name, pid_t pid)
{
	char file[32];
	snprintf(file, sizeof file, "%s.pid", name);
	number_file(file, pid);
}

/* ------------------------------------------------------------------------------------------- stations */
static bool valid_mac(const char *text)
{
	for (int i = 0; i < 17; i++)
		if (i % 3 == 2 ? text[i] != ':' : !isxdigit((unsigned char)text[i])) return false;
	return true;
}

static void write_devices(void)
{
	char text[MAX_STATIONS * 18 + 1] = "";
	size_t used = 0;
	for (int i = 0; i < S.nstations; i++) used += (size_t)sprintf(text + used, "%s\n", S.stations[i]);
	put_file("devices", text);
}

static void arm_auto_off(void)
{
	S.auto_off_at = S.phase == ON && !S.nstations && S.auto_off_ms > 0 ? now_ms() + S.auto_off_ms : 0;
}

/* Only real changes count: a repeated join or a leave of an unknown device moves nothing (stock drops
 * duplicate events); the deadline starts again only when the last device leaves. */
static void station(const char *mac, bool joined)
{
	char lower[18];
	for (int i = 0; i < 17; i++) lower[i] = (char)tolower((unsigned char)mac[i]);
	lower[17] = 0;
	int at = 0;
	while (at < S.nstations && strcmp(S.stations[at], lower) < 0) at++;
	bool known = at < S.nstations && !strcmp(S.stations[at], lower);
	if (joined) {
		if (known || S.nstations == MAX_STATIONS) return;
		memmove(S.stations[at + 1], S.stations[at], (size_t)(S.nstations - at) * sizeof S.stations[0]);
		memcpy(S.stations[at], lower, sizeof lower);
		S.nstations++;
		S.auto_off_at = 0;
	} else {
		if (!known) return;
		memmove(S.stations[at], S.stations[at + 1], (size_t)(S.nstations - at - 1) * sizeof S.stations[0]);
		S.nstations--;
		arm_auto_off();
	}
	write_devices();
}

/* ------------------------------------------------------------------------------------------- the end */
static void unwatch_ctrl(void)
{
	if (S.ctrl_wd >= 0) inotify_rm_watch(S.ifd, S.ctrl_wd);
	S.ctrl_wd = -1;
}

static void close_hostapd_sockets(void)
{
	if (S.mon >= 0) { watch_fd(S.mon, false); close(S.mon); drop_file("mon"); }
	if (S.ctl >= 0) { close(S.ctl); drop_file("ctl"); }
	S.mon = S.ctl = -1;
	S.ready = false;
}

static void begin_step(enum step step);

static void maybe_teardown(void)          /* once: never again after it (S.done) */
{
	if (S.phase != ENDING || S.done || S.step != NONE || S.hostapd.pid || S.dnsmasq.pid) return;
	begin_step(TEARDOWN);
}

/* Everything stops; forwarding, addresses, radio and contexts are the teardown step's (journal replay). */
static void end(const char *reason)
{
	if (S.phase == ENDING) return;
	note("ending:", reason);
	S.was_on = S.phase == ON;
	S.phase = ENDING;
	S.reason = reason;
	S.auto_off_at = S.recheck_at = S.no_upstream_at = S.ready_at = 0;
	S.pending_upstream = S.pending_recheck = S.pending_reconfigure = false;
	close_hostapd_sockets();
	unwatch_ctrl();
	if (S.up_wd >= 0) inotify_rm_watch(S.ifd, S.up_wd);
	S.up_wd = -1;
	if (S.step != NONE) stop_child(&S.helper);
	stop_child(&S.hostapd);
	stop_child(&S.dnsmasq);
	maybe_teardown();
}

static void finish(void)
{
	if (S.was_on) {
		char line[48];
		snprintf(line, sizeof line, "%s\n", S.reason);
		put_file("last-reason", line);
	}
	report(S.reason);
	S.done = true;
}

/* ------------------------------------------------------------------------------------------- hostapd */
static int unix_socket(const char *local)
{
	char path[PATH_MAX];
	struct sockaddr_un own = {.sun_family = AF_UNIX}, peer = {.sun_family = AF_UNIX};
	if (!join(path, sizeof path, S.run, local) || strlen(path) >= sizeof own.sun_path) return -1;
	strcpy(own.sun_path, path);
	strcpy(peer.sun_path, S.ctrl);
	int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
	if (fd < 0) return -1;
	unlink(path);
	if (bind(fd, (struct sockaddr *)&own, sizeof own) || connect(fd, (struct sockaddr *)&peer, sizeof peer)) {
		close(fd);
		unlink(path);
		return -1;
	}
	return fd;
}

/* One request on the request socket, bounded (used only while hostapd starts). */
static ssize_t request(const char *command, char *reply, size_t size)
{
	char stale[256];
	while (recv(S.ctl, stale, sizeof stale, MSG_DONTWAIT) >= 0) {}
	if (send(S.ctl, command, strlen(command), 0) < 0) return -1;
	struct pollfd p = {.fd = S.ctl, .events = POLLIN};
	if (poll(&p, 1, REQUEST_MS) != 1) return -1;
	ssize_t n = recv(S.ctl, reply, size - 1, MSG_DONTWAIT);
	if (n >= 0) reply[n] = 0;
	return n;
}

static void after_ready(void);

static void hostapd_ready(void)
{
	if (S.ready) return;
	S.ready = true;
	S.ready_at = 0;
	unwatch_ctrl();
	char reply[512], command[32] = "STA-FIRST";      /* devices that joined before the attach */
	for (int i = 0; i < MAX_STATIONS && request(command, reply, sizeof reply) >= 17 && valid_mac(reply) &&
	                (reply[17] == '\n' || !reply[17]); i++) {
		reply[17] = 0;
		station(reply, true);
		snprintf(command, sizeof command, "STA-NEXT %.17s", reply);
	}
	after_ready();
}

static void try_attach(void)
{
	if (S.mon >= 0 || S.phase == ENDING) return;
	S.mon = unix_socket("mon");
	if (S.mon < 0) return;                          /* not there yet: the next inotify event tries again */
	S.ctl = unix_socket("ctl");
	if (S.ctl < 0 || send(S.mon, "ATTACH", 6, 0) != 6) { close_hostapd_sockets(); return; }
	watch_fd(S.mon, true);
	char reply[512];
	if (request("STATUS", reply, sizeof reply) > 0 && strstr(reply, "state=ENABLED\n")) hostapd_ready();
}

static void spawn_hostapd(void)
{
	char directory[PATH_MAX];
	snprintf(directory, sizeof directory, "%s", S.ctrl);
	*strrchr(directory, '/') = 0;
	S.ctrl_wd = inotify_add_watch(S.ifd, directory, IN_CREATE | IN_MOVED_TO | IN_ATTRIB | IN_ONLYDIR);
	char *argv[] = {"hostapd", S.conf, NULL};
	S.hostapd = (struct child){.pid = spawn(argv, true, -1)};
	if (S.hostapd.pid < 0) { S.hostapd.pid = 0; end(S.phase == STARTING ? "access-point" : "failed"); return; }
	pidfile("hostapd", S.hostapd.pid);
	S.ready_at = now_ms() + READY_MS;
	try_attach();
}

static bool event_is(const char *text, const char *name)
{
	size_t n = strlen(name);
	return !strncmp(text, name, n) && (text[n] == ' ' || !text[n]);
}

static void hostapd_message(char *text)
{
	if (text[0] == '<' && isdigit((unsigned char)text[1]) && text[2] == '>') text += 3;
	size_t n = strlen(text);
	while (n && isspace((unsigned char)text[n - 1])) text[--n] = 0;
	bool join = !strncmp(text, "AP-STA-CONNECTED ", 17), leave = !strncmp(text, "AP-STA-DISCONNECTED ", 20);
	if (join || leave) {
		const char *mac = text + (join ? 17 : 20);
		if (valid_mac(mac) && (mac[17] == ' ' || !mac[17]) && S.ready) station(mac, join);
	} else if (event_is(text, "AP-ENABLED")) {
		hostapd_ready();
	} else if (event_is(text, "AP-DISABLED") || event_is(text, "CTRL-EVENT-TERMINATING")) {
		end(S.phase == STARTING ? "access-point" : "failed");
	}
}

static void on_hostapd(void)
{
	char buffer[4096];
	for (;;) {
		ssize_t n = recv(S.mon, buffer, sizeof buffer - 1, MSG_DONTWAIT);
		if (n < 0) {
			if (errno != EAGAIN && errno != EINTR) end(S.phase == STARTING ? "access-point" : "failed");
			return;
		}
		buffer[n] = 0;
		hostapd_message(buffer);
		if (S.mon < 0) return;
	}
}

/* ------------------------------------------------------------------------------------------- upstream */
/* The data context's state file is the upstream: watched as a file while it exists (no wakeups from the rest
 * of its directory) and through its directory only while it is missing. Any change runs the upstream step. */
#define FILE_EVENTS (IN_CLOSE_WRITE | IN_MODIFY | IN_ATTRIB | IN_DELETE_SELF | IN_MOVE_SELF)
static void watch_upstream(void)
{
	int old = S.up_wd;
	S.up_wd = inotify_add_watch(S.ifd, S.upstream_state, FILE_EVENTS);   /* same inode: same watch */
	S.up_dir = S.up_wd < 0;
	if (S.up_dir) {
		char directory[PATH_MAX];
		snprintf(directory, sizeof directory, "%s", S.upstream_state);
		*strrchr(directory, '/') = 0;
		S.up_wd = inotify_add_watch(S.ifd, directory, IN_CREATE | IN_MOVED_TO | IN_CLOSE_WRITE | IN_ONLYDIR);
		int file = access(S.upstream_state, F_OK) == 0 ? inotify_add_watch(S.ifd, S.upstream_state, FILE_EVENTS) : -1;
		if (file >= 0) {                                              /* appeared meanwhile */
			if (S.up_wd >= 0 && S.up_wd != old) inotify_rm_watch(S.ifd, S.up_wd);
			S.up_wd = file;
			S.up_dir = false;
			S.pending_upstream = true;
		}
	}
	if (old >= 0 && old != S.up_wd) inotify_rm_watch(S.ifd, old);
}

static void run_pending(void);

static void on_inotify(void)
{
	union { struct inotify_event align; char bytes[4096]; } buffer;
	const char *base = strrchr(S.upstream_state, '/'), *ctrl_base = strrchr(S.ctrl, '/');
	bool upstream = false, ctrl = false;
	for (;;) {
		ssize_t n = read(S.ifd, buffer.bytes, sizeof buffer.bytes);
		if (n <= 0) break;
		for (ssize_t at = 0; at < n;) {
			const struct inotify_event *e = (const void *)(buffer.bytes + at);
			if (e->mask & IN_Q_OVERFLOW) upstream = ctrl = true;
			else if (e->wd == S.up_wd && S.up_wd >= 0)
				upstream |= !S.up_dir || (e->len && base && !strcmp(e->name, base + 1));
			else if (e->wd == S.ctrl_wd && S.ctrl_wd >= 0)
				ctrl |= e->len && ctrl_base && !strcmp(e->name, ctrl_base + 1);
			at += (ssize_t)(sizeof *e + e->len);
		}
	}
	if (ctrl) try_attach();
	if (upstream && S.phase != ENDING) {
		watch_upstream();
		S.pending_upstream = true;
		run_pending();
	}
}

/* ------------------------------------------------------------------------------------------- steps */
static void begin_step(enum step step)
{
	int pipes[2];
	if (pipe2(pipes, O_CLOEXEC)) { if (step == TEARDOWN) finish(); else end("internal"); return; }
	char *argv[] = {S.helper_path, "stage", (char *)step_name[step], NULL};
	pid_t pid = spawn(argv, false, pipes[1]);
	close(pipes[1]);
	if (pid < 0) { close(pipes[0]); if (step == TEARDOWN) finish(); else end("internal"); return; }
	fcntl(pipes[0], F_SETFL, O_NONBLOCK);
	S.helper = (struct child){.pid = pid};
	S.step = step;
	S.out_fd = pipes[0];
	S.out_eof = false;
	S.out_len = 0;
	S.out_overflow = S.helper_timed_out = false;
	S.step_at = now_ms() + step_bound_ms[step] / TIME_SCALE;
	watch_fd(S.out_fd, true);
}

static void read_output(void)
{
	for (;;) {
		char chunk[512];
		ssize_t n = read(S.out_fd, chunk, sizeof chunk);
		if (n == 0 && !S.out_eof) { watch_fd(S.out_fd, false); S.out_eof = true; }    /* no EPOLLHUP spin */
		if (n <= 0) return;
		if (S.out_len + (size_t)n >= sizeof S.out) S.out_overflow = true;
		else { memcpy(S.out + S.out_len, chunk, (size_t)n); S.out_len += (size_t)n; }
	}
}

/* key<TAB>value lines; for "arg" every value in order */
static const char *value(const char *key)
{
	static char found[OUTPUT_MAX];
	size_t k = strlen(key);
	for (const char *line = S.out; *line;) {
		const char *end = strchr(line, '\n');
		if (!end) return NULL;
		if (!strncmp(line, key, k) && line[k] == '\t' && (size_t)(end - line - k - 1) < sizeof found) {
			memcpy(found, line + k + 1, (size_t)(end - line - k - 1));
			found[end - line - k - 1] = 0;
			return found;
		}
		line = end + 1;
	}
	return NULL;
}

static bool number(const char *key, long long *out)
{
	const char *text = value(key);
	char *end;
	if (!text || !*text) return false;
	errno = 0;
	long long n = strtoll(text, &end, 10);
	if (errno || *end || n < 0 || n > 7LL * 86400000) return false;
	*out = n;
	return true;
}

static bool inside_run(const char *path)
{
	size_t n = strlen(S.run);
	return !strncmp(path, S.run, n) && path[n] == '/' && !strstr(path, "/../");
}

static bool take_plan(void)
{
	const char *conf = value("hostapd_conf");
	if (!conf || !inside_run(conf) || strlen(conf) >= sizeof S.conf) return false;
	strcpy(S.conf, conf);
	const char *ctrl = value("ctrl");
	if (!ctrl || !inside_run(ctrl) || strlen(ctrl) >= sizeof S.ctrl) return false;
	strcpy(S.ctrl, ctrl);
	const char *state = value("upstream_state");
	if (!state || state[0] != '/' || !strrchr(state, '/')[1] || strlen(state) >= sizeof S.upstream_state) return false;
	strcpy(S.upstream_state, state);
	return number("auto_off_ms", &S.auto_off_ms) && number("recheck_ms", &S.recheck_ms) &&
	       number("no_upstream_ms", &S.no_upstream_ms);
}

/* dnsmasq's argv from the services step; nothing but dnsmasq is ever started from a step's output */
static bool take_args(void)
{
	int count = 0;
	size_t used = 0;
	for (const char *line = S.out; *line;) {
		const char *end = strchr(line, '\n');
		if (!end) return false;
		if (!strncmp(line, "arg\t", 4)) {
			if (count == MAX_ARGS) return false;
			size_t n = (size_t)(end - line - 4);
			if (used + n + 1 > sizeof S.args) return false;
			memcpy(S.args + used, line + 4, n);
			S.args[used + n] = 0;
			S.argv[count++] = S.args + used;
			used += n + 1;
		}
		line = end + 1;
	}
	S.argv[count] = NULL;
	return count > 0 && !strcmp(S.argv[0], "dnsmasq");
}

static const char *failure_word(void)
{
	static char word[32];
	size_t n = strcspn(S.out, "\n");
	if (!n || n >= sizeof word || S.helper_timed_out || S.out_overflow) return "internal";
	memcpy(word, S.out, n);
	word[n] = 0;
	for (size_t i = 0; i < n; i++)
		if (!islower((unsigned char)word[i]) && !isdigit((unsigned char)word[i]) && word[i] != '-') return "internal";
	return word;
}

static void go_on(void)
{
	S.phase = ON;
	report("ok");
	arm_auto_off();
	S.recheck_at = S.recheck_ms ? now_ms() + S.recheck_ms : 0;
	S.upstream = true;
	S.pending_upstream = true;     /* once: a change between the prepare step's read and the watch is not lost */
	write_devices();
}

static void after_ready(void)
{
	if (S.phase == STARTING) { begin_step(SERVICES); return; }
	if (!S.restarting) return;
	S.restarting = false;                                    /* settings applied: every device starts again */
	arm_auto_off();
	write_devices();
	run_pending();
}

static void step_done(enum step step, bool ok)
{
	if (S.phase == ENDING && step != TEARDOWN) { maybe_teardown(); return; }
	switch (step) {
	case PREPARE:
		if (!ok) { end(failure_word()); return; }
		if (!take_plan()) { note("unusable prepare output", NULL); end("internal"); return; }
		watch_upstream();
		S.pending_upstream = false;
		spawn_hostapd();
		return;
	case SERVICES:
		if (!ok) { end(failure_word()); return; }
		if (!take_args()) { note("refused: services output is not a dnsmasq command", NULL); end("internal"); return; }
		S.dnsmasq = (struct child){.pid = spawn(S.argv, true, -1)};
		if (S.dnsmasq.pid < 0) { S.dnsmasq.pid = 0; end("addresses"); return; }
		pidfile("dnsmasq", S.dnsmasq.pid);
		begin_step(ACTIVATE);
		return;
	case ACTIVATE:
		if (!ok) { end(failure_word()); return; }
		go_on();
		break;
	case UPSTREAM: {
		const char *interface = ok ? value("upstream") : NULL;
		if (!interface) { end("failed"); return; }        /* forwarding was removed by the step: fail closed */
		S.upstream = *interface;
		const char *changed = value("changed");
		if (S.upstream) {
			S.no_upstream_at = 0;
			if (S.dnsmasq.pid && changed && !strcmp(changed, "1")) kill(S.dnsmasq.pid, SIGHUP);  /* new servers */
		} else if (!S.no_upstream_at && S.no_upstream_ms > 0) {
			S.no_upstream_at = now_ms() + S.no_upstream_ms;
		}
		break;
	}
	case RECHECK:
		if (!ok) {
			const char *word = failure_word();
			end(!strcmp(word, "entitlement") || !strcmp(word, "entitlement-unavailable") ? word : "failed");
			return;
		}
		S.recheck_at = now_ms() + S.recheck_ms;
		break;
	case RECONFIGURE:
		if (!ok) {
			if (strcmp(failure_word(), "invalid")) { end("failed"); return; }
			note("settings not applied:", "invalid");          /* nothing changed; it keeps running */
			break;
		}
		if (!number("auto_off_ms", &S.auto_off_ms)) { end("failed"); return; }
		S.restarting = true;                                    /* hostapd again: stock disconnects everyone */
		S.auto_off_at = 0;
		close_hostapd_sockets();
		S.nstations = 0;
		write_devices();
		if (S.hostapd.pid) stop_child(&S.hostapd);            /* its exit starts the new one */
		else spawn_hostapd();
		return;
	case TEARDOWN:
		if (!ok) note("teardown step failed:", failure_word());
		finish();
		return;
	default:
		return;
	}
	run_pending();
}

static void helper_exited(int status)
{
	read_output();
	S.out[S.out_len] = 0;
	if (!S.out_eof) watch_fd(S.out_fd, false);
	close(S.out_fd);
	S.out_fd = -1;
	enum step step = S.step;
	bool ok = WIFEXITED(status) && WEXITSTATUS(status) == 0 && !S.out_overflow && !S.helper_timed_out;
	if (WIFEXITED(status) && !S.helper.stopping) step_record(S.helper.pid, 0);   /* ended by itself */
	S.step = NONE;
	S.helper.pid = 0;
	if (!ok) note("step failed:", step_name[step]);
	step_done(step, ok);
}

static void run_pending(void)
{
	if (S.phase != ON || S.step != NONE || S.restarting) return;
	if (S.pending_reconfigure) { S.pending_reconfigure = false; begin_step(RECONFIGURE); }
	else if (S.pending_upstream) { S.pending_upstream = false; begin_step(UPSTREAM); }
	else if (S.pending_recheck) { S.pending_recheck = false; begin_step(RECHECK); }
}

/* ------------------------------------------------------------------------------------------- signals, timer */
static void reap(void)
{
	int status;
	pid_t pid;
	while ((pid = waitpid(-1, &status, WNOHANG)) > 0) {
		if (pid == S.helper.pid) { helper_exited(status); continue; }
		struct child *c = pid == S.hostapd.pid ? &S.hostapd : pid == S.dnsmasq.pid ? &S.dnsmasq : NULL;
		if (!c) continue;                                      /* given up on earlier, or not ours */
		bool expected = c->stopping;
		const char *name = c == &S.hostapd ? "hostapd" : "dnsmasq";
		c->pid = 0;
		c->stopping = false;
		pidfile(name, 0);
		if (expected && c == &S.hostapd && S.restarting && S.phase == ON) spawn_hostapd();
		else if (!expected) {
			note("exited:", name);
			end(S.phase == STARTING ? (c == &S.hostapd ? "access-point" : "addresses") : "failed");
		}
	}
	maybe_teardown();
}

static void on_signals(void)
{
	struct signalfd_siginfo info;
	while (read(S.sfd, &info, sizeof info) == sizeof info) {
		if (info.ssi_signo == SIGTERM || info.ssi_signo == SIGINT) end("stopped");
		else if (info.ssi_signo == SIGHUP && S.phase != ENDING) { S.pending_reconfigure = true; run_pending(); }
		else if (info.ssi_signo == SIGCHLD) reap();
	}
}

static void escalate(struct child *c, long long now)
{
	if (!c->pid || !c->stopping || now < c->kill_at) return;
	if (!c->killed) {
		kill(c == &S.helper ? -c->pid : c->pid, SIGKILL);
		c->killed = true;
		c->kill_at = now + KILL_WAIT_MS;
		return;
	}
	note("gave up waiting for a child", NULL);              /* unkillable: never waited on again */
	if (c == &S.helper) {
		if (!S.out_eof) watch_fd(S.out_fd, false);
		close(S.out_fd);
		S.out_fd = -1;
		enum step step = S.step;
		S.step = NONE;
		c->pid = 0;
		S.helper_timed_out = true;
		step_done(step, false);
		return;
	}
	pidfile(c == &S.hostapd ? "hostapd" : "dnsmasq", 0);
	c->pid = 0;
	if (S.phase == ON) end("failed");        /* a restart that cannot happen */
	maybe_teardown();
}

static void on_timer(void)
{
	uint64_t expirations;
	(void)!read(S.tfd, &expirations, sizeof expirations);
	S.armed = 0;
	long long now = now_ms();
	escalate(&S.helper, now);
	escalate(&S.hostapd, now);
	escalate(&S.dnsmasq, now);
	if (S.step != NONE && !S.helper.stopping && now >= S.step_at) {
		note("step over its bound:", step_name[S.step]);
		S.helper_timed_out = true;
		stop_child(&S.helper);
	}
	if (S.ready_at && now >= S.ready_at) {
		S.ready_at = 0;
		end(S.phase == STARTING ? "access-point" : "failed");
	}
	if (S.phase != ON) return;
	if (S.auto_off_at && now >= S.auto_off_at) { end("idle"); return; }
	if (S.no_upstream_at && now >= S.no_upstream_at) { end("no-internet"); return; }
	if (S.recheck_at && now >= S.recheck_at) {
		S.recheck_at = 0;
		S.pending_recheck = true;
		run_pending();
	}
}

static void consider(long long *earliest, long long at)
{
	if (at && (!*earliest || at < *earliest)) *earliest = at;
}

static void arm_timer(void)
{
	long long at = 0;
	consider(&at, S.auto_off_at);
	consider(&at, S.recheck_at);
	consider(&at, S.no_upstream_at);
	consider(&at, S.ready_at);
	if (S.step != NONE && !S.helper.stopping) consider(&at, S.step_at);
	const struct child *children[] = {&S.helper, &S.hostapd, &S.dnsmasq};
	for (int i = 0; i < 3; i++) if (children[i]->pid && children[i]->stopping) consider(&at, children[i]->kill_at);
	if (at == S.armed) return;
	struct itimerspec spec = {.it_value = {.tv_sec = at / 1000, .tv_nsec = at % 1000 * 1000000}};
	timerfd_settime(S.tfd, TFD_TIMER_ABSTIME, &spec, NULL);
	S.armed = at;
}

/* ------------------------------------------------------------------------------------------- start */
static bool setting(char *out, size_t size, const char *name, const char *fallback)
{
	const char *text = getenv(name);
	int n = snprintf(out, size, "%s", text && *text ? text : fallback);
	return n > 0 && (size_t)n < size && out[0] == '/';
}

/* The run directory holds hostapd's configuration and the journal: it must be ours alone. */
static bool safe_run_directory(void)
{
	struct stat info;
	return lstat(S.run, &info) == 0 && S_ISDIR(info.st_mode) && info.st_uid == geteuid() && !(info.st_mode & 022);
}

int main(int argc, char **argv)
{
	for (int i = 1; i < argc; i++) {
		char *end;
		long fd = i + 1 < argc && !strcmp(argv[i], "--report-fd") ? strtol(argv[++i], &end, 10) : -1;
		if (fd < 3 || fd > INT_MAX || *end || fcntl((int)fd, F_SETFD, FD_CLOEXEC)) {
			fputs("usage: flip-hotspotd [--report-fd N]\n", stderr);
			return 2;
		}
		S.report_fd = (int)fd;
	}
	umask(077);
	signal(SIGPIPE, SIG_IGN);
	const int handled[] = {SIGTERM, SIGINT, SIGHUP, SIGCHLD};
	sigset_t set;
	sigemptyset(&set);
	for (int i = 0; i < 4; i++) { signal(handled[i], SIG_DFL); sigaddset(&set, handled[i]); }
	sigprocmask(SIG_BLOCK, &set, NULL);
	if (!setting(S.run, sizeof S.run, "FLIP_HOTSPOT_RUN", "/run/flip-hotspot") ||
	    !setting(S.helper_path, sizeof S.helper_path, "FLIP_HOTSPOT_HELPER", "/usr/local/sbin/flip-hotspot") ||
	    !setting(S.power, sizeof S.power, "FLIP_HOTSPOT_POWER", "/sys/power")) {
		report("internal");
		return 1;
	}
	for (size_t n = strlen(S.run); n > 1 && S.run[n - 1] == '/'; n--) S.run[n - 1] = 0;
	if (!safe_run_directory()) {                      /* refused before anything is touched */
		note("refused: run directory not private:", S.run);
		report("internal");
		return 1;
	}
	char path[PATH_MAX];
	int lock = join(path, sizeof path, S.run, "supervisor.lock") ?
	           open(path, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600) : -1;
	/* flip-hotspot status and flip-settings-info test this lock without waiting; one of them may hold it for an
	 * instant just now. Only a lock still held after the bounded retries is another supervisor. */
	int locked = lock >= 0 ? flock(lock, LOCK_EX | LOCK_NB) : -1;
	for (int i = 1; locked && lock >= 0 && errno == EWOULDBLOCK && i < LOCK_TRIES; i++) {
		struct timespec pause = {0, 10000000};
		nanosleep(&pause, NULL);
		locked = flock(lock, LOCK_EX | LOCK_NB);
	}
	if (locked) {                                            /* another supervisor owns the hotspot */
		report(lock >= 0 && errno == EWOULDBLOCK ? "busy" : "internal");
		return 1;
	}
	S.sfd = signalfd(-1, &set, SFD_CLOEXEC | SFD_NONBLOCK);
	S.tfd = timerfd_create(CLOCK_BOOTTIME_ALARM, TFD_CLOEXEC | TFD_NONBLOCK);   /* needs CAP_WAKE_ALARM */
	if (S.tfd < 0) S.tfd = timerfd_create(CLOCK_BOOTTIME, TFD_CLOEXEC | TFD_NONBLOCK);
	S.ifd = inotify_init1(IN_CLOEXEC | IN_NONBLOCK);
	S.ep = epoll_create1(EPOLL_CLOEXEC);
	if (!number_file("supervisor.pid", getpid()) || S.sfd < 0 || S.tfd < 0 || S.ifd < 0 || S.ep < 0) {
		report("internal");
		return 1;
	}
	watch_fd(S.sfd, true);
	watch_fd(S.tfd, true);
	watch_fd(S.ifd, true);
	S.phase = STARTING;
	wake(true);
	begin_step(PREPARE);
	while (!S.done) {
		arm_timer();
		wake(S.phase != ON || S.step != NONE || S.restarting || S.hostapd.stopping || S.dnsmasq.stopping);
		struct epoll_event events[8];
		int n = epoll_wait(S.ep, events, 8, -1);
		if (n < 0 && errno != EINTR) {
			note("epoll failed; the next recover replays the journal", NULL);
			return 1;                                    /* children die with us (PR_SET_PDEATHSIG) */
		}
		for (int i = 0; i < n && !S.done; i++) {
			int fd = events[i].data.fd;
			if (fd == S.sfd) on_signals();
			else if (fd == S.tfd) on_timer();
			else if (fd == S.ifd) on_inotify();
			else if (fd == S.mon && S.mon >= 0) on_hostapd();
			else if (fd == S.out_fd && S.out_fd >= 0) read_output();
		}
	}
	wake(false);
	drop_file("supervisor.pid");
	return S.was_on ? 0 : 1;
}

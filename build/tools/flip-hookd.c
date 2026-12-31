// flip-hookd: runs the radio bridge's hooks for it (docs/platform/privileges.md "The RIL").
//
// The stock RIL (with our bridge, build/tools/flip-rild.c) is moving to stock's radio identity. The hooks it starts
// write the person's stores and the clock (flip-call-event, flip-sms-event, flip-alert-event, flip-radio-restore,
// flip-data reconcile, flip-flight apply and emergency-off, flip-nitz), so they must not run as radio: the bridge asks this daemon
// instead. A request is one SOCK_SEQPACKET message on SOCKET: the program and its arguments, NUL-separated. Only the
// kernel-reported peer uids 0 and 1001 (radio) are served; only the programs below, each with its own argument rule;
// the program runs with a fixed environment and no inherited descriptors, as the bridge ran them, plus for
// flip-radio-restore FLIP_RADIO_RESTORE_OWNER, the caller's process id as the kernel reports it (the bridge used to
// pass its own; the restore only serves that adapter); the reply is the
// wait status (int, host order), or -1 when refused or not started, followed by the first 256 bytes the program wrote
// on its standard output (flip-data's answer to flip-mobiled: "ok MS", "retry MS", "block"; a caller that reads only
// the status gets it alone, the rest of the message is cut). A caller that hangs up before the answer ends the program
// (SIGTERM to its process group, then SIGKILL after 2 s): flip-mobiled bounds each step that way. One request per
// connection.
//
// The GUI's socket (UI_SOCKET) serves the GUI's hand-overs (build/tools/flip-ui-hook.h; privileges.md, The GUI): the
// program and its arguments with the caller's descriptors 0, 1 and 2 (and the extra ones its entry names as its 3 and
// 4: flip-bt-pair's pairing socket, FLIP_BT_PAIR_FD=3; the camera's control socket and frame memory) as SCM_RIGHTS;
// FLIP_BT_PAIR_FD=3) as SCM_RIGHTS; the program runs on those descriptors (nothing is captured) and the reply is its
// wait status alone. Only the programs of that header's table, each with its rule; served uids 0 and the GUI's,
// FLIP_PERSON_UID (flip-person.h: flip-ui), on a socket root:flip-ui 0660.
//
//   flip-hookd [SOCKET [UI_SOCKET]]   (default /run/flip-hookd.sock, 0660 root:radio; /run/flip-ui-hook.sock 0660 root:flip-ui)
//   FLIP_HOOKD_PREFIX            host tests: prepended to each program path
//   FLIP_HOOKD_UIDS              host tests: the uids served (comma list) instead of 0,1001
//   FLIP_HOOKD_UI_UIDS           host tests: the uids served on the GUI's socket instead of 0 and flip-ui's
//   FLIP_HOOKD_UI_EXES           host tests: the executables served there (comma list) instead of the GUI's
// A caller there that is not root must be the GUI itself (/proc/PID/exe /usr/local/bin/flip-ui: the GUI and its forks
// before they exec, where every hand-over is made): another process of the GUI's user (flip-ffmpeg, parsing the
// person's media) is refused. The GUI is not dumpable, so such a process cannot take it over by ptrace either.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/signalfd.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <unistd.h>
#include "flip-person.h"
#include "flip-ui-hook.h"
#include "../../tools/platform/settings/flip_read_setting.h"

#define MAX_ARGS 8
#define MAX_MESSAGE 1024
#define MAX_OUTPUT 256

static int digits(const char *s) { if (!*s) return 0; for (; *s; s++) if (*s < '0' || *s > '9') return 0; return 1; }
static int nitz_text(const char *s)
{
	size_t n = strlen(s);
	if (!n || n > 64 || s[0] == '-') return 0;
	for (; *s; s++) if (!strchr("0123456789/,:+-\" ", *s)) return 0;
	return 1;
}
/* 1 when ARGV (argc entries) is a request the bridge makes */
static int allowed(int argc, char **argv)
{
	static const char *const bare[] = {"/usr/local/sbin/flip-call-event", "/usr/local/sbin/flip-sms-event",
		"/usr/local/sbin/flip-alert-event", "/usr/local/sbin/flip-radio-restore"};
	for (size_t i = 0; i < sizeof bare / sizeof *bare; i++)
		if (!strcmp(argv[0], bare[i])) return argc == 1;
	if (!strcmp(argv[0], "/usr/local/sbin/flip-data"))          /* flip-rild: reconcile; flip-mobiled: all four */
		return (argc == 2 && (!strcmp(argv[1], "reconcile") || !strcmp(argv[1], "settings"))) ||
			(argc == 3 && !strcmp(argv[1], "down") && !strcmp(argv[2], "default")) ||
			(argc == 4 && !strcmp(argv[1], "connect") && !strcmp(argv[2], "default") && digits(argv[3]) &&
			 strlen(argv[3]) <= 6);
	if (!strcmp(argv[0], "/usr/local/sbin/flip-flight"))
		return argc == 2 && (!strcmp(argv[1], "apply") || !strcmp(argv[1], "emergency-off"));
	if (!strcmp(argv[0], "/usr/local/sbin/flip-nitz")) {      /* rild-nitz.h: --apply [--mcc N] [--age-ms N TEXT] */
		int i = 1, text = 0;
		if (i >= argc || strcmp(argv[i++], "--apply")) return 0;
		if (i + 1 < argc && !strcmp(argv[i], "--mcc")) { if (!digits(argv[i + 1])) return 0; i += 2; }
		if (i + 1 < argc && !strcmp(argv[i], "--age-ms")) { if (!digits(argv[i + 1])) return 0; i += 2; text = 1; }
		if (text) { if (i >= argc || !nitz_text(argv[i])) return 0; i++; }
		return i == argc;
	}
	return 0;
}

static int served(uid_t uid, bool ui)
{
	const char *list = getenv(ui ? "FLIP_HOOKD_UI_UIDS" : "FLIP_HOOKD_UIDS");
	if (!list) return uid == 0 || uid == (ui ? FLIP_PERSON_UID : 1001);
	char copy[128]; snprintf(copy, sizeof copy, "%s", list);
	for (char *save = NULL, *word = strtok_r(copy, ",", &save); word; word = strtok_r(NULL, ",", &save))
		if (digits(word) && (uid_t)strtoul(word, NULL, 10) == uid) return 1;
	return 0;
}

/* The program PROGRAM (argv ARGV) for CALLER; its status. Radio: its first MAX_OUTPUT bytes of output in OUTPUT
 * (*LENGTH). GUI (STDIO given): it runs on the caller's descriptors STDIO[0..2] (STDIO[3] >= 0: its descriptor 3).
 * CONNECTION hanging up ends it. */
static void end_group(pid_t pid)
{
	kill(-pid, SIGTERM);
	for (int i = 0; i < 20 && waitpid(pid, NULL, WNOHANG) == 0; i++) usleep(100000);
	kill(-pid, SIGKILL);
}

/* An unprivileged entry's process: its own user and group, no others, no way back to privileges, and bounded (a
 * crafted file must not exhaust the phone: memory, a long song's CPU, its output, descriptors, no core; and the
 * user's tasks, threads included: past 64 the kernel refuses the exec, so callers cannot pile up parsers). Fails
 * closed: the program never runs as root or as the caller. */
static int drop_to(uid_t uid)
{
	static const struct { int resource; rlim_t value; } limits[] = {{RLIMIT_AS, 256u << 20}, {RLIMIT_CPU, 1800},
		{RLIMIT_FSIZE, 64u << 20}, {RLIMIT_NOFILE, 32}, {RLIMIT_CORE, 0}, {RLIMIT_NPROC, 64}};
	for (size_t i = 0; i < sizeof limits / sizeof *limits; i++)
		if (setrlimit(limits[i].resource, &(struct rlimit){limits[i].value, limits[i].value})) return -1;
	if (setgroups(0, NULL) || setresgid(uid, uid, uid) || setresuid(uid, uid, uid)) return -1;
	if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || !getuid() || !geteuid()) return -1;
	return 0;
}

/* GUI requests: ENTRY's environment variables (ENV, NULL-ended) and, for a terminal entry, a session of its own that
 * takes descriptor 0 (the Terminal's pty) as its controlling terminal (stolen from the caller's session: root may). */
struct ui_run { const struct ui_hook_program *entry; char *const *env; };

static int run(const char *program, char **argv, pid_t caller, int connection, const int *stdio, const struct ui_run *ui,
	       char *output, size_t *length)
{
	const char *prefix = getenv("FLIP_HOOKD_PREFIX");
	char path[512]; snprintf(path, sizeof path, "%s%s", prefix ? prefix : "", program);
	int out[2] = {-1, -1}, exited = -1;
	*length = 0;
	sigset_t child, previous;
	sigemptyset(&child); sigaddset(&child, SIGCHLD);
	if (stdio) {                         /* nothing to read: SIGCHLD (as a descriptor) says the program ended */
		sigprocmask(SIG_BLOCK, &child, &previous);
		if ((exited = signalfd(-1, &child, SFD_CLOEXEC)) < 0) return -1;
	} else if (pipe2(out, O_CLOEXEC)) return -1;
	pid_t pid = fork();
	if (pid < 0) { if (stdio) close(exited); else { close(out[0]); close(out[1]); } return -1; }
	if (!pid) {
		if (!(ui && ui->entry->terminal)) setpgid(0, 0);   /* a terminal's: setsid below (a group leader cannot) */
		char owner[48];
		snprintf(owner, sizeof owner, "FLIP_RADIO_RESTORE_OWNER=%ld", (long)caller);
		bool unprivileged = ui && ui->entry->uid;
		char *environment[5 + 8] = {"PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LANG=C.UTF-8",
			unprivileged ? "HOME=/" : stdio ? "HOME=/root" : NULL, NULL, NULL};
		if (!strcmp(program, "/usr/local/sbin/flip-radio-restore")) environment[2] = owner;
		int at = 3;
		/* one malloc arena: on a 64-bit phone each thread's arena reserves 64 MiB of address space, so the parser's
		 * few threads (ffmpeg encoding a voice note) spent the RLIMIT_AS bound below on reservations, not use */
		if (unprivileged) environment[at++] = "GLIBC_TUNABLES=glibc.malloc.arena_max=1";
		if (stdio && stdio[3] >= 0 && !strcmp(program, "/usr/local/sbin/flip-bt-pair")) environment[at++] = "FLIP_BT_PAIR_FD=3";
		for (int e = 0; ui && ui->env && ui->env[e] && at < 12; e++) environment[at++] = ui->env[e];
		environment[at] = NULL;
		signal(SIGCHLD, SIG_DFL); signal(SIGPIPE, SIG_DFL);
		if (stdio) {
			sigprocmask(SIG_SETMASK, &previous, NULL);
			int moved[5];                /* above 3 first: a passed descriptor may already sit on 0..3 */
			for (int i = 0; i < 5; i++) moved[i] = stdio[i] >= 0 ? fcntl(stdio[i], F_DUPFD, 10) : -1;
			for (int i = 0; i < 5; i++) if (moved[i] >= 0 && dup2(moved[i], i) < 0) _exit(127);
			if (ui && ui->entry->terminal && (setsid() < 0 || ioctl(0, TIOCSCTTY, 1) < 0)) _exit(127);
		} else {
			int null = open("/dev/null", O_RDWR);
			if (null >= 0) { dup2(null, 0); if (null > 2) close(null); }
			dup2(out[1], 1);
		}
		for (int fd = !stdio ? 3 : stdio[4] >= 0 ? 5 : stdio[3] >= 0 ? 4 : 3; fd < 1024; fd++) close(fd);
		if (unprivileged && (chdir("/") || drop_to(ui->entry->uid))) _exit(127);
		execve(path, argv, environment);
		_exit(127);
	}
	if (stdio) {
		bool hung_up = false;
		int status;
		for (;;) {
			pid_t done = waitpid(pid, &status, WNOHANG);
			if (done == pid) break;
			struct pollfd ready[2] = {{exited, POLLIN, 0}, {connection, 0, 0}};
			if (poll(ready, 2, -1) < 0 && errno != EINTR) { hung_up = true; break; }
			if (ready[1].revents & (POLLHUP | POLLERR)) { hung_up = true; break; }
			if (ready[0].revents) { struct signalfd_siginfo info; (void)!read(exited, &info, sizeof info); }
		}
		close(exited);
		if (hung_up) { end_group(pid); while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {} return -1; }
		return status;
	}
	close(out[1]);
	bool hung_up = false;
	for (bool open_output = true; open_output && !hung_up;) {   /* the output until it ends, or the caller leaves */
		/* POLLHUP: the caller closed (both directions); a caller that only shut its sending side still waits */
		struct pollfd ready[2] = {{out[0], POLLIN, 0}, {connection, 0, 0}};
		if (poll(ready, 2, -1) < 0) { if (errno == EINTR) continue; break; }
		if (ready[1].revents & (POLLHUP | POLLERR)) hung_up = true;
		if (ready[0].revents) {
			char chunk[512]; ssize_t n = read(out[0], chunk, sizeof chunk);
			if (n > 0) { size_t take = (size_t)n < MAX_OUTPUT - *length ? (size_t)n : MAX_OUTPUT - *length; memcpy(output + *length, chunk, take); *length += take; }
			else if (n == 0 || errno != EINTR) open_output = false;
		}
	}
	close(out[0]);
	if (hung_up) end_group(pid);
	int status;
	while (waitpid(pid, &status, 0) < 0) if (errno != EINTR) return -1;
	return hung_up ? -1 : status;
}

/* 1 when Minimal mode (docs/ui/minimal-mode.md; the interface's setting) is on and leaves this request out: turning on
 * the hotspot, the USB network or Bluetooth tethering, a root shell, a station, the browser. Turning them off and asking about them go on. */
static int minimal_refuses(const struct ui_hook_program *entry, int argc, char *const *argv)
{
	const char *prefix = getenv("FLIP_HOOKD_PREFIX"), *name = entry->name;
	char path[512]; snprintf(path, sizeof path, "%s/etc/flip/minimal_mode", prefix ? prefix : "");
	if (flip_read_setting_int(path, 0) != 1) return 0;
	if (entry->terminal || !strcmp(name, "flip-ffmpeg-live") || !strcmp(name, "flip-browser")) return 1;
	if (!strcmp(name, "flip-hotspot")) return argc > 1 && !strcmp(argv[1], "start");
	if (!strcmp(name, "flip-bt-tether")) return argc != 3 || strcmp(argv[2], "off");
	return !strcmp(name, "flip-usb") && !(argc == 4 && (!strcmp(argv[2], "file-transfer") || !strcmp(argv[3], "off")));
}

/* 1 when PID's executable is one served on the GUI's socket (FLIP_HOOKD_UI_EXES, else the GUI's) */
static int gui_executable(pid_t pid)
{
	char link[64], exe[PATH_MAX];
	snprintf(link, sizeof link, "/proc/%ld/exe", (long)pid);
	ssize_t n = readlink(link, exe, sizeof exe - 1);
	if (n <= 0) return 0;
	exe[n] = 0;
	const char *list = getenv("FLIP_HOOKD_UI_EXES");
	if (!list) return !strcmp(exe, "/usr/local/bin/flip-ui");
	char copy[1024]; snprintf(copy, sizeof copy, "%s", list);
	for (char *save = NULL, *word = strtok_r(copy, ",", &save); word; word = strtok_r(NULL, ",", &save))
		if (!strcmp(word, exe)) return 1;
	return 0;
}

/* the GUI's hand-over: its argument list and descriptors; the reply is the program's status alone */
static void serve_ui(int connection)
{
	struct ucred peer; socklen_t length = sizeof peer;
	char message[UI_HOOK_MAX_MESSAGE + 1]; char *argv[UI_HOOK_MAX_ARGS + 2], *env[9]; int argc = 0, envc = 0, status = -1;
	int fds[5] = {-1, -1, -1, -1, -1}, count = 0;
	union { char buffer[CMSG_SPACE(sizeof fds)]; struct cmsghdr align; } control;
	struct iovec part = {message, UI_HOOK_MAX_MESSAGE};
	struct msghdr request = {.msg_iov = &part, .msg_iovlen = 1, .msg_control = control.buffer, .msg_controllen = sizeof control.buffer};
	ssize_t n = recvmsg(connection, &request, MSG_CMSG_CLOEXEC);
	for (struct cmsghdr *h = n >= 0 ? CMSG_FIRSTHDR(&request) : NULL; h; h = CMSG_NXTHDR(&request, h))
		if (h->cmsg_level == SOL_SOCKET && h->cmsg_type == SCM_RIGHTS) {
			int got = (int)((h->cmsg_len - CMSG_LEN(0)) / sizeof(int));
			for (int i = 0; i < got; i++) {
				int fd; memcpy(&fd, CMSG_DATA(h) + i * sizeof(int), sizeof fd);
				if (count < 5) fds[count++] = fd; else close(fd);
			}
		}
	const struct ui_hook_program *entry = NULL;
	bool known = !getsockopt(connection, SOL_SOCKET, SO_PEERCRED, &peer, &length) && served(peer.uid, true);
	/* root's programs only for the GUI itself; an unprivileged entry for any process of the person's user */
	bool gui = known && (peer.uid == 0 || gui_executable(peer.pid));
	if (!known)
		fprintf(stderr, "flip-hookd: refused a GUI caller\n");
	else if (n > 0 && message[n - 1] == 0 && !(request.msg_flags & (MSG_TRUNC | MSG_CTRUNC))) {
		/* the count of the argument list, then the list (empty entries are arguments), then NAME=VALUE entries */
		char *p = message, *end;
		long wanted = strtol(message, &end, 10);
		bool counted = end != message && !*end && wanted >= 1 && wanted <= UI_HOOK_MAX_ARGS + 1;
		p += strlen(p) + 1;
		for (; counted && p < message + n && argc < wanted; p += strlen(p) + 1) argv[argc++] = p;
		for (; counted && argc == wanted && p < message + n && envc < 8; p += strlen(p) + 1) env[envc++] = p;
		if (!counted || argc != wanted) argc = 0;
		argv[argc] = NULL; env[envc] = NULL;
		/* three descriptors and exactly the extra ones its entry names */
		if (argc && p == message + n && (entry = ui_hook_allowed(argc, argv, envc, env)) && count == 3 + entry->descriptors &&
		    (gui || entry->uid) && !minimal_refuses(entry, argc, argv)) {
			struct ui_run ui = {entry, env};
			status = run(entry->path, argv, peer.pid, connection, fds, &ui, NULL, &(size_t){0});
		}
		else fprintf(stderr, "flip-hookd: refused a GUI request for %.80s\n", argc ? argv[0] : "nothing");
	} else fprintf(stderr, "flip-hookd: refused a malformed GUI request\n");
	for (int i = 0; i < count; i++) close(fds[i]);
	(void)send(connection, &status, sizeof status, MSG_NOSIGNAL);
}

static void serve(int connection)
{
	struct ucred peer; socklen_t length = sizeof peer;
	char message[MAX_MESSAGE + 1]; char *argv[MAX_ARGS + 1]; int argc = 0, status = -1;
	char reply[sizeof(int) + MAX_OUTPUT]; size_t output = 0;
	ssize_t n = recv(connection, message, MAX_MESSAGE, 0);       /* read first: a refusal still gets its -1 */
	if (getsockopt(connection, SOL_SOCKET, SO_PEERCRED, &peer, &length) || !served(peer.uid, false))
		fprintf(stderr, "flip-hookd: refused a caller\n");
	else if (n > 0 && message[n - 1] == 0) {
		char *p = message;
		for (; p < message + n && argc < MAX_ARGS; p += strlen(p) + 1) argv[argc++] = p;
		argv[argc] = NULL;
		if (argc && p == message + n && allowed(argc, argv))                 /* every byte an argument */
			status = run(argv[0], argv, peer.pid, connection, NULL, NULL, reply + sizeof status, &output);
		else fprintf(stderr, "flip-hookd: refused a request for %.80s\n", argc ? argv[0] : "nothing");
	} else fprintf(stderr, "flip-hookd: refused a malformed request\n");
	memcpy(reply, &status, sizeof status);
	(void)send(connection, reply, sizeof status + output, MSG_NOSIGNAL);
}

static int listen_on(const char *path, mode_t umask_bits)
{
	struct sockaddr_un address = {.sun_family = AF_UNIX};
	if (strlen(path) >= sizeof address.sun_path) return -1;
	strcpy(address.sun_path, path);
	int listener = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
	if (listener < 0) { perror("flip-hookd: socket"); return -1; }
	unlink(path);
	mode_t old = umask(umask_bits);
	if (bind(listener, (struct sockaddr *)&address, sizeof address) || listen(listener, 16)) {
		perror("flip-hookd: bind"); close(listener); umask(old); return -1;
	}
	umask(old);
	return listener;
}

/* Handlers at a time per socket: past it the socket is not read and callers wait in its queue, so no caller can
 * fill the phone with root processes, and the radio's hooks keep their own whatever the GUI's side asks. */
#define HANDLERS 24

int main(int argc, char **argv)
{
	const char *path = argc > 1 ? argv[1] : "/run/flip-hookd.sock", *ui_path = argc > 2 ? argv[2] : UI_HOOK_SOCKET;
	signal(SIGPIPE, SIG_IGN);
	sigset_t child; sigemptyset(&child); sigaddset(&child, SIGCHLD);
	sigprocmask(SIG_BLOCK, &child, NULL);                  /* handlers end: read as a descriptor, then reaped */
	int ended = signalfd(-1, &child, SFD_CLOEXEC | SFD_NONBLOCK);
	if (ended < 0) { perror("flip-hookd: signalfd"); return 1; }
	pid_t handlers[2][HANDLERS] = {{0}}; int busy[2] = {0, 0};
	int listeners[2] = {listen_on(path, 0117), listen_on(ui_path, 0117)};   /* root:radio 0660; root:flip-ui 0660 */
	if (listeners[0] < 0) return 1;
	/* the GUI's socket failing must not take the radio's hooks down: they are served alone, and it is said */
	if (listeners[1] < 0) fprintf(stderr, "flip-hookd: the GUI's socket %s is not served\n", ui_path);
	if (getuid() == 0 && chown(path, 0, 1001)) perror("flip-hookd: chown");
	if (getuid() == 0 && listeners[1] >= 0 && chown(ui_path, 0, FLIP_PERSON_GID)) perror("flip-hookd: chown");
	for (;;) {
		struct pollfd ready[3] = {{busy[0] < HANDLERS ? listeners[0] : -1, POLLIN, 0},     /* -1: ignored */
					  {busy[1] < HANDLERS ? listeners[1] : -1, POLLIN, 0}, {ended, POLLIN, 0}};
		if (poll(ready, 3, -1) < 0) { if (errno != EINTR) { perror("flip-hookd: poll"); sleep(1); } continue; }
		if (ready[2].revents) {
			struct signalfd_siginfo info;
			while (read(ended, &info, sizeof info) > 0) {}
			for (pid_t done; (done = waitpid(-1, NULL, WNOHANG)) > 0;)
				for (int which = 0; which < 2; which++)
					for (int i = 0; i < HANDLERS; i++)
						if (handlers[which][i] == done) { handlers[which][i] = 0; busy[which]--; }
		}
		for (int which = 0; which < 2; which++) {
			if (!(ready[which].revents & POLLIN)) continue;
			int connection = accept4(listeners[which], NULL, NULL, SOCK_CLOEXEC);
			if (connection < 0) { if (errno != EINTR && errno != ECONNABORTED) { perror("flip-hookd: accept"); sleep(1); } continue; }
			pid_t handler = fork();
			if (!handler) {                              /* the handler waits for its program: SIGCHLD as usual */
				sigprocmask(SIG_UNBLOCK, &child, NULL);
				close(ended); close(listeners[0]); if (listeners[1] >= 0) close(listeners[1]);
				if (which) serve_ui(connection); else serve(connection);
				_exit(0);
			}
			close(connection);
			for (int i = 0; handler > 0 && i < HANDLERS; i++)
				if (!handlers[which][i]) { handlers[which][i] = handler; busy[which]++; break; }
		}
	}
}

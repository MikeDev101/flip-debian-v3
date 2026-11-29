/* flip-power-record: who asked for the shutdown. One short private record per request, then the real command.
 *
 * Three ways to run it (no resident process, no interpreter, no shell):
 *
 *   as reboot | poweroff | halt | shutdown   (the name it is invoked by, through a diversion or symbolic link)
 *        appends one record, then replaces itself with the original command: same argv, argv[0] included
 *        (SysV halt/reboot/poweroff are one binary that looks at argv[0]), same environment. The exit status is
 *        therefore the original command's. A record that could not be made durable is reported on stderr and
 *        NEVER stops the original command from running.
 *
 *   flip-power-record --stop <0|1|6>         record only: the stop sequence for that runlevel has started
 *   flip-power-record --request <action>     record only, for a program that shuts down without the four
 *                                            commands (reboot2): action is 1..15 of [a-z0-9-]
 *        exit 0 = recorded and durable, 1 = not recorded or not durable (reason on stderr), 2 = usage
 *
 * The record (one line, at most RECORD_MAX bytes, file mode 0600):
 *   v1 time=<unix seconds> uptime=<seconds.hundredths> boot=<kernel boot id> action=<name> runlevel=<digit or ->
 *      chain=<pid>:<comm>/<pid>:<comm>/...          the caller first, then its parents, up to CHAIN_MAX
 * Only PIDs and the kernel's process names are recorded. Command lines, arguments, the environment and
 * anything about the subscriber are never read and never written.
 *
 * Files, in RECORD_DIR: shutdown-requests.log (rotated once to .1 when it would exceed LOG_MAX, so the two
 * together stay below 2 * LOG_MAX), shutdown-requests.lock (a stable, empty lock file). The directory and
 * both files are opened without following symbolic links; the files must be regular files. The lock wait is
 * bounded. Without the lock, or when a full file cannot be rotated, nothing is appended: the bound and whole
 * lines matter more than one more record, and the failure is reported.
 *
 * Build-time choices (no environment variable is honoured in a normal build):
 *   -DRECORD_DIR="..."      default "/state/logs"
 *   -DREAL_DIR="..."        a private directory with one entry per command name, each leading to the
 *                           original binary; default "/usr/lib/flip/power-original" (README: why not *.distrib)
 *   -DREAL_SUFFIX="..."     appended to the name, default ""
 *   -DFLIP_POWER_TEST       test seams: FLIP_POWER_DIR, FLIP_POWER_REAL_DIR, FLIP_POWER_PROC, FLIP_POWER_FAULT
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#ifndef RECORD_DIR
#define RECORD_DIR "/state/logs"
#endif
#ifndef REAL_DIR
#define REAL_DIR "/usr/lib/flip/power-original"
#endif
#ifndef REAL_SUFFIX
#define REAL_SUFFIX ""
#endif
enum { RECORD_MAX = 512, LOG_MAX = 64 * 1024, CHAIN_MAX = 16, LOCK_TRIES = 50, LOCK_STEP_MS = 10 };
#define LOG_NAME "shutdown-requests.log"
#define OLD_NAME "shutdown-requests.log.1"
#define LOCK_NAME "shutdown-requests.lock"

static const char *const commands[] = {"reboot", "poweroff", "halt", "shutdown"};

#ifdef FLIP_POWER_TEST
static const char *seam(const char *name, const char *fallback) { const char *v = getenv(name); return v && *v ? v : fallback; }
static int fault(const char *name) { const char *v = getenv("FLIP_POWER_FAULT"); return v && !strcmp(v, name); }
#else
static const char *seam(const char *name, const char *fallback) { (void)name; return fallback; }
static int fault(const char *name) { (void)name; return 0; }
#endif

static void complain(const char *what)
{
	char line[160];
	int n = snprintf(line, sizeof line, "flip-power-record: %s: %s\n", what, strerror(errno));
	if (n > 0) { ssize_t ignored = write(2, line, (size_t)n < sizeof line ? (size_t)n : sizeof line - 1); (void)ignored; }
}

/* A small file as text, NUL-terminated; -1 if it cannot be read. */
static int read_small(int directory, const char *path, char *out, size_t capacity)
{
	if (directory < 0) return -1;
	int fd = openat(directory, path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
	if (fd < 0) return -1;
	size_t used = 0;
	for (;;) {
		ssize_t n = read(fd, out + used, capacity - 1 - used);
		if (n < 0 && errno == EINTR) continue;
		if (n <= 0) break;
		used += (size_t)n;
		if (used == capacity - 1) break;
	}
	close(fd);
	out[used] = 0;
	return used ? 0 : -1;
}

/* /proc/<pid>/stat is "pid (comm) state ppid ...": the name may itself contain spaces and parentheses, so it
 * ends at the LAST ')'. Only safe characters are kept. */
static int process(int proc, long pid, char comm[17], long *parent)
{
	char path[32], stat[512];
	snprintf(path, sizeof path, "%ld/stat", pid);
	if (read_small(proc, path, stat, sizeof stat)) return -1;
	char *open_paren = strchr(stat, '('), *close_paren = strrchr(stat, ')');
	if (!open_paren || !close_paren || close_paren < open_paren) return -1;
	size_t length = (size_t)(close_paren - open_paren - 1), kept = 0;
	for (size_t i = 0; i < length && kept < 16; i++) {
		char c = open_paren[1 + i];
		int safe = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-' || c == '+' || c == '@';
		comm[kept++] = safe ? c : '_';
	}
	comm[kept] = 0;
	char state; long ppid;
	if (sscanf(close_paren + 1, " %c %ld", &state, &ppid) != 2 || ppid < 0) return -1;
	*parent = ppid;
	return 0;
}

static size_t record_text(char *record, const char *action, char runlevel)
{
	int proc = open(seam("FLIP_POWER_PROC", "/proc"), O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
	char boot[64] = "-", uptime[64] = "-";
	if (!read_small(proc, "sys/kernel/random/boot_id", boot, sizeof boot)) {
		size_t n = strspn(boot, "0123456789abcdefABCDEF-");
		if (n) boot[n] = 0; else strcpy(boot, "-");
	}
	if (!read_small(proc, "uptime", uptime, sizeof uptime)) {
		size_t n = strspn(uptime, "0123456789.");
		if (n) uptime[n] = 0; else strcpy(uptime, "-");
	}
	int used = snprintf(record, RECORD_MAX, "v1 time=%lld uptime=%s boot=%s action=%s runlevel=%c chain=",
			    (long long)time(NULL), uptime, boot, action, runlevel);
	/* Every piece is formatted aside and added only if it fits whole, leaving room for the line feed. */
	long pid = (long)getppid();
	for (int depth = 0; depth < CHAIN_MAX && pid > 0; depth++) {
		char comm[17], piece[48]; long parent = 0;
		int known = !process(proc, pid, comm, &parent);
		int n = snprintf(piece, sizeof piece, "%s%ld:%s", depth ? "/" : "", pid, known ? comm : "?");
		if (n < 0 || (size_t)n >= sizeof piece || used + n > RECORD_MAX - 1) break;     /* the line stays whole; the chain is cut */
		memcpy(record + used, piece, (size_t)n); used += n;
		if (parent == pid) break;                       /* an unreadable process has parent 0: the walk ends */
		pid = parent;
	}
	if (proc >= 0) close(proc);
	if (record[used - 1] == '=') record[used++] = '-';
	record[used++] = '\n';
	return (size_t)used;
}

static int write_all(int fd, const char *data, size_t size)
{
	size_t done = 0;
	int faulted = 0;
	while (done < size) {
		ssize_t n;
		if (!faulted && fault("write-eintr")) { faulted = 1; errno = EINTR; n = -1; }
		else if (!faulted && fault("write-short")) { faulted = 1; n = write(fd, data + done, 3); }
		else if (fault("write-fail")) { errno = EIO; n = -1; }
		else n = write(fd, data + done, size - done);
		if (n < 0 && errno == EINTR) continue;
		if (n <= 0) return -1;
		done += (size_t)n;
	}
	return 0;
}

static int regular(int fd) { struct stat st; return !fstat(fd, &st) && S_ISREG(st.st_mode); }

/* 0 = on disk; 1 = written but not confirmed durable, or not written at all. Never blocks for long. */
static int record(const char *action, char runlevel)
{
	char line[RECORD_MAX + 2];
	size_t size = record_text(line, action, runlevel);
	int result = 0, locked = 0;
	const char *directory = seam("FLIP_POWER_DIR", RECORD_DIR);
	int dir = open(directory, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
	if (dir < 0) { complain("record directory"); return 1; }

	int lock = fault("lock") ? -1 : openat(dir, LOCK_NAME, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0600);
	if (lock >= 0 && !regular(lock)) { close(lock); lock = -1; errno = EINVAL; }
	for (int i = 0; lock >= 0 && !locked && i < LOCK_TRIES; i++) {
		if (!flock(lock, LOCK_EX | LOCK_NB)) locked = 1;
		else if (errno != EWOULDBLOCK && errno != EINTR) break;
		else { struct timespec pause = {0, LOCK_STEP_MS * 1000000L}; nanosleep(&pause, NULL); }
	}
	if (!locked) {
		/* Without the lock neither the bound nor whole lines can be guaranteed: nothing is appended. */
		if (lock < 0 && !errno) errno = EBUSY;
		complain("lock not taken, nothing recorded");
		if (lock >= 0) close(lock);
		close(dir);
		return 1;
	}

	int fd = openat(dir, LOG_NAME, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0600);
	struct stat st;
	if (fd >= 0 && (fstat(fd, &st) || !S_ISREG(st.st_mode))) { close(fd); fd = -1; errno = EINVAL; }
	if (fd >= 0 && st.st_size + (off_t)size > LOG_MAX) {
		/* Bounded: the full file becomes the single older one and a new one starts. If that cannot be done
		 * the full file is left as it is and this record is not written. */
		close(fd); fd = -1;
		if (fault("rotate") ? (errno = EIO, 1) : renameat(dir, LOG_NAME, dir, OLD_NAME)) { complain("rotate, nothing recorded"); result = 1; }
		else {
			fd = openat(dir, LOG_NAME, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0600);
			if (fd >= 0 && (fstat(fd, &st) || !S_ISREG(st.st_mode))) { close(fd); fd = -1; errno = EINVAL; }
			if (fd < 0) { complain("record file"); result = 1; }
		}
	} else if (fd < 0) { complain("record file"); result = 1; }
	if (fd >= 0) {
		/* A writer that died in the middle of a line must not glue its fragment to this record. */
		char last = '\n';
		if (st.st_size > 0) {
			int reader = openat(dir, LOG_NAME, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
			if (reader >= 0) { if (pread(reader, &last, 1, st.st_size - 1) != 1) last = '\n'; close(reader); }
		}
		char *start = line; size_t total = size;
		if (last != '\n') { memmove(line + 1, line, size); line[0] = '\n'; total = size + 1; }
		if (write_all(fd, start, total)) { complain("write"); result = 1; }
		else if (fault("fsync") ? (errno = EIO, 1) : fsync(fd)) { complain("sync"); result = 1; }
		if (close(fd) && !result) { complain("close"); result = 1; }
		if (!result && (fault("dirsync") ? (errno = EIO, 1) : fsync(dir))) { complain("directory sync"); result = 1; }
	}
	if (lock >= 0) close(lock);                         /* releases the lock */
	close(dir);
	return result;
}

static const char *base(const char *path) { const char *slash = strrchr(path, '/'); return slash ? slash + 1 : path; }

static int action_valid(const char *action)
{
	size_t length = strlen(action);
	if (!length || length > 15) return 0;
	for (size_t i = 0; i < length; i++) if (!((action[i] >= 'a' && action[i] <= 'z') || (action[i] >= '0' && action[i] <= '9') || action[i] == '-')) return 0;
	return 1;
}

int main(int argc, char **argv)
{
	if (argc < 1 || !argv[0]) return 2;
	const char *name = base(argv[0]);
	for (size_t i = 0; i < sizeof commands / sizeof commands[0]; i++) {
		if (strcmp(name, commands[i])) continue;
		/* A complaint written to a closed stderr pipe must not kill this process before the command runs:
		 * SIGPIPE is ignored for the record only, and the caller's own disposition is put back for the command. */
		struct sigaction ignore, before;
		memset(&ignore, 0, sizeof ignore); ignore.sa_handler = SIG_IGN;
		int restored = !sigaction(SIGPIPE, &ignore, &before);
		(void)record(commands[i], '-');                 /* whatever happened, the command runs */
		if (restored) sigaction(SIGPIPE, &before, NULL);
		char real[256];
		int n = snprintf(real, sizeof real, "%s/%s%s", seam("FLIP_POWER_REAL_DIR", REAL_DIR), commands[i], REAL_SUFFIX);
		if (n < 0 || (size_t)n >= sizeof real) { errno = ENAMETOOLONG; complain("original command"); return 127; }
		/* Never run ourselves again: a wrong installation must fail once, not loop. */
		struct stat self, target;
		if (!stat("/proc/self/exe", &self) && !stat(real, &target) && self.st_dev == target.st_dev && self.st_ino == target.st_ino) {
			errno = ELOOP; complain("original command is this wrapper"); return 127;
		}
		execv(real, argv);                              /* argv untouched: argv[0] decides what SysV halt does */
		complain("original command");
		return 127;
	}
	if (argc == 3 && !strcmp(argv[1], "--stop") && (argv[2][0] == '0' || argv[2][0] == '1' || argv[2][0] == '6') && !argv[2][1])
		return record("stop", argv[2][0]);
	if (argc == 3 && !strcmp(argv[1], "--request") && action_valid(argv[2]))
		return record(argv[2], '-');
	static const char usage[] = "usage: flip-power-record --stop <0|1|6> | --request <action>; or run as reboot, poweroff, halt, shutdown\n";
	ssize_t ignored = write(2, usage, sizeof usage - 1); (void)ignored;
	return 2;
}

/* vortex-adb-gadget: ADB beside the serial console on the USB gadget the initramfs made (vortex-adbd.service).
 *
 * It runs adbd, puts it into the gadget and replaces it when its USB connection ends. That replacement is needed on
 * every unplug, bus reset or loose cable: Debian's adbd 34.0.5 waits for its USB worker thread with
 * pthread_kill(thread, 0) until that returns ESRCH, and since glibc 2.34 it returns 0 for a thread that has ended and
 * is not joined yet, so adbd never opens the USB function again. Killing it closes the function; the kernel then
 * unbinds the gadget, and binding it again makes the computer see a working one.
 *
 * Nothing here runs on a timer while things are well: it sleeps on the end of that worker thread (a pidfd), the USB
 * controller's state attribute and signals. When adbd cannot be used at all the gadget carries the serial console alone
 * while it retries. SIGTERM: adbd ends, the serial console stays.
 *
 * It also carries what Settings > Bluetooth & USB and Network > Hotspot & tethering switches on (flip-usb): files of the phone (MTP, by umtprd) and the phone's
 * network (usb0, for USB networking and for tethering; what goes over it is flip-usb's). It is one program because the kernel unbinds the
 * whole gadget when any program that serves a function of it ends: umtprd is started and replaced together with adbd.
 * A switch is a file in WANTED, read at every start; SIGHUP starts again. What cannot be had is left out, and ADB and the
 * serial console go on without it; the file CARRIED says what the gadget has. */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/prctl.h>
#include <sys/signalfd.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#ifndef PIDFD_THREAD
#define PIDFD_THREAD O_EXCL		/* Linux 6.9 */
#endif

#define GADGET "/config/usb_gadget/vortexdiag/"
#define FFS "/dev/usb-ffs/adb"
#define MTP_FFS "/dev/usb-ffs/mtp"
#define NETWORK GADGET "functions/ncm.usb0"
#define WANTED "/run/vortex-usb/"
#define CARRIED WANTED "carried"
#define MTP_PROGRAM "/usr/local/sbin/umtprd"
#define MTP_LOG "/run/vortex-umtprd.log"
#define SHARED_FILES "/var/lib/flip/media"	/* umtprd runs as their owner */
#define RUNTIME "/opt/vortex-adbd/"
#define ADBD_LOG "/run/vortex-adbd.log"

enum {
	START_MS = 10000,	/* adbd opens the function in about 0.1 s */
	WORKER_MS = 1500,	/* configured by the computer, but adbd has not started its worker */
	LOOK_MS = 50,		/* between two looks for something that cannot be waited for */
	RETRY_MAX_MS = 60000,
	EXTRA_MS = 1000,	/* umtprd opens its function in a few ms */
	EXTRA_FAILURES = 3,	/* then it is left out until the switch is used again */
	STEADY_MS = 60000,	/* umtprd that ran this long did not fail at its start */
};

/* The functions, in the order the gadget has them: it gives the interfaces their numbers and endpoints. */
enum { ADB = 1, SERIAL = 2, MTP = 4, NET = 8 };
static const struct {
	int bit;
	const char *name, *word;	/* word: what CARRIED says */
	const char *wanted[2];		/* the switches in WANTED that ask for it */
} functions[] = {
	{ ADB, "ffs.adb", NULL, { NULL } }, { SERIAL, "acm.usb0", NULL, { NULL } },
	{ MTP, "ffs.mtp", "file-transfer", { WANTED "file-transfer" } },
	{ NET, "ncm.usb0", "network", { WANTED "networking", WANTED "tethering" } },
};
enum { FUNCTIONS = sizeof(functions) / sizeof(*functions) };

static char controller[128];
static int state_fd = -1, signal_fd = -1, worker_fd = -1;
static pid_t adbd, umtprd;
static int extra_failures[FUNCTIONS], reload;
static long umtprd_since;

static void say(const char *format, ...)
{
	va_list args;

	va_start(args, format);
	vprintf(format, args);
	va_end(args);
	putchar('\n');
	fflush(stdout);
}

static long now_ms(void)
{
	struct timespec now;

	clock_gettime(CLOCK_BOOTTIME, &now);
	return now.tv_sec * 1000L + now.tv_nsec / 1000000;
}

static int read_line(int fd, char *out, size_t size)
{
	ssize_t got = pread(fd, out, size - 1, 0);

	if (got < 0)
		return -1;
	out[got] = 0;
	out[strcspn(out, "\n")] = 0;
	return 0;
}

static int read_file(const char *path, char *out, size_t size)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC), result;

	if (fd < 0)
		return -1;
	result = read_line(fd, out, size);
	close(fd);
	return result;
}

static int find_controller(void)
{
	char path[256];
	struct dirent *entry;
	DIR *directory = opendir("/sys/class/udc");

	while (directory && (entry = readdir(directory)))
		if (entry->d_name[0] != '.')
			snprintf(controller, sizeof(controller), "%.*s", (int)sizeof(controller) - 1, entry->d_name);
	if (directory)
		closedir(directory);
	if (!controller[0])
		return -1;
	snprintf(path, sizeof(path), "/sys/class/udc/%s/state", controller);
	state_fd = open(path, O_RDONLY | O_CLOEXEC);
	return state_fd < 0 ? -1 : 0;
}

/* A read is also what arms the next poll of the attribute. */
static int configured(void)
{
	char state[32];

	return !read_line(state_fd, state, sizeof(state)) && !strcmp(state, "configured");
}

static int bind_gadget(const char *name)
{
	int fd = open(GADGET "UDC", O_WRONLY | O_CLOEXEC), error = 0;

	if (fd < 0)
		return -1;
	if (dprintf(fd, "%s\n", name) < 0)
		error = errno;
	close(fd);
	errno = error;
	return error ? -1 : 0;
}

static int write_file(const char *path, const char *text)
{
	int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644), result;

	if (fd < 0)
		return -1;
	result = write(fd, text, strlen(text)) == (ssize_t)strlen(text) ? 0 : -1;
	close(fd);
	return result;
}

static int linked(int function)
{
	char link[128];
	struct stat info;

	snprintf(link, sizeof(link), GADGET "configs/c.1/%s", functions[function].name);
	return !lstat(link, &info);
}

/* Bind the gadget with these functions. The kernel has unbound it already when a program that served one ended. */
static int set_gadget(int mask)
{
	char bound[128] = "", link[128], target[128], text[64] = "";
	int same = 1, product;

	for (int i = 0; i < FUNCTIONS; i++)
		same &= linked(i) == !!(mask & functions[i].bit);
	read_file(GADGET "UDC", bound, sizeof(bound));
	if (bound[0] && same && !(mask & ADB))
		return 0;
	if (bound[0] && bind_gadget("") && errno != ENODEV)
		return -1;
	/* All of them again, so that the same functions always have the same numbers */
	for (int i = 0; i < FUNCTIONS && !same; i++) {
		snprintf(link, sizeof(link), GADGET "configs/c.1/%s", functions[i].name);
		if (unlink(link) && errno != ENOENT)
			return -1;
	}
	for (int i = 0; i < FUNCTIONS; i++) {
		if (!(mask & functions[i].bit))
			continue;
		snprintf(link, sizeof(link), GADGET "configs/c.1/%s", functions[i].name);
		snprintf(target, sizeof(target), GADGET "functions/%s", functions[i].name);
		if (!same && symlink(target, link))
			return -1;
		if (functions[i].word)
			snprintf(text + strlen(text), sizeof(text) - strlen(text), "%s\n", functions[i].word);
	}
	/* Windows keeps the driver of an interface number by the product: another set of functions is another product. Not
	 * 201d: libmtp knows it as an Android phone and resets the whole USB connection whenever a program closes it */
	product = mask & MTP ? (mask & NET ? 0x2020 : 0x201f) : mask & NET ? 0x201e : 0x201c;
	snprintf(link, sizeof(link), "0x%04x\n", product);
	if (write_file(GADGET "idProduct", link))
		return -1;
	if (bind_gadget(controller))
		return -1;
	write_file(CARRIED, text);
	return 0;
}

static int prepare(void)
{
	mkdir(WANTED, 0755);
	if (mkdir(GADGET "functions/ffs.adb", 0755) && errno != EEXIST)
		return -1;
	mkdir("/dev/usb-ffs", 0755);
	mkdir(FFS, 0755);
	if (!access(FFS "/ep0", F_OK))
		return 0;	/* mounted already. Never open it here: closing it again would unbind the gadget */
	return mount("adb", FFS, "functionfs", 0, NULL);
}

/* The same address at both ends on every start: the computer knows the network again. Made from the phone's own id. */
static void network_address(const char *attribute, int side)
{
	char id[64] = "", text[24];
	unsigned long long hash = 14695981039346656037ULL + side;

	read_file("/etc/machine-id", id, sizeof(id));
	for (const char *c = id; *c; c++)
		hash = (hash ^ (unsigned char)*c) * 1099511628211ULL;
	snprintf(text, sizeof(text), "02:%02x:%02x:%02x:%02x:%02x", (int)(hash >> 8 & 255), (int)(hash >> 16 & 255),
		 (int)(hash >> 24 & 255), (int)(hash >> 32 & 255), (int)(hash >> 40 & 255));
	write_file(attribute, text);
}

/* usb0 exists as long as the function's folder does: only while a switch asks for it. */
static int prepare_network(void)
{
	if (mkdir(NETWORK, 0755))
		return errno == EEXIST ? 0 : -1;
	network_address(NETWORK "/dev_addr", 0);
	network_address(NETWORK "/host_addr", 1);
	/* Windows takes its own driver for this function by this name */
	write_file(NETWORK "/os_desc/interface.ncm/compatible_id", "WINNCM");
	if (access(GADGET "os_desc/c.1", F_OK)) {
		bind_gadget("");
		write_file(GADGET "os_desc/b_vendor_code", "0x56");
		write_file(GADGET "os_desc/qw_sign", "MSFT100");
		if (symlink(GADGET "configs/c.1", GADGET "os_desc/c.1") || write_file(GADGET "os_desc/use", "1"))
			say("no Windows name for the network function: %s", strerror(errno));
	}
	return 0;
}

static int prepare_files(uid_t *user, gid_t *group)
{
	char options[64];
	struct stat owner;

	if (stat(SHARED_FILES, &owner) || !owner.st_uid) {
		errno = ENOENT;		/* not made yet, or never by root: a computer must not write as root */
		return -1;
	}
	*user = owner.st_uid;
	*group = owner.st_gid;
	if (mkdir(GADGET "functions/ffs.mtp", 0755) && errno != EEXIST)
		return -1;
	mkdir(MTP_FFS, 0755);
	if (!access(MTP_FFS "/ep0", F_OK))
		return 0;
	snprintf(options, sizeof(options), "uid=%u,gid=%u", owner.st_uid, owner.st_gid);
	return mount("mtp", MTP_FFS, "functionfs", 0, options);
}

static void end_child(pid_t *child)
{
	if (*child > 0) {
		kill(*child, SIGKILL);
		while (waitpid(*child, NULL, 0) < 0 && errno == EINTR)
			;
	}
	*child = 0;
}

static void end_programs(void)
{
	if (worker_fd >= 0)
		close(worker_fd);
	worker_fd = -1;
	end_child(&umtprd);
	end_child(&adbd);
}

static int child_status;		/* of the last child that ended by itself, as wait() gives it */

static int child_ended(pid_t *child)
{
	if (*child > 0 && waitpid(*child, &child_status, WNOHANG) != *child)
		return 0;
	*child = 0;
	return 1;
}

/* What both children need before their exec: a program left behind would keep its USB function from the next one. */
static void enter_child(const char *path)
{
	char old[64];
	sigset_t none;
	int in = open("/dev/null", O_RDONLY), log;

	if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() == 1)
		_exit(126);
	snprintf(old, sizeof(old), "%s.old", path);
	rename(path, old);
	log = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
	if (in < 0 || log < 0 || dup2(in, 0) < 0 || dup2(log, 1) < 0 || dup2(log, 2) < 0)
		_exit(126);
	sigemptyset(&none);
	sigprocmask(SIG_SETMASK, &none, NULL);
}

static void run_adbd(void)
{
	enter_child(ADBD_LOG);
	unsetenv("ADBD_PORT");
	setenv("HOME", "/root", 1);
	setenv("SHELL", "/bin/sh", 1);
	if (chdir("/"))
		_exit(126);
	execl("/lib/ld-linux-armhf.so.3", "ld-linux-armhf.so.3", "--library-path", RUNTIME "lib", RUNTIME "adbd", NULL);
	_exit(127);
}

static void run_umtprd(uid_t user, gid_t group)
{
	enter_child(MTP_LOG);
	umask(0077);
	/* The files' owner, and nothing more: what the computer names is opened with that user's rights. The kernel
	 * forgets the parent's-death signal when the user changes */
	if (setgroups(0, NULL) || setresgid(group, group, group) || setresuid(user, user, user) ||
	    prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() == 1 || prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || chdir("/"))
		_exit(126);
	execl(MTP_PROGRAM, "umtprd", NULL);
	_exit(127);
}

/* The signal that waits: 1 when asked to end. SIGHUP is only noted. */
static int take_signal(void)
{
	struct signalfd_siginfo info;

	if (read(signal_fd, &info, sizeof(info)) != sizeof(info) || info.ssi_signo == SIGCHLD)
		return 0;
	if (info.ssi_signo != SIGHUP)
		return 1;
	reload = 1;
	return 0;
}

/* Sleep; 1 when asked to end. */
static int wait_ms(int milliseconds)
{
	struct pollfd wait = { .fd = signal_fd, .events = POLLIN };
	long end = now_ms() + milliseconds, left;

	while ((left = end - now_ms()) > 0)
		if (poll(&wait, 1, (int)left) > 0 && take_signal())
			return 1;
	return 0;
}

static void extra_failed(int function, const char *why)
{
	extra_failures[function]++;
	say("%s: %s%s", functions[function].word, why,
	    extra_failures[function] < EXTRA_FAILURES ? "" : "; left out until it is switched on again");
}

/* What is switched on and not given up, made ready up to the binding: their bits, or -1 when asked to end. */
static int start_extras(void)
{
	uid_t user;
	gid_t group;
	int mask = 0;

	for (int i = 0; i < FUNCTIONS; i++) {
		if (!functions[i].word || extra_failures[i] >= EXTRA_FAILURES)
			continue;
		if (access(functions[i].wanted[0], F_OK) && (!functions[i].wanted[1] || access(functions[i].wanted[1], F_OK)))
			continue;
		if (functions[i].bit == NET) {
			if (prepare_network())
				extra_failed(i, strerror(errno));
			else
				mask |= NET;
			continue;
		}
		if (prepare_files(&user, &group) || (umtprd = fork()) < 0) {
			umtprd = 0;
			extra_failed(i, strerror(errno));
			continue;
		}
		if (!umtprd)
			run_umtprd(user, group);
		umtprd_since = now_ms();
		while (access(MTP_FFS "/ep3", F_OK) && umtprd && now_ms() - umtprd_since < EXTRA_MS) {
			if (wait_ms(LOOK_MS / 5))
				return -1;
			child_ended(&umtprd);
		}
		if (umtprd && !access(MTP_FFS "/ep3", F_OK)) {
			mask |= MTP;
		} else {
			end_child(&umtprd);
			extra_failed(i, "umtprd did not open its USB function; see " MTP_LOG);
		}
	}
	return mask;
}

/* Start adbd and bind the gadget with it: 0, -1 when it does not work, 1 when asked to end. What the gadget carries
 * meanwhile (at boot the serial console) stays until adbd has the function open. */
static int start_adb(void)
{
	long end = now_ms() + START_MS;
	int extras;

	adbd = fork();
	if (adbd < 0)
		return -1;
	if (!adbd)
		run_adbd();
	while (access(FFS "/ep1", F_OK) || access(FFS "/ep2", F_OK)) {
		if (child_ended(&adbd) || now_ms() > end) {
			say("adbd did not open its USB function; see " ADBD_LOG);
			return -1;
		}
		if (wait_ms(LOOK_MS / 5))
			return 1;
	}
	extras = start_extras();
	if (extras < 0)
		return 1;
	if (extras && set_gadget(ADB | SERIAL | extras)) {
		for (int i = 0; i < FUNCTIONS; i++)
			if (extras & functions[i].bit)
				extra_failed(i, strerror(errno));
		extras = 0;
		end_child(&umtprd);
	}
	if (!extras && set_gadget(ADB | SERIAL)) {
		say("the gadget cannot be bound with ADB: %s", strerror(errno));
		return -1;
	}
	if (!(extras & NET))
		rmdir(NETWORK);		/* and usb0 with it */
	return 0;
}

/* The thread that serves the USB connection; adbd starts it when the computer has configured the gadget. */
static int find_worker(void)
{
	char path[64], name[32];
	struct dirent *entry;
	DIR *directory;
	int fd = -1;

	snprintf(path, sizeof(path), "/proc/%d/task", adbd);
	directory = opendir(path);
	while (directory && fd < 0 && (entry = readdir(directory))) {
		int thread = atoi(entry->d_name);

		snprintf(path, sizeof(path), "/proc/%d/task/%d/comm", adbd, thread);
		if (thread <= 0 || read_file(path, name, sizeof(name)) || strcmp(name, "UsbFfs-worker"))
			continue;
		fd = (int)syscall(SYS_pidfd_open, thread, PIDFD_THREAD);
		if (fd < 0 && errno != ESRCH)
			say("cannot watch adbd's worker: %s", strerror(errno));
	}
	if (directory)
		closedir(directory);
	return fd;
}

/* 1 when umtprd has ended: one more failure of it */
static int umtprd_ended(void)
{
	char why[64];

	if (!umtprd || !child_ended(&umtprd))
		return 0;
	if (now_ms() - umtprd_since > STEADY_MS)
		extra_failures[2] = 0;
	snprintf(why, sizeof(why), "umtprd ended (%s %d)", WIFSIGNALED(child_status) ? "signal" : "exit status",
		 WIFSIGNALED(child_status) ? WTERMSIG(child_status) : WEXITSTATUS(child_status));
	extra_failed(2, why);
	return 1;
}

/* Until adbd has to be replaced (0: it had a connection, -1: it never got one) or the service ends (1). */
static int watch_adb(void)
{
	long since = 0;

	for (;;) {
		struct pollfd wait[] = {
			{ .fd = signal_fd, .events = POLLIN },
			{ .fd = state_fd, .events = POLLPRI },
			{ .fd = worker_fd, .events = POLLIN },
		};
		int timeout = -1;

		if (worker_fd < 0) {
			if (!configured()) {
				since = 0;
			} else if ((wait[2].fd = worker_fd = find_worker()) < 0) {
				if (!since)
					since = now_ms();
				else if (now_ms() - since > WORKER_MS)
					return -1;
				timeout = LOOK_MS;
			}
		} else {
			configured();
		}
		if (poll(wait, 3, timeout) < 0 && errno != EINTR)
			return -1;
		if (wait[0].revents && take_signal())
			return 1;
		if (reload)
			return 0;
		if (umtprd_ended())
			return 0;
		if (child_ended(&adbd) || (worker_fd >= 0 && wait[2].revents)) {
			/* A program's end takes the USB connection down a moment before the program can be waited for */
			if (umtprd && wait_ms(LOOK_MS))
				return 1;
			umtprd_ended();
			return worker_fd >= 0 ? 0 : -1;
		}
	}
}

int main(void)
{
	sigset_t handled;
	int failures = 0;

	sigemptyset(&handled);
	sigaddset(&handled, SIGCHLD);
	sigaddset(&handled, SIGHUP);
	sigaddset(&handled, SIGTERM);
	sigaddset(&handled, SIGINT);
	sigprocmask(SIG_BLOCK, &handled, NULL);
	signal_fd = signalfd(-1, &handled, SFD_CLOEXEC | SFD_NONBLOCK);
	if (signal_fd < 0 || find_controller() || prepare()) {
		say("no USB function for ADB: %s", strerror(errno));
		return 1;
	}
	for (;;) {
		long began = now_ms();
		int result;

		if (reload)
			memset(extra_failures, 0, sizeof(extra_failures));
		reload = 0;
		result = start_adb();

		if (!result) {
			say("ADB and the serial console%s%s are on USB (%ld ms)", linked(2) ? ", file transfer" : "",
			    linked(3) ? ", network" : "", now_ms() - began);
			result = watch_adb();
		}
		end_programs();
		if (result > 0)
			break;
		failures = result ? failures + 1 : 0;
		/* Once without a pause: a connection that ends within LOOK_MS looks like none at all */
		if (failures < 2) {
			say("%s: starting again", reload ? "switched" : failures ? "no ADB connection" : "the USB connection ended");
			continue;
		}
		if (set_gadget(SERIAL))
			say("the gadget cannot be bound: %s", strerror(errno));
		say("no ADB connection (%d in a row): the serial console alone for now", failures);
		if (wait_ms(failures > 7 ? RETRY_MAX_MS : 1000 << (failures - 2)))
			break;
	}
	return set_gadget(SERIAL) ? 1 : 0;
}

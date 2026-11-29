// Native replacement for the stock BatteryService's safety shutdown checks.
// No sensor/charger writes. Kernel-origin power_supply events drive sampling.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/netlink.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/epoll.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "flip-device-state.h"
#include "flip-run-file.h"

#ifndef FLIP_BATTERY_POWEROFF
#define FLIP_BATTERY_POWEROFF "/sbin/poweroff"
#endif
#ifndef BATTERY
#define BATTERY "/sys/class/power_supply/battery"
#endif
#ifndef STATUS
#define STATUS "/run/flip-battery-guard.status"
#endif
#ifndef HISTORY
#define HISTORY "/var/lib/flip/battery-last-shutdown.json"
#endif
#ifndef BATTERY_LOCK
#define BATTERY_LOCK "/run/flip-battery-guard.lock"
#endif
#ifndef BATTERY_WAKELOCK
#define BATTERY_WAKELOCK "/sys/power/wake_lock"
#define BATTERY_WAKEUNLOCK "/sys/power/wake_unlock"
#endif

enum reason { SAFE, LOW_LEVEL, LOW_DISCHARGE, LOW_CHARGE, COLD, HOT };
static const char *const reasons[] = {
	"normal", "empty", "low-voltage", "low-voltage-charging", "too-cold", "too-hot"
};
struct sample {
	int present, level, voltage_uv, temp_dc;
    bool charging, supplied, valid;
};
struct guard { unsigned low_count; };
static int discharge_cutoff_uv=3400000,charge_cutoff_uv=3200000;

static long long milliseconds(void)
{
	struct timespec ts;
	clock_gettime(CLOCK_BOOTTIME, &ts);
	return ts.tv_sec * 1000LL + ts.tv_nsec / 1000000;
}

// All fields must be NUL-terminated inside the supplied buffer. This also
// rejects truncated datagrams and avoids strlen beyond a malformed field.
static const char *field(const char *buf, size_t size, const char *key)
{
	size_t k = strlen(key);
	while (size) {
		const char *end = memchr(buf, 0, size);
		if (!end) return NULL;
		size_t n = (size_t)(end - buf);
		if (n > k && !memcmp(buf, key, k) && buf[k] == '=') return buf + k + 1;
		size -= n + 1; buf = end + 1;
	}
	return NULL;
}

static bool number(const char *value, int minimum, int maximum, int *out)
{
	if (!value || !*value) return false;
	char *end;
	errno = 0;
	long n = strtol(value, &end, 10);
	if (errno || *end || end == value || n < minimum || n > maximum) return false;
	*out = (int)n;
	return true;
}

static void threshold_file(const char *path)
{
    FILE *f=fopen(path,"re");if (!f) return;
    char line[512];
    while (fgets(line,sizeof line,f)) {
        char *eq=strchr(line,'=');if (!eq) continue;
        *eq++=0;eq[strcspn(eq,"\r\n")]=0;int mv;
        if (!number(eq,2500,4500,&mv)) continue;
        if (!strcmp(line,"ro.vendor.battery.dischargeVol")) discharge_cutoff_uv=mv*1000;
        else if (!strcmp(line,"ro.vendor.battery.chargeVol")) charge_cutoff_uv=mv*1000;
    }
    fclose(f);
}
static void thresholds(void)
{
    discharge_cutoff_uv=3400000;charge_cutoff_uv=3200000;
    const char *defaults=getenv("FLIP_BATTERY_DEFAULTS"),*runtime=getenv("FLIP_BATTERY_RUNTIME");
    threshold_file(defaults ? defaults:"/etc/android-props.defaults");
    threshold_file(runtime ? runtime:"/run/android-props");
}

static struct sample parse_sample(char *buf, size_t size)
{
	for (size_t i = 0; i < size; i++) if (buf[i] == '\n') buf[i] = 0;
	struct sample s = {0};
	const char *name = field(buf, size, "POWER_SUPPLY_NAME");
	const char *status = field(buf, size, "POWER_SUPPLY_STATUS");
	if (!name || strcmp(name, "battery") || !status) return s;
	if (strcmp(status, "Charging") && strcmp(status, "Discharging") &&
	    strcmp(status, "Full") && strcmp(status, "Not charging") && strcmp(status, "Unknown")) return s;
	s.charging = !strcmp(status, "Charging");
    s.supplied = s.charging || !strcmp(status,"Full");
	s.valid = number(field(buf, size, "POWER_SUPPLY_PRESENT"), 0, 1, &s.present) &&
		number(field(buf, size, "POWER_SUPPLY_CAPACITY"), 0, 100, &s.level) &&
		number(field(buf, size, "POWER_SUPPLY_VOLTAGE_NOW"), 1000000, 6000000, &s.voltage_uv) &&
		// -127C is the kernel's unavailable-sensor sentinel, not extreme cold.
		number(field(buf, size, "POWER_SUPPLY_TEMP"), -1000, 1500, &s.temp_dc);
	return s;
}

static struct sample read_sample(const char *directory)
{
	char path[PATH_MAX], buf[4096];
	if (snprintf(path, sizeof path, "%s/uevent", directory) >= (int)sizeof path)
		return (struct sample){0};
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
	if (fd < 0) return (struct sample){0};
	ssize_t n;
	do { n = read(fd, buf, sizeof buf - 1); } while (n < 0 && errno == EINTR);
	close(fd);
	if (n <= 0 || n == (ssize_t)sizeof buf - 1) return (struct sample){0};
	buf[n] = 0;
	return parse_sample(buf, (size_t)n + 1);
}

static enum reason evaluate(struct guard *g, struct sample s, bool fresh)
{
	if (!s.valid || !s.present) { g->low_count = 0; return SAFE; }
	if (s.temp_dc <= -200) return COLD;
	if (s.temp_dc >= 600) return HOT;
	if (s.charging) {
		g->low_count = 0;
        return s.voltage_uv < charge_cutoff_uv ? LOW_CHARGE : SAFE;
	}
	if (s.level == 0) return LOW_LEVEL;
    if (s.voltage_uv >= discharge_cutoff_uv) g->low_count = 0;
	else if (fresh && g->low_count < 3) g->low_count++;
	return g->low_count >= 3 ? LOW_DISCHARGE : SAFE;
}

static bool kernel_power_event(const char *buf, size_t size, unsigned sender,
			      const struct ucred *credential, int flags)
{
	if (sender || !credential || credential->pid || credential->uid ||
	    (flags & (MSG_TRUNC | MSG_CTRUNC))) return false;
	const char *sub = field(buf, size, "SUBSYSTEM");
	const char *action = field(buf, size, "ACTION");
	return sub && !strcmp(sub, "power_supply") && action &&
		(!strcmp(action, "change") || !strcmp(action, "add") || !strcmp(action, "remove"));
}

static void print_status(FILE *f, struct sample s, struct guard g, enum reason r,
			 bool requested)
{
	fprintf(f, "{\"valid\":%s,\"present\":%d,\"capacity\":%d,\"voltage_uv\":%d,"
		"\"temperature_dC\":%d,\"charging\":%s,\"low_samples\":%u,"
        "\"reason\":\"%s\",\"shutdown_requested\":%s,\"discharge_cutoff_uv\":%d,\"charge_cutoff_uv\":%d}\n",
		s.valid ? "true" : "false", s.present, s.level, s.voltage_uv, s.temp_dc,
        s.charging ? "true" : "false", g.low_count, reasons[r], requested ? "true" : "false",discharge_cutoff_uv,charge_cutoff_uv);
}

static void save_status(const char *path, struct sample s, struct guard g,
			enum reason r, bool requested, bool durable)
{
	char tmp[PATH_MAX];
	if (snprintf(tmp, sizeof tmp, "%s.XXXXXX", path) >= (int)sizeof tmp) return;
	int fd = mkostemp(tmp, O_CLOEXEC);
	if (fd < 0) return;
	FILE *f = fdopen(fd, "w");
	if (!f) { close(fd); unlink(tmp); return; }
	print_status(f, s, g, r, requested);
	int failure = fflush(f);
	if (durable && fsync(fd)) failure = 1;
	if (fclose(f)) failure = 1;
	if (failure || rename(tmp, path)) { unlink(tmp); return; }
	if (durable) {
		char dir[PATH_MAX]; snprintf(dir, sizeof dir, "%s", path);
		char *slash = strrchr(dir, '/');
		if (slash) {
			*slash = 0;
			fd = open(dir, O_DIRECTORY | O_RDONLY | O_CLOEXEC);
			if (fd >= 0) { (void)fsync(fd); close(fd); }
		}
	}
}

static bool request_shutdown(void)
{
	// A killed child can remain uninterruptible in a broken kernel. Never wait
	// without a deadline or spawn a growing pile of replacements behind it.
	static pid_t leftover;
	if (leftover) {
		pid_t reaped = waitpid(leftover, NULL, WNOHANG);
		if (!reaped || (reaped < 0 && errno == EINTR)) return false;
		leftover = 0;
	}
	pid_t p = fork();
	if (p == 0) { execl(FLIP_BATTERY_POWEROFF, "poweroff", (char *)NULL); _exit(127); }
	if (p < 0) return false;
	long long deadline = milliseconds() + 2000;
	int status = 0;
	for (;;) {
		pid_t done = waitpid(p, &status, WNOHANG);
		if (done == p) return WIFEXITED(status) && WEXITSTATUS(status) == 0;
		if (done < 0 && errno != EINTR) return false;
		if (milliseconds() >= deadline) break;
		(void)poll(NULL, 0, 20);
	}
	kill(p, SIGKILL);
	leftover = p;
	pid_t reaped = waitpid(p, NULL, WNOHANG);
	if (reaped == p || (reaped < 0 && errno == ECHILD)) leftover = 0;
	return false;
}

static bool shutdown_wake(bool hold)
{
	const char *path = hold ? BATTERY_WAKELOCK : BATTERY_WAKEUNLOCK;
	int fd = open(path, O_WRONLY | O_CLOEXEC | O_NONBLOCK);
	if (fd >= 0) {
		const char name[] = "flip-battery-shutdown";
		ssize_t written = write(fd, name, sizeof name - 1);
		close(fd);
		return written == sizeof name - 1;
	}
	return false;
}

static int watch(bool observe, int duration)
{
	int lock = -1;
	if (!observe) {
		if (geteuid()) { fputs("Root required\n", stderr); return 1; }
		(void)prctl(PR_SET_NAME, "flip-batt-guard", 0, 0, 0);
		lock = flip_run_open(BATTERY_LOCK, O_RDWR, 0600);     /* root's own, never through a link */
		if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB)) return 1;
	}
	int fd = socket(AF_NETLINK, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, NETLINK_KOBJECT_UEVENT);
	if (fd < 0) return 1;
	int yes = 1, bytes = 64 * 1024;
	struct sockaddr_nl address = {.nl_family = AF_NETLINK, .nl_groups = 1};
	if (setsockopt(fd, SOL_SOCKET, SO_PASSCRED, &yes, sizeof yes) ||
	    setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &bytes, sizeof bytes) ||
	    bind(fd, (struct sockaddr *)&address, sizeof address)) { close(fd); return 1; }
	int ep = epoll_create1(EPOLL_CLOEXEC);
	struct epoll_event event = {.events = EPOLLIN | EPOLLWAKEUP, .data.fd = fd};
	if (ep < 0 || epoll_ctl(ep, EPOLL_CTL_ADD, fd, &event)) {
		if (ep >= 0) close(ep);
		close(fd); return 1;
	}
	struct guard g = {0};
	bool pending = true, fresh = true, requested = false;
	long long end = observe ? milliseconds() + duration * 1000LL : LLONG_MAX;
	long long retry = LLONG_MAX;
	bool wake_held = false;
    int previous_supply=-1;
	for (;;) {
		long long now = milliseconds();
		if (observe && now >= end) break;
		if (pending || now >= retry) {
			struct sample s = read_sample(BATTERY);
            if (!observe && s.valid && previous_supply!=(int)s.supplied &&
                !flip_device_publish("charge",s.supplied)) previous_supply=s.supplied;
			enum reason r = evaluate(&g, s, fresh);
			if (!observe && r && !requested && (retry == LLONG_MAX || now >= retry)) {
				wake_held = shutdown_wake(true);
				save_status(HISTORY, s, g, r, false, true);
				requested = request_shutdown();
				save_status(HISTORY, s, g, r, requested, true);
				retry = requested ? LLONG_MAX : milliseconds() + 5000;
			} else if (!r) {
				if (!s.valid && wake_held && !requested) {
					// Lost telemetry after an unaccepted critical shutdown is
					// not proof of recovery. Keep a bounded retry observation.
					retry = milliseconds() + 5000;
				} else {
					retry = LLONG_MAX;
					if (wake_held && !requested) { shutdown_wake(false); wake_held = false; }
				}
			}
			if (observe) { print_status(stdout, s, g, r, false); fflush(stdout); }
			else save_status(STATUS, s, g, r, requested, false);
			pending = fresh = false;
		}
		now = milliseconds();
		long long wait = (end < retry ? end : retry) - now;
		int timeout = wait > INT_MAX ? -1 : wait > 0 ? (int)wait : 0;
		// EPOLLWAKEUP keeps autosleep from racing event handling. No wake lock
		// is held during normal idle; an actual shutdown holds its own lock.
		int ready = epoll_wait(ep, &event, 1, timeout);
		if (ready < 0) { if (errno == EINTR) continue; break; }
		if (!ready) continue;
		if (event.events & EPOLLHUP) break;
		// Consume each battery update separately so the stock three-consecutive
		// low-voltage rule survives a burst; non-battery supply events rescan
		// charging state without inventing an extra battery health sample.
		char buf[8192], control[CMSG_SPACE(sizeof(struct ucred))];
		struct sockaddr_nl from = {0};
		struct iovec iov = {.iov_base = buf, .iov_len = sizeof buf};
		struct msghdr message = {.msg_name = &from, .msg_namelen = sizeof from,
			.msg_iov = &iov, .msg_iovlen = 1, .msg_control = control, .msg_controllen = sizeof control};
		ssize_t n = recvmsg(fd, &message, MSG_DONTWAIT);
		if (n < 0) {
			if (errno == ENOBUFS) pending = true; // rescan; lost events don't count as health updates
			else if (errno != EINTR && errno != EAGAIN) break;
			continue;
		}
		const struct ucred *credential = NULL;
		for (struct cmsghdr *c = CMSG_FIRSTHDR(&message); c; c = CMSG_NXTHDR(&message, c))
			if (c->cmsg_level == SOL_SOCKET && c->cmsg_type == SCM_CREDENTIALS &&
			    c->cmsg_len >= CMSG_LEN(sizeof(struct ucred))) credential = (void *)CMSG_DATA(c);
		if (!kernel_power_event(buf, (size_t)n, from.nl_pid, credential, message.msg_flags)) continue;
		const char *name = field(buf, (size_t)n, "POWER_SUPPLY_NAME");
		pending = true;
		fresh = name && !strcmp(name, "battery");
	}
	if (wake_held && !requested) shutdown_wake(false);
	close(ep); close(fd); if (lock >= 0) close(lock);
	return observe ? 0 : 1;
}

int main(int argc, char **argv)
{
    thresholds();
	if (argc >= 2 && !strcmp(argv[1], "--check") && argc <= 3) {
		struct sample s = read_sample(argc == 3 ? argv[2] : BATTERY);
		struct guard g = {0};
		enum reason r = evaluate(&g, s, true);
		print_status(stdout, s, g, r, false);
		return s.valid ? 0 : 1;
	}
	if (argc == 3 && !strcmp(argv[1], "--observe")) {
		int seconds;
		if (number(argv[2], 1, 60, &seconds)) return watch(true, seconds);
	}
	if (argc == 2 && !strcmp(argv[1], "--watch")) return watch(false, 0);
	fputs("usage: flip-battery-guard --watch | --check [battery-directory] | --observe seconds\n", stderr);
	return 2;
}

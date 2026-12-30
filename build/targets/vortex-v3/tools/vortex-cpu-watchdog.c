/* Feeds the hardware watchdog only while every processor runs: before each feed it moves itself onto each one in turn.
 * A processor that does not come back from its sleep state holds it there, and the watchdog resets the phone. The
 * watchdog of systemd does not see that: PID 1 carries on on the other processors. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/watchdog.h>
#include <sched.h>
#include <signal.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

#define TIMEOUT_S 30
#define FEED_S 10

static volatile sig_atomic_t stop;

static void on_term(int sig)
{
	(void)sig;
	stop = 1;
}

/* An offline processor refuses (EINVAL) and is passed over. */
static int visit_every_cpu(long cpus)
{
	for (long cpu = 0; cpu < cpus; cpu++) {
		cpu_set_t set;

		CPU_ZERO(&set);
		CPU_SET(cpu, &set);
		if (sched_setaffinity(0, sizeof(set), &set) && errno != EINVAL)
			return -1;
	}
	return 0;
}

int main(void)
{
	struct sigaction term = { .sa_handler = on_term };
	struct timespec pause = { .tv_sec = FEED_S };
	int timeout = TIMEOUT_S;
	long cpus = sysconf(_SC_NPROCESSORS_CONF);
	int fd;

	sigaction(SIGTERM, &term, NULL);
	sigaction(SIGINT, &term, NULL);
	if (cpus < 1 || mlockall(MCL_CURRENT | MCL_FUTURE) || visit_every_cpu(cpus)) {
		perror("vortex-cpu-watchdog");
		return 1;
	}
	fd = open("/dev/watchdog", O_WRONLY | O_CLOEXEC);
	if (fd < 0 || ioctl(fd, WDIOC_SETTIMEOUT, &timeout)) {
		perror("/dev/watchdog");
		return 1;	/* once open it stays armed: the restart of the service feeds it, or the phone resets */
	}
	while (!stop) {
		if (visit_every_cpu(cpus) || ioctl(fd, WDIOC_KEEPALIVE, 0)) {
			perror("vortex-cpu-watchdog");
			return 1;
		}
		nanosleep(&pause, NULL);
	}
	/* 'V' disarms it on close */
	return write(fd, "V", 1) == 1 && !close(fd) ? 0 : 1;
}

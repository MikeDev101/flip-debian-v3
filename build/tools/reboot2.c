// Forced reboot with an optional bootloader reason. Normal reboots use init.
// Even the forced path gives the live modem a bounded clean power-down first.
#define _GNU_SOURCE
#include <errno.h>
#include <linux/reboot.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <sys/wait.h>
#include <sys/syscall.h>
#include <time.h>
#include <unistd.h>

static long long now_ms(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1000LL + t.tv_nsec / 1000000;
}

static void radio_shutdown(void)
{
	const char *helper = "/usr/local/sbin/flip-radio-shutdown";
	if (access(helper, X_OK)) return; // The rescue ramdisk has no radio stack.
	pid_t child = fork();
	if (!child) { execl(helper, helper, (char *)NULL); _exit(127); }
	if (child < 0) return;
	long long deadline = now_ms() + 24000;
	for (;;) {
		pid_t done = waitpid(child, NULL, WNOHANG);
		if (done == child || (done < 0 && errno != EINTR)) return;
		if (now_ms() >= deadline) break;
		poll(NULL, 0, 50);
	}
	kill(child, SIGKILL); // Never let a broken helper prevent rescue reboot.
}

int main(int argc, char **argv)
{
	radio_shutdown();
	sync();
	if (argc > 1)
		syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
			LINUX_REBOOT_CMD_RESTART2, argv[1]);
	else
		syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
			LINUX_REBOOT_CMD_RESTART, NULL);
	perror("reboot");
	return 1;
}

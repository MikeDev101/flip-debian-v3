/* SPDX-License-Identifier: GPL-2.0-only */
/* Issue LINUX_REBOOT_CMD_RESTART2 with an explicit target string (e.g. "bootloader"). */
#define _GNU_SOURCE
#include <errno.h>
#include <linux/reboot.h>
#include <stdio.h>
#include <string.h>
#include <sys/syscall.h>
#include <unistd.h>

int main(int argc, char **argv)
{
	const char *arg = (argc > 1 && argv[1][0]) ? argv[1] : "bootloader";

	sync();
	if (syscall(SYS_reboot, LINUX_REBOOT_MAGIC1, LINUX_REBOOT_MAGIC2,
		    LINUX_REBOOT_CMD_RESTART2, arg) < 0) {
		fprintf(stderr, "vortex-restart2(%s) failed: %s\n", arg, strerror(errno));
		return 1;
	}
	return 0;
}

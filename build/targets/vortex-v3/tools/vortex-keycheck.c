/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Check whether KEY_VOLUMEUP or KEY_UP is currently held on /dev/input/event*.
 * Exits 0 if held (enter unified native recovery), 1 otherwise (~1 ms overhead).
 */
#include <fcntl.h>
#include <linux/input.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

static int key_is_down(const unsigned char *bits, int code)
{
	return (bits[code / 8] & (1 << (code % 8))) != 0;
}

int main(void)
{
	unsigned char bits[(KEY_MAX + 7) / 8];

	for (int i = 0; i < 8; i++) {
		char path[32];
		int fd;

		snprintf(path, sizeof(path), "/dev/input/event%d", i);
		fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
		if (fd < 0)
			continue;
		memset(bits, 0, sizeof(bits));
		if (ioctl(fd, EVIOCGKEY(sizeof(bits)), bits) >= 0) {
			if (key_is_down(bits, KEY_VOLUMEUP) ||
			    key_is_down(bits, KEY_UP)) {
				close(fd);
				return 0;
			}
		}
		close(fd);
	}
	return 1;
}

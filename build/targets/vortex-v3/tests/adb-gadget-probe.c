/* The computer's side of test-adb-gadget.sh: says hello to adbd over USB as adb does.
 *   adb-gadget-probe hello MS   wait up to MS for adbd's answer; prints how long it took
 *   adb-gadget-probe reset      a bus reset, as "adb reconnect" or a renegotiating port makes */
#include <dirent.h>
#include <fcntl.h>
#include <linux/usbdevice_fs.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

#define DEVICES "/sys/bus/usb/devices"

static int text(const char *device, const char *name, char *out, size_t size)
{
	char path[600];
	FILE *file;
	int ok;

	snprintf(path, sizeof(path), DEVICES "/%s/%s", device, name);
	if (!(file = fopen(path, "r")))
		return 0;
	ok = fgets(out, size, file) != NULL;
	fclose(file);
	if (ok)
		out[strcspn(out, "\n")] = 0;
	return ok;
}

static unsigned int in, out;	/* the ADB interface's endpoints: the controller picks their numbers */

/* The ADB interface is the first one; vortex-adb-gadget keeps that order. */
static void find_endpoints(const char *device)
{
	char path[600];
	struct dirent *entry;
	DIR *directory;

	in = out = 0;
	snprintf(path, sizeof(path), DEVICES "/%s:1.0", device);
	directory = opendir(path);
	while (directory && (entry = readdir(directory)))
		if (!strncmp(entry->d_name, "ep_", 3)) {
			unsigned int endpoint = strtoul(entry->d_name + 3, NULL, 16);

			*(endpoint & 0x80 ? &in : &out) = endpoint;
		}
	if (directory)
		closedir(directory);
}

static int open_phone(void)
{
	char serial[64], bus[8], number[8], path[64];
	struct dirent *entry;
	DIR *directory = opendir(DEVICES);
	int fd = -1;

	while (directory && fd < 0 && (entry = readdir(directory)))
		if (text(entry->d_name, "serial", serial, sizeof(serial)) && !strcmp(serial, "VORTEXV3-DIAG") &&
		    text(entry->d_name, "busnum", bus, sizeof(bus)) && text(entry->d_name, "devnum", number, sizeof(number))) {
			snprintf(path, sizeof(path), "/dev/bus/usb/%03d/%03d", atoi(bus), atoi(number));
			fd = open(path, O_RDWR);
			find_endpoints(entry->d_name);
		}
	if (directory)
		closedir(directory);
	return fd;
}

static int bulk(int fd, unsigned int endpoint, void *data, unsigned int length)
{
	struct usbdevfs_bulktransfer transfer = { .ep = endpoint, .len = length, .timeout = 300, .data = data };

	return ioctl(fd, USBDEVFS_BULK, &transfer);
}

static int hello(void)
{
	static const char banner[] = "host::probe";
	uint32_t message[6] = { 0x4e584e43, 0x01000001, 256 * 1024, sizeof(banner), 0, 0x4e584e43 ^ 0xffffffff };
	uint32_t answer[6] = { 0 };
	static char rest[4096];
	int interface = 0, fd = open_phone(), ok = 0, tries;

	if (fd < 0)
		return 0;
	if (!in || !out) {
		close(fd);
		return 0;
	}
	for (size_t i = 0; i < sizeof(banner); i++)
		message[4] += (unsigned char)banner[i];
	if (!ioctl(fd, USBDEVFS_CLAIMINTERFACE, &interface) && bulk(fd, out, message, 24) == 24 &&
	    bulk(fd, out, (void *)banner, sizeof(banner)) == sizeof(banner))
		for (tries = 0; tries < 3 && !ok; tries++)	/* AUTH or CNXN */
			ok = bulk(fd, in, answer, 24) == 24 && (answer[0] == 0x48545541 || answer[0] == 0x4e584e43);
	/* All of it: what is left unread is what the next hello would get, and adbd may end the connection over it */
	if (ok && answer[3] && answer[3] <= sizeof(rest))
		bulk(fd, in, rest, answer[3]);
	close(fd);
	return ok;
}

static long now(void)
{
	struct timespec t;

	clock_gettime(CLOCK_MONOTONIC, &t);
	return t.tv_sec * 1000L + t.tv_nsec / 1000000;
}

int main(int argc, char **argv)
{
	long start = now();

	if (argc == 2 && !strcmp(argv[1], "reset")) {
		int fd = open_phone();

		return fd < 0 || ioctl(fd, USBDEVFS_RESET, 0) < 0;
	}
	if (argc != 3 || strcmp(argv[1], "hello"))
		return 2;
	while (now() - start < atol(argv[2])) {
		if (hello()) {
			printf("%ld\n", now() - start);
			return 0;
		}
		usleep(20000);
	}
	return 1;
}

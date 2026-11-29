// stpbt-vhci: bridge MediaTek's Bluetooth controller (combo chip over STP, H4 framed) to the kernel's virtual
// HCI driver /dev/vhci, so BlueZ sees a normal hciN.
//
//   stpbt-vhci CONTROLLER VHCI       each one a path or fd:N (an inherited descriptor)
//
// In service the controller is fd:3, handed over by flip-bt-chip after the stock firmware configuration
// (it owns opening and closing the controller; this bridge never opens /dev/stpbt itself then).
// controller -> vhci: a byte stream; reassemble H4 packets and write each complete packet to vhci.
// vhci -> controller: vhci returns one H4 packet per read; forward it unchanged.
// The controller descriptor is non-blocking (the stock library opens it that way): writes wait for room.
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "h4.h"

#define HCI_VENDOR_PKT 0xff
#define HCI_PRIMARY 0x00
#define WRITE_WAIT_MS 2000

static int verbose;

static int write_all(int fd, const uint8_t *b, size_t n)
{
	while (n) {
		ssize_t w = write(fd, b, n);
		if (w < 0) {
			if (errno == EINTR) continue;
			if (errno != EAGAIN) return -1;
			struct pollfd p = { .fd = fd, .events = POLLOUT };
			int r = poll(&p, 1, WRITE_WAIT_MS);
			if (r == 0) { errno = ETIMEDOUT; return -1; }
			if (r < 0 && errno != EINTR) return -1;
			continue;
		}
		b += w; n -= (size_t)w;
	}
	return 0;
}

/* "fd:N" names an inherited descriptor; anything else is a path to open. */
static int endpoint(const char *spec, int flags)
{
	if (!strncmp(spec, "fd:", 3)) {
		char *end;
		long fd = strtol(spec + 3, &end, 10);
		if (end == spec + 3 || *end || fd < 0 || fd > 1023 || fcntl((int)fd, F_GETFD) < 0) { errno = EBADF; return -1; }
		return (int)fd;
	}
	return open(spec, flags);
}

static int to_vhci(void *ctx, const uint8_t *pkt, size_t len)
{
	int vfd = *(int *)ctx;
	if (verbose) fprintf(stderr, "< type %u len %zu\n", pkt[0], len);
	if (write_all(vfd, pkt, len)) { perror("vhci write"); return 1; }
	return 0;
}

int main(int argc, char **argv)
{
	if (argc != 3) { fprintf(stderr, "usage: stpbt-vhci CONTROLLER VHCI   (a path or fd:N each)\n"); return 2; }
	verbose = getenv("STPBT_VERBOSE") != NULL;
	signal(SIGPIPE, SIG_IGN);

	int sfd = endpoint(argv[1], O_RDWR | O_NOCTTY | O_CLOEXEC);
	if (sfd < 0) { perror(argv[1]); return 1; }
	int vfd = endpoint(argv[2], O_RDWR | O_CLOEXEC);
	if (vfd < 0) { perror(argv[2]); return 1; }
	uint8_t create[2] = { HCI_VENDOR_PKT, HCI_PRIMARY };   /* ask vhci for a primary controller */
	if (write(vfd, create, 2) != 2) { perror("vhci create"); return 1; }
	fprintf(stderr, "stpbt-vhci: bridging %s <-> %s\n", argv[1], argv[2]);

	static struct h4_reader controller;
	uint8_t in[4096];
	struct pollfd p[2] = { { .fd = sfd, .events = POLLIN }, { .fd = vfd, .events = POLLIN } };
	for (;;) {
		if (poll(p, 2, -1) < 0) { if (errno == EINTR) continue; perror("poll"); return 1; }
		if (p[1].revents & POLLIN) {                       /* host -> controller */
			ssize_t n = read(vfd, in, sizeof in);
			if (n <= 0) { if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue; perror("vhci read"); return 1; }
			if (in[0] == HCI_VENDOR_PKT) {
				if (verbose) fprintf(stderr, "vhci: controller index %u\n", n >= 4 ? in[2] | (in[3] << 8) : 0);
			} else {
				if (verbose) fprintf(stderr, "> type %u len %zd\n", in[0], n);
				if (write_all(sfd, in, (size_t)n)) { perror("controller write"); return 1; }
			}
		}
		if (p[0].revents & POLLIN) {                       /* controller -> host */
			ssize_t n = read(sfd, in, sizeof in);
			if (n == 0) { fprintf(stderr, "controller closed\n"); return 1; }
			if (n < 0) { if (errno == EINTR || errno == EAGAIN) continue; perror("controller read"); return 1; }
			unsigned long before = controller.dropped;
			if (h4_feed(&controller, in, (size_t)n, to_vhci, &vfd)) return 1;
			if (verbose && controller.dropped != before) fprintf(stderr, "dropped %lu bytes\n", controller.dropped - before);
		}
		if ((p[0].revents | p[1].revents) & (POLLHUP | POLLERR | POLLNVAL)) { fprintf(stderr, "hangup\n"); return 1; }
	}
}

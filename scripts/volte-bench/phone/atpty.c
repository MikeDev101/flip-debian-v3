/* The modem's AT port (a WWAN character device, no terminal) behind a pseudo terminal, for stock programs that set
 * terminal modes on it (gsm0710muxd):  atpty PORT LINK
 * LINK becomes a symbolic link to the terminal. Bytes are passed both ways unchanged until either side closes. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <termios.h>
#include <unistd.h>

static int pass(int from, int to)
{
	char b[4096];
	ssize_t n = read(from, b, sizeof b);

	if (n <= 0)
		return n < 0 && (errno == EINTR || errno == EAGAIN) ? 0 : -1;
	for (ssize_t off = 0; off < n;) {
		ssize_t w = write(to, b + off, n - off);
		if (w < 0 && errno != EINTR)
			return -1;
		off += w > 0 ? w : 0;
	}
	return 0;
}

int main(int argc, char **argv)
{
	struct termios t;
	int port, master;
	char *slave;

	if (argc != 3) {
		fputs("atpty PORT LINK\n", stderr);
		return 2;
	}
	port = open(argv[1], O_RDWR | O_NOCTTY | O_CLOEXEC);
	master = posix_openpt(O_RDWR | O_NOCTTY | O_CLOEXEC);
	if (port < 0 || master < 0 || grantpt(master) || unlockpt(master) || !(slave = ptsname(master))) {
		perror("atpty");
		return 1;
	}
	/* raw from the start: the far end sets its own modes on the slave */
	int s = open(slave, O_RDWR | O_NOCTTY);
	if (s < 0 || tcgetattr(s, &t)) {
		perror(slave);
		return 1;
	}
	cfmakeraw(&t);
	tcsetattr(s, TCSANOW, &t);
	unlink(argv[2]);
	if (symlink(slave, argv[2])) {
		perror(argv[2]);
		return 1;
	}
	printf("%s -> %s\n", argv[2], slave);
	fflush(stdout);
	struct pollfd p[2] = { { port, POLLIN, 0 }, { master, POLLIN, 0 } };
	for (;;) {
		if (poll(p, 2, -1) < 0) {
			if (errno == EINTR)
				continue;
			return 1;
		}
		/* POLLHUP on the master only means the slave has no opener at the moment: s keeps it open */
		if ((p[0].revents & (POLLIN | POLLHUP | POLLERR)) && pass(port, master))
			return 0;
		if ((p[1].revents & POLLIN) && pass(master, port))
			return 0;
	}
}

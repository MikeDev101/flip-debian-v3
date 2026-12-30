/* Host test only, preloaded into obexd: a socket pair's end passes for an RFCOMM connection of 02:00:00:00:00:01. */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <string.h>
#include <sys/socket.h>

struct rfcomm { unsigned short family; unsigned char address[6], channel; };
#define REAL(name) ((__typeof__(name) *)dlsym(RTLD_NEXT, #name))

static int pair(int fd)
{
	struct sockaddr_storage a; socklen_t n = sizeof a;
	return !REAL(getpeername)(fd, (struct sockaddr *)&a, &n) && a.ss_family == AF_UNIX && n == sizeof a.ss_family;
}
static int fill(struct sockaddr *to, socklen_t *n)
{
	struct rfcomm a = {AF_BLUETOOTH, {1, 0, 0, 0, 0, 2}, 9};
	memset(to, 0, *n); memcpy(to, &a, *n < sizeof a ? *n : sizeof a); *n = sizeof a;
	return 0;
}
int getpeername(int fd, __SOCKADDR_ARG to, socklen_t *restrict n) { return pair(fd) ? fill(to.__sockaddr__, n) : REAL(getpeername)(fd, to, n); }
int getsockname(int fd, __SOCKADDR_ARG to, socklen_t *restrict n) { return pair(fd) ? fill(to.__sockaddr__, n) : REAL(getsockname)(fd, to, n); }
int getsockopt(int fd, int level, int name, void *restrict value, socklen_t *restrict n)
{
	if (level == SOL_SOCKET && (name == SO_DOMAIN || name == SO_PROTOCOL) && pair(fd)) {
		*(int *)value = name == SO_DOMAIN ? AF_BLUETOOTH : 3 /* BTPROTO_RFCOMM */;
		return 0;
	}
	return REAL(getsockopt)(fd, level, name, value, n);
}

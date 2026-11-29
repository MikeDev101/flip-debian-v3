/* dnsproxyd for stock (bionic) programs: name lookups as stock netd answers them (DnsProxyListener), served with
 * Debian's resolver. Without it bionic's getaddrinfo, finding no /dev/socket/dnsproxyd, sends its queries to
 * 0.0.0.0:53, this phone, where nothing answers: mnld's EPO download fails in every session
 * (docs/telephony/E-gnss-e911.md). One connection per request, as bionic makes them; each is answered on its own
 * thread so a slow DNS server never holds the property and log sockets.
 *
 * Request (bionic, NUL-terminated, separated by spaces, "^" for an absent string):
 *     getaddrinfo HOST SERVICE AI_FLAGS FAMILY SOCKTYPE PROTOCOL NETID
 * Answer, as netd's SocketClient: the code as three ASCII digits and a NUL, "222" then for each address
 *     BE32 1, BE32 flags, family, socktype, protocol, BE32 length + the sockaddr, BE32 length + the canonical name
 * and BE32 0 at the end; or "401" and BE32 the error (bionic's EAI_ numbers). Any other command: "500" and BE32
 * EAI_FAIL, so the caller fails at once instead of waiting. */
#include <netdb.h>
#include <pthread.h>

enum { DNSPROXY_RESULT = 222, DNSPROXY_FAILED = 401, DNSPROXY_UNKNOWN = 500 };
/* bionic's EAI_ and AI_ numbers (netdb.h of bionic), where glibc's differ */
enum { B_EAI_AGAIN = 2, B_EAI_FAIL = 4, B_EAI_FAMILY = 5, B_EAI_MEMORY = 6, B_EAI_NODATA = 7, B_EAI_NONAME = 8,
	B_EAI_SERVICE = 9, B_EAI_SOCKTYPE = 10, B_EAI_SYSTEM = 11 };
enum { B_AI_PASSIVE = 1, B_AI_CANONNAME = 2, B_AI_NUMERICHOST = 4, B_AI_NUMERICSERV = 8, B_AI_ALL = 0x100,
	B_AI_ADDRCONFIG = 0x400, B_AI_V4MAPPED = 0x800 };

static int dnsproxy_error(int glibc)
{
	switch (glibc) {
	case EAI_AGAIN: return B_EAI_AGAIN;
	case EAI_FAMILY: return B_EAI_FAMILY;
	case EAI_MEMORY: return B_EAI_MEMORY;
#ifdef EAI_NODATA
	case EAI_NODATA: return B_EAI_NODATA;
#endif
	case EAI_NONAME: return B_EAI_NONAME;
	case EAI_SERVICE: return B_EAI_SERVICE;
	case EAI_SOCKTYPE: return B_EAI_SOCKTYPE;
	case EAI_SYSTEM: return B_EAI_SYSTEM;
	default: return B_EAI_FAIL;
	}
}

static int dnsproxy_flags(int bionic)
{
	int f = 0;
	if (bionic & B_AI_PASSIVE) f |= AI_PASSIVE;
	if (bionic & B_AI_CANONNAME) f |= AI_CANONNAME;
	if (bionic & B_AI_NUMERICHOST) f |= AI_NUMERICHOST;
	if (bionic & B_AI_NUMERICSERV) f |= AI_NUMERICSERV;
	if (bionic & B_AI_ALL) f |= AI_ALL;
	if (bionic & B_AI_ADDRCONFIG) f |= AI_ADDRCONFIG;
	if (bionic & B_AI_V4MAPPED) f |= AI_V4MAPPED;
	return f;
}

static int dnsproxy_send(int fd, const void *p, size_t n)
{
	const char *c = p;
	while (n) {
		ssize_t w = send(fd, c, n, MSG_NOSIGNAL);
		if (w < 0 && errno == EINTR) continue;
		if (w <= 0) return -1;
		c += w; n -= (size_t)w;
	}
	return 0;
}
static int dnsproxy_code(int fd, int code)
{
	char b[4] = { (char)('0' + code / 100), (char)('0' + code / 10 % 10), (char)('0' + code % 10), 0 };
	return dnsproxy_send(fd, b, sizeof b);
}
static int dnsproxy_be32(int fd, uint32_t v)
{
	uint32_t n = htonl(v);
	return dnsproxy_send(fd, &n, sizeof n);
}
static int dnsproxy_blob(int fd, const void *p, uint32_t n)
{
	return dnsproxy_be32(fd, n) || (n && dnsproxy_send(fd, p, n));
}

/* the request's words, split in place; "^" is an absent string */
static int dnsproxy_words(char *line, char *word[], int max)
{
	int n = 0;
	for (char *s = strtok(line, " "); s && n < max; s = strtok(NULL, " ")) word[n++] = strcmp(s, "^") ? s : NULL;
	return n;
}

static void dnsproxy_answer(int fd)
{
	char line[1100];
	size_t n = 0;
	long long deadline = monotonic_ms() + 2000;            /* a caller that never finishes its request is dropped */
	while (n < sizeof line - 1) {
		if (read_until(fd, line + n, 1, deadline)) return;
		if (!line[n]) break;
		n++;
	}
	line[n] = 0;
	char *word[9] = { 0 };
	int words = dnsproxy_words(line, word, 9);
	if (words != 8 || !word[0] || strcmp(word[0], "getaddrinfo")) {
		if (!dnsproxy_code(fd, DNSPROXY_UNKNOWN)) dnsproxy_be32(fd, B_EAI_FAIL);
		return;
	}
	int bflags = word[3] ? atoi(word[3]) : 0;
	struct addrinfo hints = { .ai_flags = dnsproxy_flags(bflags), .ai_family = word[4] ? atoi(word[4]) : 0,
		.ai_socktype = word[5] ? atoi(word[5]) : 0, .ai_protocol = word[6] ? atoi(word[6]) : 0 }, *list = NULL;
	int rc = getaddrinfo(word[1], word[2], &hints, &list);
	if (rc) {
		if (!dnsproxy_code(fd, DNSPROXY_FAILED)) dnsproxy_be32(fd, (uint32_t)dnsproxy_error(rc));
		return;
	}
	int bad = dnsproxy_code(fd, DNSPROXY_RESULT);
	for (struct addrinfo *a = list; a && !bad; a = a->ai_next)
		bad = dnsproxy_be32(fd, 1) || dnsproxy_be32(fd, (uint32_t)bflags) || dnsproxy_be32(fd, (uint32_t)a->ai_family)
			|| dnsproxy_be32(fd, (uint32_t)a->ai_socktype) || dnsproxy_be32(fd, (uint32_t)a->ai_protocol)
			|| dnsproxy_blob(fd, a->ai_addr, a->ai_addrlen)
			|| dnsproxy_blob(fd, a->ai_canonname, a->ai_canonname ? (uint32_t)strlen(a->ai_canonname) + 1 : 0);
	if (!bad) dnsproxy_be32(fd, 0);
	freeaddrinfo(list);
}

static void *dnsproxy_thread(void *arg)
{
	int fd = (int)(intptr_t)arg;
	dnsproxy_answer(fd);
	close(fd);
	return NULL;
}

static void dnsproxy_accept(int listener)
{
	int fd = accept4(listener, NULL, NULL, SOCK_CLOEXEC);
	if (fd < 0) return;
	pthread_attr_t attr;
	pthread_t thread;
	pthread_attr_init(&attr);
	pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
	pthread_attr_setstacksize(&attr, 64 * 1024);
	if (pthread_create(&thread, &attr, dnsproxy_thread, (void *)(intptr_t)fd)) {
		dnsproxy_code(fd, DNSPROXY_FAILED);                    /* no thread: answer at once, never hang */
		dnsproxy_be32(fd, B_EAI_MEMORY);
		close(fd);
	}
	pthread_attr_destroy(&attr);
}

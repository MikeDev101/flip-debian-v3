/* TEST-ONLY, for bionic preloads built freestanding against the stock libc.so (the tests/ probes): the stock
 * libraries' own connect(), redirected so /dev/socket/NAME reaches $FLIP_TEST_SOCKETS/NAME; nothing else changes. */
typedef unsigned int size_t;
typedef unsigned int socklen_t;
struct sockaddr_un { unsigned short sun_family; char sun_path[108]; };
extern char *getenv(const char *name);
extern int strcmp(const char *a, const char *b);
extern int strncmp(const char *a, const char *b, size_t n);
extern size_t strlen(const char *s);
extern void *memcpy(void *d, const void *s, size_t n);
extern long syscall(long number, ...);
extern void _exit(int status);

/* 283 = connect (ARM EABI). */
int connect(int fd, const void *address, socklen_t size)
{
	const struct sockaddr_un *unix_address = address;
	const char *directory = getenv("FLIP_TEST_SOCKETS");
	if (directory && unix_address->sun_family == 1 && !strncmp(unix_address->sun_path, "/dev/socket/", 12)) {
		const char *name = unix_address->sun_path + 12;
		size_t length = strlen(directory), rest = strlen(name);
		struct sockaddr_un redirected = { .sun_family = 1 };
		if (length + 1 + rest >= sizeof redirected.sun_path) return -1;
		memcpy(redirected.sun_path, directory, length);
		redirected.sun_path[length] = '/';
		memcpy(redirected.sun_path + length + 1, name, rest + 1);
		return (int)syscall(283, fd, &redirected, (socklen_t)sizeof redirected);
	}
	return (int)syscall(283, fd, address, size);
}

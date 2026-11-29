/* TEST-ONLY bionic preload (tests/test_property_set_arm.py): the stock libc's own __system_property_set of
 * $FLIP_TEST_KEY to $FLIP_TEST_VALUE against a test property service, then __system_property_get of the same key
 * (answered by libpropshim); prints "set=RESULT get=VALUE" and exits before the host executable's main.
 * Built freestanding against the stock libc.so, like libpropshim. */
#include "bionic_test_socket.h"
extern int __system_property_set(const char *name, const char *value);
extern int __system_property_get(const char *name, char *value);
extern int snprintf(char *s, size_t n, const char *format, ...);
extern long write(int fd, const void *buffer, size_t n);

__attribute__((constructor)) static void probe(void)
{
	const char *key = getenv("FLIP_TEST_KEY"), *value = getenv("FLIP_TEST_VALUE");
	char got[92] = "", line[160];
	int set = key && value ? __system_property_set(key, value) : -2;
	if (key) __system_property_get(key, got);
	int length = snprintf(line, sizeof line, "set=%d get=%s\n", set, got);
	if (length > 0) (void)write(1, line, (size_t)length);
	_exit(0);
}

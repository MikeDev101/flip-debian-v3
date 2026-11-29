/* TEST-ONLY bionic preload (tests/test_vendor_log_floor_arm.py): writes a fixed set of records through the stock
 * liblog, with libpropshim answering its level keys, to a test socket instead of /dev/socket/logdw; then exits.
 * Built freestanding against the stock libc.so and liblog.so, like libpropshim. */
#include "bionic_test_socket.h"
extern int __android_log_buf_write(int buffer, int priority, const char *tag, const char *text);

__attribute__((constructor)) static void probe(void)
{
	static const struct { int priority; const char *tag; } records[] = {
		{4, "AT"}, {5, "AT"},              /* stock key I */
		{3, "MTKSST"}, {4, "MTKSST"},      /* stock key D */
		{2, "Unlisted"}, {3, "Unlisted"}, {4, "Unlisted"}, {5, "Unlisted"}, {6, "Unlisted"},
		{5, "Quiet"}, {7, "Quiet"},        /* stock-style S: nothing */
	};
	char text[32];
	for (unsigned i = 0; i < sizeof records / sizeof *records; i++) {
		const char *tag = records[i].tag;
		size_t length = strlen(tag);
		memcpy(text, tag, length);
		text[length] = '/'; text[length + 1] = "??VDIWEFS"[records[i].priority]; text[length + 2] = 0;
		__android_log_buf_write(1 /* radio */, records[i].priority, tag, text);
	}
	__android_log_buf_write(1, 6, "Probe", "done");
	_exit(0);
}

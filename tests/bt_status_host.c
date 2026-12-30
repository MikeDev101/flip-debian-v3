/* The status bar's Bluetooth watcher on the host, under tests/test_bt_status.py: the state is printed at each change. */
#include "../build/gui/bt_status.c"
#include <poll.h>
#include <time.h>
#include <unistd.h>
static int watched = -1;
static plat_fd_cb callback;
long long plat_now_ms(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1000LL + t.tv_nsec / 1000000; }
bool plat_watch_fd(int fd, plat_fd_cb cb, void *user) { (void)user; watched = fd; callback = cb; return true; }
void plat_unwatch_fd(int fd) { if (fd == watched) watched = -1; }
bool bt_operation_active(void) { return access("pairing", F_OK) == 0; }
bool bt_file_moving(void) { return access("file", F_OK) == 0; }
void shell_tick(void)
{
	static int shown = -1;
	static const char *const names[] = {"off", "on", "connected", "busy"};
	if ((int)bt_status() == shown) return;
	shown = (int)bt_status();
	puts(names[shown]); fflush(stdout);
}
int main(void)
{
	for (;;) {
		struct pollfd p = {.fd = watched, .events = POLLIN};
		bt_status_tick(); shell_tick();
		if (poll(&p, 1, 100) > 0 && watched >= 0) callback(watched, p.revents, NULL);
	}
}

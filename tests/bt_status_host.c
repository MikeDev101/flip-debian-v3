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
int bt_handsfree_battery(const char *address) { (void)address; return -1; }
/* what the music and the audio service are told, a line each; what plays comes from the file "plays" */
static bool did(const char *what) { puts(what); fflush(stdout); return true; }
bool plat_audio_control(const char *command) { return did(strtok(strdup(command), "\n")); }
void music_headset_changed(bool plugged) { did(plugged ? "music headset" : "music paused"); }
void media_headset_changed(int jack) { (void)jack; }
bool apps_call_in_progress(void) { return access("call", F_OK) == 0; }
void music_step(bool next) { did(next ? "next" : "previous"); }
void music_step_to(bool plays) { did(plays ? "play" : "pause"); }
bool music_media_button(void) { return did("toggle"); }
bool music_now(struct music_now *now)
{
	FILE *f = fopen("plays", "r");
	*now = (struct music_now){.plays = f, .length_ms = 5000000, .position_ms = 1500};
	if (!f) return false;
	if (fscanf(f, "%255[^\n]\n%255[^\n]", now->title, now->by) < 1) now->title[0] = 0;
	fclose(f);
	return true;
}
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
		if (!access("changed", F_OK)) { unlink("changed"); bt_player_changed(); }
		if (!access("battery", F_OK)) { unlink("battery"); printf("%d%%\n", bt_battery("02:00:00:00:00:01")); fflush(stdout); }
		if (poll(&p, 1, 100) > 0 && watched >= 0) callback(watched, p.revents, NULL);
	}
}

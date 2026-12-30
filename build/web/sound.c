/* The browser's sounds: every stream of flip-sound.so is mixed into one, 48 kHz stereo S16, for the stream of flip-audiod
 * that flip-ui opened. A thread of its own; it sleeps while nothing plays. Without a speaker (a call, an alarm) what is
 * played is let go at its own pace, so that a picture does not stop with it. */
#define _GNU_SOURCE
#include "sound.h"
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define PIECE 480                       /* 10 ms */
#define PIECE_BYTES (PIECE * 4)
#define STREAMS 16
#define GAP_MS 60                       /* a stream that sent nothing for so long is not waited for */
#define QUIET_MS 2000                   /* and none at all: the speaker is given back */
#define AGAIN_MS 1000

static struct stream { int fd; size_t used; long long heard; int16_t samples[PIECE * 2]; } streams[STREAMS];
static int listener = -1, handed[2] = {-1, -1};
static void (*say)(enum sound_said);

static long long now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec * 1000LL + t.tv_nsec / 1000000; }
static bool whole(const struct stream *s) { return s->used == PIECE_BYTES; }
static void leave(struct stream *s) { close(s->fd); s->fd = -1; s->used = 0; }
static void take(struct stream *s, long long at)
{
	ssize_t n = recv(s->fd, (char *)s->samples + s->used, PIECE_BYTES - s->used, MSG_DONTWAIT);
	if (n > 0) { s->used += (size_t)n; s->heard = at; }
	else if (!n || (errno != EAGAIN && errno != EINTR)) leave(s);
}
static void mix(int16_t *out)
{
	int32_t sum[PIECE * 2] = {0};
	for (int i = 0; i < STREAMS; i++) {
		struct stream *s = &streams[i];
		if (s->fd < 0 || !s->used) continue;
		for (size_t k = 0; k < s->used / 2; k++) sum[k] += s->samples[k];
		s->used = 0;
	}
	for (int k = 0; k < PIECE * 2; k++) out[k] = (int16_t)(sum[k] > 32767 ? 32767 : sum[k] < -32768 ? -32768 : sum[k]);
}
static void *run(void *unused)
{
	(void)unused;
	int speaker = -1; bool ready = false, playing = false;
	size_t left = 0; int16_t piece[PIECE * 2];
	char words[256]; size_t heard = 0;
	long long last = 0, asked = 0, dropped = 0;
	for (;;) {
		long long at = now(); bool waiting = false, any = false;
		struct pollfd p[STREAMS + 3] = {{listener, POLLIN, 0}, {handed[0], POLLIN, 0}, {speaker, POLLIN, 0}};
		for (int i = 0; i < STREAMS; i++) {
			struct stream *s = &streams[i];
			p[i + 3] = (struct pollfd){s->fd, whole(s) ? 0 : POLLIN, 0};
			if (s->fd < 0) continue;
			if (whole(s)) any = true;                       /* however long nobody took it */
			else waiting |= at - s->heard < GAP_MS;
		}
		bool mixes = any && !waiting;
		if (speaker >= 0 && ready && (left || mixes)) p[2].events |= POLLOUT;
		/* asleep without an end only when nothing plays */
		int wait = !playing ? -1 : waiting ? GAP_MS : speaker < 0 || !ready ? 10 : any ? -1 : QUIET_MS;
		if (poll(p, STREAMS + 3, wait) < 0 && errno != EINTR) return NULL;
		at = now();
		if (p[0].revents & POLLIN) {
			int fd = accept4(listener, NULL, NULL, SOCK_CLOEXEC), i = 0;
			while (i < STREAMS && streams[i].fd >= 0) i++;
			if (fd >= 0 && i < STREAMS) streams[i] = (struct stream){.fd = fd}; else if (fd >= 0) close(fd);
		}
		if (p[1].revents & POLLIN) {
			int fd;
			if (read(handed[0], &fd, sizeof fd) == sizeof fd) {
				if (speaker >= 0) close(speaker);
				speaker = fd; ready = false; left = heard = 0;
				if (fd < 0) asked = at;
			}
			continue;
		}
		for (int i = 0; i < STREAMS; i++) if (streams[i].fd >= 0 && p[i + 3].revents) {
			struct stream *s = &streams[i];
			if (whole(s)) { if (p[i + 3].revents & (POLLHUP | POLLERR)) s->heard = at; } else take(s, at);
			if (s->used && s->heard == at) {
				if (!playing) { playing = true; asked = at; dropped = at; say(SOUND_BEGINS); }
				last = at;
			}
		}
		if (p[2].revents & (POLLIN | POLLHUP | POLLERR)) {                /* READY, PLAYING, or its end */
			ssize_t n = recv(speaker, words + heard, sizeof words - 1 - heard, MSG_DONTWAIT);
			if (n > 0) {
				heard += (size_t)n; words[heard] = 0;
				if (strstr(words, "READY")) ready = true;
				if (strstr(words, "ERROR") || heard == sizeof words - 1) n = 0;
				else if (ready) heard = 0;
			}
			if (!n || (n < 0 && errno != EAGAIN && errno != EINTR)) { close(speaker); speaker = -1; ready = false; left = heard = 0; asked = at; }
		}
		if (speaker >= 0 && ready) {
			if ((p[2].revents & POLLOUT) && !left && mixes) { mix(piece); left = PIECE_BYTES; }
			if ((p[2].revents & POLLOUT) && left) {
				ssize_t n = send(speaker, (char *)piece + PIECE_BYTES - left, left, MSG_NOSIGNAL | MSG_DONTWAIT);
				if (n > 0) left -= (size_t)n;
			}
			dropped = at;
		} else if (playing) {
			if (mixes && at - dropped >= 10) { mix(piece); dropped = at - dropped > 100 ? at : dropped + 10; }
			if (speaker < 0 && at - last < GAP_MS && at - asked >= AGAIN_MS) { asked = at; say(SOUND_WAITS); }
		}
		if (playing && !left && at - last >= QUIET_MS) {
			playing = false;
			if (speaker >= 0) { shutdown(speaker, SHUT_WR); close(speaker); speaker = -1; ready = false; heard = 0; }
			for (int i = 0; i < STREAMS; i++) streams[i].used = 0;
			say(SOUND_OVER);
		}
	}
}
void sound_speaker(int fd)
{
	int room = PIECE_BYTES * 6;
	if (fd >= 0) setsockopt(fd, SOL_SOCKET, SO_SNDBUF, &room, sizeof room);
	if (write(handed[1], &fd, sizeof fd) != sizeof fd && fd >= 0) close(fd);
}
int sound_listen(const char *path, void (*tell)(enum sound_said))
{
	struct sockaddr_un at = {.sun_family = AF_UNIX};
	if (snprintf(at.sun_path, sizeof at.sun_path, "%s", path) >= (int)sizeof at.sun_path) return -1;
	unlink(path);
	for (int i = 0; i < STREAMS; i++) streams[i].fd = -1;
	say = tell;
	listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0);
	if (listener < 0 || bind(listener, (struct sockaddr *)&at, sizeof at) || listen(listener, 8) || pipe2(handed, O_CLOEXEC)) return -1;
	pthread_t thread; sigset_t all, before;
	sigfillset(&all); pthread_sigmask(SIG_SETMASK, &all, &before);          /* the signals are the main loop's */
	int bad = pthread_create(&thread, NULL, run, NULL);
	pthread_sigmask(SIG_SETMASK, &before, NULL);
	return bad ? -1 : 0;
}

/* Watch one file by name, without waking for anything else (docs/platform/gui-wake-sources.md).
 *
 * The file is watched itself while it exists; only while it does not is the nearest existing directory on its path
 * watched, and then only for the next name on that path. A directory such as /run holds files other daemons
 * replace many times a second, and a watch on the directory woke every reader for each of them. A replacement of
 * the file's inode (a rename over it, rotation to ".1", a hard-linked old inode left behind) shows on the watched
 * inode as a move, a deletion or a link-count change (IN_ATTRIB): the name is then looked up again.
 *
 *     struct flip_file_watch w;
 *     int fd = flip_file_watch_open(&w, "/run/flip-modem.events", false);   one inotify descriptor per file
 *     ... when fd is readable:
 *     switch (flip_file_watch_read(&w)) { case FLIP_WATCH_QUIET: nothing of the file; case FLIP_WATCH_CHANGED:
 *     read it again (written, created, replaced or removed); case FLIP_WATCH_FAILED: the watch is lost; the caller
 *     closes it (flip_file_watch_close, or its own close of fd) and reads the file again }
 *     flip_file_watch_close(&w);
 *
 * existing_only: while the file does not exist nothing is watched (no directory); the caller arms it again
 * (flip_file_watch_arm) when it knows the file may have been made, e.g. after its own step that makes it. For a
 * file whose creation only the caller causes, this keeps even renames in a busy directory from waking it.
 *
 * Header only; every function is static. Used by flip-ui (build/gui/platform.c) and flip-mobiled. */
#ifndef FLIP_FILE_WATCH_H
#define FLIP_FILE_WATCH_H
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/inotify.h>
#include <unistd.h>

#define FLIP_WATCH_FILE_EVENTS (IN_CLOSE_WRITE | IN_ATTRIB | IN_MOVE_SELF | IN_DELETE_SELF | IN_DONT_FOLLOW)
#define FLIP_WATCH_DIRECTORY_EVENTS (IN_CREATE | IN_MOVED_TO | IN_MOVE_SELF | IN_DELETE_SELF | IN_ONLYDIR)

enum flip_watch_result { FLIP_WATCH_FAILED = -1, FLIP_WATCH_QUIET = 0, FLIP_WATCH_CHANGED = 1 };

struct flip_file_watch {
	int fd, file, directory;      /* inotify descriptor; watch on the file, or on its nearest existing directory */
	bool existing_only;
	char path[PATH_MAX];
	char name[NAME_MAX + 1];      /* while the directory is watched: the name on the path it waits for */
};

/* Watch the file itself, or else the nearest existing directory on its path for the next name. */
static bool flip_file_watch_arm(struct flip_file_watch *w)
{
	for (unsigned attempt = 0; attempt < 4; attempt++) {
		int watch = inotify_add_watch(w->fd, w->path, FLIP_WATCH_FILE_EVENTS);
		if (watch >= 0) {
			if (w->file >= 0 && w->file != watch) inotify_rm_watch(w->fd, w->file);
			if (w->directory >= 0) inotify_rm_watch(w->fd, w->directory);
			w->file = watch; w->directory = -1;
			return true;
		}
		if (errno != ENOENT) return false;
		if (w->file >= 0) inotify_rm_watch(w->fd, w->file);
		w->file = -1;
		if (w->existing_only) return true;
		char directory[PATH_MAX];
		snprintf(directory, sizeof directory, "%s", w->path);
		for (;;) {                                    /* up the path until a directory exists */
			char *slash = strrchr(directory, '/');
			if (!slash) return false;
			snprintf(w->name, sizeof w->name, "%s", slash + 1);
			if (slash == directory) slash[1] = 0; else *slash = 0;
			int watch = inotify_add_watch(w->fd, directory, FLIP_WATCH_DIRECTORY_EVENTS);
			if (watch >= 0) {
				if (w->directory >= 0 && w->directory != watch) inotify_rm_watch(w->fd, w->directory);
				w->directory = watch;
				break;
			}
			if (errno != ENOENT || slash == directory) return false;
		}
		/* Created between the two calls: the directory watch never reports it. */
		if (access(w->path, F_OK)) return true;
	}
	return false;
}

static void flip_file_watch_close(struct flip_file_watch *w)
{
	if (w->fd >= 0) close(w->fd);
	w->fd = w->file = w->directory = -1;
}

/* Returns the inotify descriptor (to poll for input), or -1. */
static int flip_file_watch_open(struct flip_file_watch *w, const char *path, bool existing_only)
{
	w->file = w->directory = -1; w->name[0] = 0; w->existing_only = existing_only;
	w->fd = -1;
	if (!path || path[0] != '/' || snprintf(w->path, sizeof w->path, "%s", path) >= (int)sizeof w->path) return -1;
	w->fd = inotify_init1(IN_CLOEXEC | IN_NONBLOCK);
	if (w->fd >= 0 && !flip_file_watch_arm(w)) flip_file_watch_close(w);
	return w->fd;
}

/* Reads every pending event. After FLIP_WATCH_FAILED the descriptor is still open: the caller closes it. */
static enum flip_watch_result flip_file_watch_read(struct flip_file_watch *w)
{
	union { char bytes[4096]; struct inotify_event align; } buffer;
	bool failed = w->fd < 0, changed = false, moved = false;
	for (unsigned batch = 0; !failed && batch < 16; ++batch) {
		ssize_t size = read(w->fd, buffer.bytes, sizeof buffer.bytes);
		if (size < 0 && errno == EINTR) continue;
		if (size <= 0) {
			failed = !size || errno != EAGAIN;
			break;
		}
		for (char *at = buffer.bytes; at < buffer.bytes + size;) {
			const struct inotify_event *event = (const void *)at;
			if (event->mask & IN_Q_OVERFLOW) failed = true;
			else if (event->wd == w->file) {
				if (event->mask & IN_CLOSE_WRITE) changed = true;
				if (event->mask & (IN_ATTRIB | IN_MOVE_SELF | IN_DELETE_SELF | IN_IGNORED)) moved = true;
			} else if (event->wd == w->directory) {
				if (event->mask & (IN_MOVE_SELF | IN_DELETE_SELF | IN_IGNORED)) moved = true;   /* look again */
				else if (event->len && !strcmp(event->name, w->name)) moved = true;
			}                       /* else: an old inode's watch going away */
			at += sizeof *event + event->len;
		}
	}
	if (!failed && moved && !flip_file_watch_arm(w)) failed = true;
	if (failed) return FLIP_WATCH_FAILED;
	return changed || moved ? FLIP_WATCH_CHANGED : FLIP_WATCH_QUIET;
}
#endif

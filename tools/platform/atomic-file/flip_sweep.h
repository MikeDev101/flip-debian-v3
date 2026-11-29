/* flip_sweep_stale: the temporary files a writer cut short (a power cut, a crash) left in its folder, removed by its
 * next write (found 2026-11-26 by the power-cut journeys). A writer that names its temporary file at random
 * (mkstemp, a nonce) never meets its leftover again, and each is a full copy of what it was writing: the contacts book
 * as it was, a photo never shown. LEFTOVER(name) says which names are that writer's temporary files; each regular file
 * among them (never through a link) older than SECONDS is unlinked. A live writer's file is seconds old, so a minute
 * leaves every write in progress alone. Header-only: the GUI, the contacts tool and the camera include it. */
#ifndef FLIP_SWEEP_H
#define FLIP_SWEEP_H

#include <dirent.h>
#include <fcntl.h>
#include <stdbool.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static inline void flip_sweep_stale(int dfd, bool (*leftover)(const char *name, void *context), void *context,
                                    int seconds)
{
	int copy = dup(dfd);
	DIR *dir = copy >= 0 ? fdopendir(copy) : NULL;
	if (!dir) { if (copy >= 0) close(copy); return; }
	time_t now = time(NULL);
	for (struct dirent *e; (e = readdir(dir));) {
		struct stat st;
		if (!leftover(e->d_name, context) || fstatat(dfd, e->d_name, &st, AT_SYMLINK_NOFOLLOW) ||
		    !S_ISREG(st.st_mode) || st.st_mtime > now - seconds) continue;
		(void)unlinkat(dfd, e->d_name, 0);
	}
	closedir(dir);
}

#endif

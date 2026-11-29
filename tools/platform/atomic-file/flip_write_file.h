/* Durable replacement of a small file: after any failure or power cut the target is either the complete old
 * content or the complete new content. One implementation for every native program; header only, so using it
 * needs no build change:
 *
 *     #include "flip_write_file.h"
 *     switch (flip_write_file("/etc/flip/theme", "dark\n", 5, 0600)) {
 *     case FLIP_WRITE_OK:          the new content is in place and on disk
 *     case FLIP_WRITE_UNCONFIRMED: the new content IS in place (readers see it now), but the final sync of the
 *                                  directory failed, so it may not survive a power cut; errno says why
 *     case FLIP_WRITE_FAILED:      the target is exactly what it was; errno says why
 *     }
 *
 * What it does: opens the directory once and works relative to that handle; refuses a target that exists and is
 * not a regular file (a symbolic link, a directory, a device); takes a bounded exclusive lock on the directory,
 * so two writers cannot interleave and a staging file found there is known to be left over from an interrupted
 * writer and is removed; creates the staging file exclusively with exactly `mode` (whatever the umask); writes
 * everything (short writes and EINTR are continued); applies the final mode; syncs and closes it; renames it over the target; syncs
 * the directory. Before the rename every failure removes the staging file.
 *
 * It never logs, prints, shows anything, starts a process or waits for entropy. errno is preserved from the
 * call that failed. Limits: size <= FLIP_WRITE_MAX, file name <= FLIP_WRITE_NAME_MAX bytes, lock wait about
 * FLIP_WRITE_LOCK_TRIES * 10 ms (then EBUSY). The staging file is ".<name>.flipw" in the same directory.
 *
 * Tests (tools/platform/atomic-file/test_flip_write_file.c) replace the system calls below by macros and fail
 * each one in turn. */
#ifndef FLIP_WRITE_FILE_H
#define FLIP_WRITE_FILE_H

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <time.h>
#include <unistd.h>

enum flip_write_result { FLIP_WRITE_FAILED = -1, FLIP_WRITE_OK = 0, FLIP_WRITE_UNCONFIRMED = 1 };

#define FLIP_WRITE_MAX (1024 * 1024)
#define FLIP_WRITE_EXPLICIT_MAX (64u * 1024u * 1024u)  /* opt-in bound; legacy API remains1MiB */
#define FLIP_WRITE_NAME_MAX 240         /* also the precision of the staging name's format below */
#ifndef FLIP_WRITE_LOCK_TRIES
#define FLIP_WRITE_LOCK_TRIES 200   /* x 10 ms */
#endif

/* Close without losing the reason we are closing for. */
static inline void flip_write_close_(int fd)
{
	int saved = errno;
	if (fd >= 0) (void)close(fd);
	errno = saved;
}

/* The directory, open and locked: one writer per directory at a time, bounded. Under the lock a staging file can only
 * be a leftover. -1 with errno (EBUSY when the lock stays taken). */
static inline int flip_write_lock_(const char *directory)
{
	int dfd = open(directory, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
	if (dfd < 0) return -1;
	for (int tries = 0; flock(dfd, LOCK_EX | LOCK_NB); tries++) {
		if ((errno != EWOULDBLOCK && errno != EINTR) || tries >= FLIP_WRITE_LOCK_TRIES) {
			if (errno == EWOULDBLOCK || errno == EINTR) errno = EBUSY;
			flip_write_close_(dfd); return -1;
		}
		struct timespec pause = {0, 10 * 1000 * 1000};
		(void)nanosleep(&pause, NULL);
	}
	return dfd;
}

static __attribute__((unused)) enum flip_write_result
flip_write_file_(const char *path, const void *bytes, size_t size, mode_t mode, int preserve, uid_t uid, gid_t gid, size_t limit)
{
	char directory[PATH_MAX], staging[FLIP_WRITE_NAME_MAX + 16];
	const char *name;
	struct stat st;
	int dfd = -1, fd = -1, saved;

	if (!path || (!bytes && size) || size > limit) { errno = size > limit ? EFBIG : EINVAL; return FLIP_WRITE_FAILED; }
	size_t length = strlen(path);
	if (!length || length >= sizeof directory) { errno = ENAMETOOLONG; return FLIP_WRITE_FAILED; }
	name = strrchr(path, '/');
	if (name) {
		size_t n = (size_t)(name - path);
		memcpy(directory, path, n ? n : 1); directory[n ? n : 1] = 0;      /* "/file" lives in "/" */
		name++;
	} else { strcpy(directory, "."); name = path; }
	size_t name_length = strlen(name);
	if (!name_length || !strcmp(name, ".") || !strcmp(name, "..")) { errno = EINVAL; return FLIP_WRITE_FAILED; }
	if (name_length > FLIP_WRITE_NAME_MAX) { errno = ENAMETOOLONG; return FLIP_WRITE_FAILED; }
	snprintf(staging, sizeof staging, ".%.240s.flipw", name);       /* 240: FLIP_WRITE_NAME_MAX, checked above */

	dfd = flip_write_lock_(directory);
	if (dfd < 0) return FLIP_WRITE_FAILED;

	/* The target may be absent or a regular file; anything else is not ours to replace. */
	if (!fstatat(dfd, name, &st, AT_SYMLINK_NOFOLLOW)) {
		if (!S_ISREG(st.st_mode)) { errno = S_ISLNK(st.st_mode) ? ELOOP : S_ISDIR(st.st_mode) ? EISDIR : EINVAL; goto failed; }
        if(preserve)mode=st.st_mode & 07777;
	} else if (errno != ENOENT || preserve) goto failed;

	if (unlinkat(dfd, staging, 0) && errno != ENOENT) goto failed;          /* leftover of an interrupted writer */
	fd = openat(dfd, staging, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, mode & 07777);
	if (fd < 0) goto failed;
	if(preserve){uid=st.st_uid;gid=st.st_gid;}
	if((uid!=(uid_t)-1||gid!=(gid_t)-1) && fchown(fd,uid,gid))goto staged;   /* before publication: never a wrong owner */

	for (size_t done = 0; done < size;) {
		ssize_t n = write(fd, (const char *)bytes + done, size - done);
		if (n < 0) { if (errno == EINTR) continue; goto staged; }
		if (n == 0) { errno = EIO; goto staged; }
		done += (size_t)n;
	}
	/* Ownership and writes may clear set-id bits: final mode is applied last. */
	if (fchmod(fd, mode & 07777)) goto staged;
	while (fsync(fd)) if (errno != EINTR) goto staged;
	saved = close(fd); fd = -1;
	if (saved) goto staged;                                                 /* a failed close can mean lost data */

	if (renameat(dfd, staging, dfd, name)) goto staged;
	/* From here on the new content is in place whatever happens. */
	while (fsync(dfd)) {
		if (errno == EINTR) continue;
		flip_write_close_(dfd);
		return FLIP_WRITE_UNCONFIRMED;
	}
	flip_write_close_(dfd);
	return FLIP_WRITE_OK;

staged:
	saved = errno;
	if (fd >= 0) (void)close(fd);
	(void)unlinkat(dfd, staging, 0);
	errno = saved;
failed:
	flip_write_close_(dfd);
	return FLIP_WRITE_FAILED;
}

/* Explicit bounded opt-in, using the same writer. Reject invalid limits before touching the path or bytes. */
static __attribute__((unused)) enum flip_write_result
flip_write_file_limited(const char *path,const void *bytes,size_t size,mode_t mode,size_t limit)
{
    if(!limit || limit>FLIP_WRITE_EXPLICIT_MAX){errno=EINVAL;return FLIP_WRITE_FAILED;}
    return flip_write_file_(path,bytes,size,mode,0,(uid_t)-1,(gid_t)-1,limit);
}

/* Replace or create with an explicit mode, owned by the caller. */
static __attribute__((unused)) enum flip_write_result
flip_write_file(const char *path,const void *bytes,size_t size,mode_t mode)
{
    return flip_write_file_(path,bytes,size,mode,0,(uid_t)-1,(gid_t)-1,FLIP_WRITE_MAX);
}
/* Replace or create with an explicit mode and owner; (uid_t)-1 / (gid_t)-1 leave that id the caller's.
 * The staging file gets the owner before any byte is written, so the target never has another one. */
static __attribute__((unused)) enum flip_write_result
flip_write_file_owned(const char *path,const void *bytes,size_t size,mode_t mode,uid_t uid,gid_t gid)
{
    return flip_write_file_(path,bytes,size,mode,0,uid,gid,FLIP_WRITE_MAX);
}
/* Existing regular file only; retain its uid, gid and permission bits. This does
 * not retain hard links, xattrs or timestamps. Same publication/error contract. */
static __attribute__((unused)) enum flip_write_result
flip_rewrite_file(const char *path,const void *bytes,size_t size)
{
    return flip_write_file_(path,bytes,size,0,1,(uid_t)-1,(gid_t)-1,FLIP_WRITE_MAX);
}

/* The staging files interrupted writers left in DIRECTORY (".<name>.flipw", regular files, never through a link),
 * removed under the writers' own lock, so none of them is a write in progress. For a program's start: a power cut's
 * staging file otherwise stays until that one name is written again (found 2026-11-28 after the settings power-cut
 * journey). The number removed, or -1 with errno when the directory cannot be opened, locked or read. */
static __attribute__((unused)) int flip_write_sweep(const char *directory)
{
	int dfd = flip_write_lock_(directory), removed = 0;
	if (dfd < 0) return -1;
	int copy = dup(dfd);
	DIR *dir = copy >= 0 ? fdopendir(copy) : NULL;
	if (!dir) { if (copy >= 0) flip_write_close_(copy); flip_write_close_(dfd); return -1; }
	for (struct dirent *e; (e = readdir(dir));) {
		size_t n = strlen(e->d_name);
		struct stat st;
		if (n <= 7 || e->d_name[0] != '.' || strcmp(e->d_name + n - 6, ".flipw") ||
		    fstatat(dfd, e->d_name, &st, AT_SYMLINK_NOFOLLOW) || !S_ISREG(st.st_mode)) continue;
		if (!unlinkat(dfd, e->d_name, 0)) removed++;
	}
	closedir(dir);
	if (removed) while (fsync(dfd) && errno == EINTR) {}
	flip_write_close_(dfd);
	return removed;
}

#endif

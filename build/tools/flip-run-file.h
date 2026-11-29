/* Root's fixed names in /run (docs/platform/privileges.md "Root's names in /run"). /run is a sticky folder
 * other users may create names in, so a name root uses there may already be someone else's link, FIFO or file. Header
 * only; the shell (usr/local/lib/flip/flip-run.sh) and Python (flip_run.py) helpers keep the same rules.
 *
 *   int flip_run_open(const char *path, int flags, mode_t mode)
 *       Open the caller's own regular file at PATH (a lock, a marker), creating it with MODE when absent. Never
 *       follows a link (O_NOFOLLOW) and never waits on a FIFO (O_NONBLOCK while opening, cleared after). An entry
 *       there that is not a regular file of the caller's own user (a link, a FIFO, a socket, another user's file) is
 *       never opened through: it is removed (root may, in a sticky folder) and the file made anew, with one line
 *       "flip-run: PATH: removed: ..." in the kernel log (standard error when that cannot be written). What cannot
 *       be removed (a directory) or keeps coming back is refused: -1, errno EPERM or EAGAIN, logged likewise.
 *       FLAGS: the access mode and O_APPEND/O_TRUNC (applied only after the check); O_CREAT is implied.
 *   bool flip_run_marker(const char *path)
 *       A marker root made: true only for a regular file owned by root (lstat: a link counts as absent, whatever it
 *       names; so does another user's file). Readers decide with this, never with access() or stat(). Silent.
 *   Whole-file content goes through flip_write_file (tools/platform/atomic-file), which refuses a link target.
 *
 * Test seams: FLIP_RUN_SELF (default geteuid()) is whose entry flip_run_open keeps, FLIP_RUN_ROOT (default 0) whose
 * marker counts. Host tests build with -DFLIP_RUN_ROOT=flip_run_env_owner() (and FLIP_RUN_SELF likewise to stand in
 * for another user's file): the test's own uid, or FLIP_TEST_RUN_OWNER. Never set in a phone build. */
#ifndef FLIP_RUN_FILE_H
#define FLIP_RUN_FILE_H

#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <unistd.h>

static inline uid_t flip_run_env_owner(void)
{
	const char *owner = getenv("FLIP_TEST_RUN_OWNER");
	return owner ? (uid_t)strtoul(owner, NULL, 10) : getuid();
}
#ifndef FLIP_RUN_SELF
#define FLIP_RUN_SELF geteuid()
#endif
#ifndef FLIP_RUN_ROOT
#define FLIP_RUN_ROOT 0
#endif

static inline void flip_run_note(const char *path, const char *what)
{
	int saved = errno;
	char line[320];
	int n = snprintf(line, sizeof line, "flip-run: %s: %s\n", path, what);
	if (n > (int)sizeof line - 1) n = (int)sizeof line - 1;
	int kmsg = open("/dev/kmsg", O_WRONLY | O_CLOEXEC | O_NOCTTY);
	if (kmsg < 0 || write(kmsg, line, (size_t)n) != n) { if (write(2, line, (size_t)n) < 0) {} }
	if (kmsg >= 0) close(kmsg);
	errno = saved;
}

static inline __attribute__((unused)) int flip_run_open(const char *path, int flags, mode_t mode)
{
	const int base = (flags & ~(O_CREAT | O_EXCL | O_TRUNC)) | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC | O_NOCTTY;
	for (int tries = 0; tries < 3; tries++) {
		int fd = open(path, base | O_CREAT | O_EXCL, mode);                  /* new: ours by construction */
		if (fd < 0 && errno != EEXIST) return -1;
		if (fd < 0) {
			fd = open(path, base);                                           /* there: checked before use */
			if (fd < 0 && errno == ENOENT) continue;                         /* removed in between */
			struct stat st;
			if (fd >= 0 && (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != (uid_t)(FLIP_RUN_SELF))) {
				close(fd); fd = -1;
			}
			if (fd < 0) {                         /* a link, FIFO, socket or another user's file: never used */
				if (unlink(path) && errno != ENOENT) {
					flip_run_note(path, "refused: not this user's regular file, and it cannot be removed");
					errno = EPERM; return -1;
				}
				flip_run_note(path, "removed: not this user's regular file");
				continue;
			}
		}
		if ((flags & O_TRUNC) && ftruncate(fd, 0)) { close(fd); return -1; }
		if (!(flags & O_NONBLOCK)) (void)fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) & ~O_NONBLOCK);
		if (!(flags & O_CLOEXEC)) (void)fcntl(fd, F_SETFD, 0);
		return fd;
	}
	flip_run_note(path, "refused: replaced again while it was being made");
	errno = EAGAIN;
	return -1;
}

static inline __attribute__((unused)) bool flip_run_marker(const char *path)
{
	struct stat st;
	return !lstat(path, &st) && S_ISREG(st.st_mode) && st.st_uid == (uid_t)(FLIP_RUN_ROOT);
}

#endif

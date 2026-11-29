/* Bounded append-only event journal (REQ-R4): /run/flip-modem.events and its one predecessor.
 *
 * Every record is "<unix-time> <line>\n", written by one write(2) on an O_APPEND descriptor, so records from
 * concurrent writers (flip-rild threads, flip-modemd, the message store) never interleave. When a record would
 * take the journal past FLIP_JOURNAL_LIMIT, the writer renames it to "<path>.1" (replacing the older one) and
 * starts a new journal. All writers take flock(LOCK_EX) on the journal they opened and re-check, under the lock,
 * that the name still points at that inode: a writer that waited while another one retired the journal never
 * appends to (or retires a second time) the inode that is now "<path>.1". A writer that cannot take the lock
 * writes nothing. The retired journal is never written again, so a reader that remembers (device, inode, offset)
 * finishes it from "<path>.1" before it starts on the new journal (build/gui/apps.c, call_store.py). Rotation is
 * one rename(2): a crash or power cut leaves either the old journal or no journal at "<path>" (the next record
 * creates it); the journal lives on tmpfs, so a power cut loses both files anyway.
 * Both files are 0640, radio's: the records name callers (call snapshots), so only their consumers read them: root's,
 * and the GUI (the dialer, a member of group radio as stock's phone process is radio; privileges.md, The GUI). A journal
 * of any other mode (a legacy 0600 one, one made under a wider umask) is set to 0640 under the lock before anything
 * else, so it is never retired wider.
 * Records stay whole: a write that ends short is continued; one that fails (ENOSPC, a writer killed mid-record)
 * can leave a prefix without its newline. Readers never consume a line without its newline, and the next writer,
 * finding the journal not ending with one, starts its record with NUL + newline: the prefix becomes a damaged line
 * that every reader drops (apps.c drops a line holding a NUL; call_store.py never matches one), and the record
 * after it is whole. Nothing is ever cut out of the journal, so no reader's offset can point past its end.
 * The same protocol in Python: build/rootfs-overlay/usr/local/lib/flip/flip_journal.py. */
#ifndef FLIP_JOURNAL_H
#define FLIP_JOURNAL_H
#include "flip-write-all.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#ifndef FLIP_JOURNAL_LIMIT
#define FLIP_JOURNAL_LIMIT (256 * 1024)
#endif
#define FLIP_JOURNAL_RECORD 2048          /* a longer line is cut; the record still ends with its newline */

static int flip_journal_fail(int fd, int error)
{
    close(fd);
    errno = error;
    return -1;
}

/* 0: the whole record is in the journal, on its own line. -1: it is not (the error is in errno); a prefix of it
 * may be left, which the next record ends as a damaged line. */
#define FLIP_JOURNAL_UID 1001              /* radio */
static int flip_journal_append(const char *path, const char *line)
{
    char buffer[2 + FLIP_JOURNAL_RECORD], retired[PATH_MAX], *record = buffer + 2;   /* buffer: NUL, newline, record */
    buffer[0] = 0; buffer[1] = '\n';
    int size = snprintf(record, FLIP_JOURNAL_RECORD, "%lld %s\n", (long long)time(NULL), line);
    if (size < 0 || snprintf(retired, sizeof retired, "%s.1", path) >= (int)sizeof retired) { errno = EINVAL; return -1; }
    if (size >= FLIP_JOURNAL_RECORD) { size = FLIP_JOURNAL_RECORD - 1; record[size - 1] = '\n'; }
    for (int attempt = 0; attempt < 8; attempt++) {
        int fd = open(path, O_RDWR | O_APPEND | O_CREAT | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0640);
        if (fd < 0) return -1;
        struct stat opened, named;
        int locked;
        while ((locked = flock(fd, LOCK_EX)) && errno == EINTR) {}
        if (locked) return flip_journal_fail(fd, errno);
        if (fstat(fd, &opened) || !S_ISREG(opened.st_mode)) return flip_journal_fail(fd, EINVAL);
        if (stat(path, &named) || named.st_dev != opened.st_dev || named.st_ino != opened.st_ino) {
            close(fd); continue;                     /* retired while this writer waited: open the new one */
        }
        if ((opened.st_mode & 0777) != 0640 && fchmod(fd, 0640)) return flip_journal_fail(fd, errno);
        /* The journal belongs to the radio user: the bridge in the stock RIL runs as radio and must append to and
         * rotate (rename, in sticky /run) a journal a root writer created (docs/platform/privileges.md). */
        if (geteuid() == 0 && (opened.st_uid != FLIP_JOURNAL_UID || opened.st_gid != FLIP_JOURNAL_UID)
            && fchown(fd, FLIP_JOURNAL_UID, FLIP_JOURNAL_UID)) return flip_journal_fail(fd, errno);
        char last = '\n';                            /* the journal's last byte: is the next record on a new line? */
        if (opened.st_size > 0) {
            ssize_t got;
            while ((got = pread(fd, &last, 1, opened.st_size - 1)) < 0 && errno == EINTR) {}
            if (got < 0) return flip_journal_fail(fd, errno);
            if (got == 0) last = 0;
        }
        const char *data = last == '\n' ? record : buffer;
        size_t left = (size_t)size + (size_t)(record - data);
        if (opened.st_size > 0 && opened.st_size + (off_t)left > FLIP_JOURNAL_LIMIT && !rename(path, retired)) {
            close(fd); continue;                     /* the next open creates the new journal */
        }
        /* A rename that fails keeps the record (an event is never dropped for the bound); on tmpfs it only
         * fails when the directory itself is unusable. */
        if (flip_write_all(fd, data, left)) return flip_journal_fail(fd, errno);
        close(fd);
        return 0;
    }
    errno = EAGAIN;
    return -1;
}
#endif

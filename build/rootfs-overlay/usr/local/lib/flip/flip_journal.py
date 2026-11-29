"""The bounded radio event journal: the protocol of build/tools/flip-journal.h, for the Python writers and readers.

/run/flip-modem.events holds whole "<unix-time> <event>" lines. When a record would take it past LIMIT bytes, the
writer that notices renames it to "<path>.1" (replacing the older one) under flock(LOCK_EX) on the journal, after
checking that the name still points at the inode it locked. A writer that cannot take the lock writes nothing. A
retired journal is final: a reader that remembers (device, inode, offset) reads the rest of it from "<path>.1" before
starting the new journal at offset 0. Both files are 0600; a legacy journal is narrowed under the lock before it can
be retired. A failed writer can leave a prefix without its newline; the next writer starts its record with NUL +
newline, so the prefix becomes a damaged line every reader drops and the record after it is whole.
"""
import fcntl
import os
import stat
import time

LIMIT = 256 * 1024
RECORD = 2048
DAMAGED = b"\0\n"                                         # ends a prefix a failed writer left


RADIO = 1001                     # the journal belongs to radio (flip-journal.h; docs/platform/privileges.md)


def retired(path):
    return f"{path}.1"


def append(path, event, separate=False):
    """Append one record, always on a line of its own. Raises OSError when the whole record could not be written.
    separate is accepted for its callers; every record now starts on a fresh line."""
    del separate
    record = f"{int(time.time())} {event}\n".encode()
    if len(record) > RECORD - 1:
        record = record[:RECORD - 2] + b"\n"
    for _ in range(8):
        fd = os.open(path, os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK, 0o640)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode):
                raise OSError("journal is not a regular file")
            try:
                named = os.stat(path)
            except FileNotFoundError:
                continue
            if (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino):
                continue                                  # retired while this writer waited
            if opened.st_mode & 0o777 != 0o640:              # radio's, read by root's consumers and the GUI (group radio)
                os.fchmod(fd, 0o640)
            if os.geteuid() == 0 and (opened.st_uid, opened.st_gid) != (RADIO, RADIO):
                os.fchown(fd, RADIO, RADIO)       # the radio user's journal: the RIL's bridge appends and rotates it
            data = record
            if opened.st_size and os.pread(fd, 1, opened.st_size - 1) != b"\n":
                data = DAMAGED + record
            if opened.st_size and opened.st_size + len(data) > LIMIT:
                try:
                    os.rename(path, retired(path))
                    continue                              # the next open creates the new journal
                except OSError:
                    pass                                  # keep the record; never drop an event for the bound
            while data:
                try:
                    written = os.write(fd, data)
                except InterruptedError:
                    continue                              # as before: an interrupted write is retried, not lost
                if written <= 0:
                    raise OSError("journal write failed")
                data = data[written:]
            return
        finally:
            os.close(fd)
    raise OSError("journal kept being replaced")

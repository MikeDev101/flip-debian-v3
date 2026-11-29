"""Root's fixed names in /run (docs/platform/privileges.md "Root's names in /run").

/run is a sticky folder other users may create names in, so a name a root program uses there may already be someone
else's link, FIFO or file. The same rules as the C (build/tools/flip-run-file.h) and shell (flip-run.sh) helpers:
  marker(path)                 a marker root made: a regular file of root's (lstat: a link, or another user's file,
                               counts as absent). Readers decide with this, never with Path.exists().
  write(path, data, mode, group=None)   PATH replaced by DATA as root's file of MODE (a private temporary file, given
                               GROUP, renamed over it): whatever was there is never written through; a link, FIFO or
                               another user's file is replaced and a line "flip-run: PATH: replaced: ..." goes to the
                               kernel log. A directory there: Refused.
  directory(path, mode)        a directory root made (created with MODE when absent); a link or anything else: Refused
                               (logged).
Root is the caller's own user (every caller runs as root); FLIP_RUN_OWNER names another for host tests.
"""
import os
import stat
import tempfile


class Refused(OSError):
    pass


def _owner():
    return int(os.environ.get("FLIP_RUN_OWNER", os.geteuid()))


def note(path, what):
    line = f"flip-run: {os.fspath(path)}: {what}\n"
    try:
        with open("/dev/kmsg", "w") as kmsg:
            kmsg.write(line)
    except OSError:
        os.write(2, line.encode())


def _refuse(path, why):
    note(path, "refused: " + why)
    raise Refused(f"{os.fspath(path)}: {why}")


def _lstat(path):
    try:
        return os.lstat(path)
    except FileNotFoundError:
        return None


def _roots(st, kind):
    return st is not None and kind(st.st_mode) and st.st_uid == _owner()


def marker(path):
    return _roots(_lstat(path), stat.S_ISREG)


def write(path, data, mode=0o644, group=None):
    st = _lstat(path)
    if st is not None and stat.S_ISDIR(st.st_mode):
        _refuse(path, "a directory")
    if st is not None and not _roots(st, stat.S_ISREG):
        note(path, "replaced: not a regular file of root's")
    directory, name = os.path.split(os.fspath(path))
    fd, temporary = tempfile.mkstemp(prefix=f".{name}.", dir=directory or ".")
    try:
        if group is not None:
            os.fchown(fd, -1, group)
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as file:
            fd = -1
            file.write(data if isinstance(data, bytes) else data.encode())
        os.replace(temporary, path)
    except BaseException:
        if fd >= 0:
            os.close(fd)
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def directory(path, mode):
    try:
        os.mkdir(path, mode)
    except FileExistsError:
        pass
    if not _roots(_lstat(path), stat.S_ISDIR):
        _refuse(path, "not a directory of root's")
    return path

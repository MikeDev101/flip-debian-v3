"""Key to screen on the phone (the budget: <= 50 ms for a key press, no percentile exception): the GUI
appends, for each key press, the time from the kernel's stamp of the press to the frame after it reaching the panel to
/run/flip-ui/key-latency while that file exists (build/gui/platform.c key_latency_shown). Twenty presses, Down and Up
in turn, in the Settings list (each moves the focus, so each draws a frame); exactly twenty values must come back and
every one must be within the budget; the median and the slowest are reported; the file is removed afterwards. Only
presses that draw are measured meaningfully: one that draws nothing is charged to the next frame.

The marker lives in the GUI's own directory, which its user can write, while this journey works there as root: it is
created exclusively (no file of that name may exist, a link included), owned by the directory's owner, mode 0600, and
read and removed without following a link (MARKER below), so nothing there can turn root's steps onto another file."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import journey as j

FILE = "/run/flip-ui/key-latency"
BUDGET_MS = 50
PRESSES = 20
# On the phone as root: python3 - MODE FILE. create: O_CREAT|O_EXCL|O_NOFOLLOW (an existing name, a link too, refuses),
# then the directory's owner gets it; read: O_NOFOLLOW, a regular file of that owner only; remove: unlink (never
# follows). Prints OK, the values, or REFUSED and why.
MARKER = r'''import os, stat, sys
mode, path = sys.argv[1], sys.argv[2]
folder = os.stat(os.path.dirname(path), follow_symlinks=False)
try:
    if mode == "create":
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        os.fchown(fd, folder.st_uid, folder.st_gid)
        os.close(fd)
        print("OK")
    elif mode == "read":
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != folder.st_uid or info.st_size > 4096:
            print("REFUSED not the marker this journey made")
        else:
            print(os.read(fd, 4096).decode("ascii", "replace").replace("\n", " "))
        os.close(fd)
    elif mode == "remove":
        os.unlink(path)
        print("OK")
except FileExistsError:
    print("REFUSED it exists already (another measurement, or something left there)")
except FileNotFoundError:
    print("OK" if mode == "remove" else "REFUSED missing")
except OSError as error:
    print("REFUSED " + error.strerror)
'''


def marker(phone, mode):
    return phone.ssh(f"python3 - {mode} {FILE}", stdin=MARKER).strip()


def run(phone):
    phone.open_app("Settings")                 # before the marker: the keys that open Settings are not measured
    phone.expect("Settings", "Network")
    made = marker(phone, "create")
    if made != "OK":
        raise j.JourneyError(f"{FILE}: {made}")
    try:
        phone.keys(",".join([f"{j.DOWN}:600", f"{j.UP}:600"] * (PRESSES // 2)))   # every press moves the focus: a
        # press that draws nothing (Down at the end of the list) would be charged to the next frame, not measured
        read = marker(phone, "read")
        if read.startswith("REFUSED"):
            raise j.JourneyError(f"{FILE}: {read}")
        raw = [int(v) for v in read.split()]
        phone.steps.append(f"in order: {raw}")
    finally:
        removed = marker(phone, "remove")
    if removed != "OK":
        raise j.JourneyError(f"{FILE} could not be removed: {removed}")
    if len(raw) != PRESSES:
        raise j.JourneyError(f"{len(raw)} values came back for {PRESSES} presses")
    values = sorted(raw)
    phone.steps.append(f"key to screen over {PRESSES} presses: median {values[PRESSES // 2]} ms, slowest {values[-1]} ms")
    if values[-1] > BUDGET_MS:
        over = [v for v in raw if v > BUDGET_MS]
        raise j.JourneyError(f"{len(over)} of {PRESSES} presses over the {BUDGET_MS} ms budget (slowest {values[-1]} ms)")
    phone.home()

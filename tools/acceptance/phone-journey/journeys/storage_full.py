#!/usr/bin/python3 -B
"""The phone's storage nearly full and full, and back (full-volume acceptance). The journey fills
userdata (the main root, where every store lives) with one ballast file of its own, in two steps, and takes it away:

  low    95 % used as df counts it, and at stock's LOW level (usable space at most 300 MiB, StorageManager
         sys_storage_threshold_max_bytes on this phone's framework): a far-end text is stored and shown, a text and a
         picture message go, a photo is saved; Settings > System > Storage shows what statvfs says;
  threshold  usable space at stock's FULL level (1 MiB or less, StorageManager DEFAULT_FULL_THRESHOLD_BYTES): within
         the bridge's 30 s check (stock DeviceStorageMonitorService's interval) it reports the SMS memory full before
         any save has failed ("+FLIPSMS: storage at the full threshold", RIL request 102 with 0: "+FLIPDEVICE: slot=7
         value=0 error=0"), as stock's SmsStorageMonitor does;
  full   the unprivileged free space exhausted: the ballast is grown as an unprivileged user until the kernel refuses
         it one more block. The modem has been told the memory is full, so the far end's text must be held by the
         network: no receipt, no NACK, no spool file and no row of it, the report still full; every store passes
         SQLite's integrity check. Should the modem pass it up anyway, the bridge's spool write (radio, one block)
         fails and it is refused with memory-full (RIL 37, cause 0xD3): a finding (stock's modem holds it), not a loss. A draft, a text, a photo
         and a picture message are each either done (screen and store agree) or refused on the screen with nothing
         half-written; a silent loss or an unknown outcome is a finding;
  after  the ballast removed: the bridge's write-proving retry reports the memory available (request 102 with 1,
         "+FLIPDEVICE: slot=7 value=1 error=0"), the network delivers the text it held, a new far-end text arrives
         and a text goes; every store intact.
Every step checks the screen and the store. The far end is the test Google Voice line
(tools/telephony/far-end); its number is read from its private file and never printed. The phone is silent.

Why "full" leaves root's reserved blocks whole: userdata is the root filesystem. ext4 lets only the reserve's owners
(uid 0 here, read from the superblock and the mount options) and CAP_SYS_RESOURCE write into its reserved blocks
(5 % of userdata on this image). The ballast is grown by uid/gid 65534 with no capabilities, so the kernel itself stops
it at the reserve: logins, the root daemons, the hook runner and the GUI's root broker keep room to run, while the
radio's spool (radio, no CAP_SYS_RESOURCE: checked) and the GUI's own writes (flip-ui) see ENOSPC. Root-run store
writers (texts ingested by flip-hookd, flip-message send through the broker) may therefore still succeed when "full":
that is accepted when the screen and the store agree. A true 100 % (root's reserve consumed) is not made here.

Safety, whatever happens:
- admission reads everything first and changes nothing; it refuses on any risk: a call listed, a store failing its
  integrity check, the free space or the reserve's owners unknown, the radio able to use the reserve, the reserve
  under RESERVE_FLOOR, free space already at or below the low target plus FLOOR_MARGIN (the person's own data), an
  earlier ballast or keeper on the phone, the SMS memory report not settled, the spool not empty, a draft (or an
  editing session of one) saved under the far-end line's conversation key, a conversation with the far-end line
  already on the phone, a foreign filesystem. The person's other drafts (the new-message draft among them) do not
  refuse it: the run never opens a composer that could load them;
- one ballast file, created exclusively (O_EXCL, no link followed) in its own root-only folder BALLAST_DIR on the
  stores' filesystem, never more than the free space seen at admission plus CAP_SLACK; nothing else is ever
  written, changed or removed by the fill; the allocation is fallocate (unwritten extents: no data written);
- a keeper process on the phone (its own lifetime, LIFE) removes the ballast if the host never does (the host dies,
  the cable goes); the journey removes it in a finally, on failure and on Ctrl-C, and stops the keeper only after
  the removal is confirmed. If the ballast cannot be confirmed removed, the run says so loudly with the command
  `storage_full.py --remove-ballast` (also after a phone restart, which ends the keeper and keeps the ballast);
- every message the run writes (text, picture message, the draft at full) is written in the far-end conversation's
  own composer (its Reply), whose draft key is that conversation's (`flip-message thread-for` of the far end's number;
  its editing sessions "KEY~id" with it): admission proved no draft there, so every draft row under it is the run's.
  "New message" and Share (the "new" key, where the person's new-message draft lives) are never opened. Every other
  row of the three draft tables (message_drafts, message_draft_heads, message_draft_deletions) must be byte-identical
  at the end (keyed digests read at admission and after the tidy-up; nothing of a draft leaves the phone);
- the run's own data (photos, the far-end conversation and with it the run's drafts) is removed through the
  interface after the ballast is gone, each proven the run's own.
Host tests: tools/acceptance/storage-full/test_storage_full.py."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import collections
import contextlib
import json
import math
import re
import secrets
import shlex
import subprocess
import time

import journey as j

POWER_CUT = j.load("sms_power_cut")   # the idle-call rule (CALLS), the keeper stopper (DISARM), store reads
STRESS = j.load("stress")             # registered()
DRAFT = j.load("draft")               # WORD: "Test" typed on the keypad (T9)
SETTINGS = j.load("settings")         # open_system_page
SHARE = j.load("share_photos")        # the far end's number file, the Gallery's place in the Menu

MIB, GIB = 1 << 20, 1 << 30
SPOOL = "/var/lib/flip/messages"                 # the radio bridge's SMS spool (radio's)
STORES = "/var/lib/flip"                         # the person's stores
BALLAST_DIR = "/var/lib/flip-journey-storage"    # root 0700; only ballast-RUN files, only this journey's
KEEPERS = "/run/flip-journey-storage"            # + "-RUN": the keeper's folder (tmpfs, not userdata)
CAMERA = j.Phone.CAMERA
BALLAST_UID = BALLAST_GID = 65534                # nobody/nogroup: no capability, not the reserve's owner
STOCK_LOW = 300 * MIB                            # StorageManager DEFAULT_THRESHOLD_MAX_BYTES (stock smali)
STOCK_FULL = 1 * MIB                             # StorageManager DEFAULT_FULL_THRESHOLD_BYTES (stock smali)
LOW_SHARE = 5                                    # % left at the low level (df's 95 % used)
RESERVE_FLOOR = 64 * MIB                         # root's reserved blocks needed to run "full"
FLOOR_MARGIN = 64 * MIB                          # free space admission wants above the low target
CAP_SLACK = 256 * MIB                            # the ballast never exceeds the admission's free space + this
LIFE = 3600                                      # seconds the keeper waits before it removes the ballast itself
TIME_MARGIN = 600                                # a phase does not start this close to the keeper's end
SHOWN_SLACK = 16 * MIB                           # Settings rounds to 0.1 GB; free space moves a little meanwhile
HELD_WAIT = 2700                                 # seconds the network gets to deliver the held text: its own retry
                                                 # schedule, measured 10 min 44 s (2026-11-24) and 20 min 46 s
                                                 # (2026-11-29) after memory-available; how long is reported
CHECK_WAIT = 30 + 30                             # the bridge's 30 s storage check, plus a margin
HOLD_WAIT = 180                                  # seconds a held text must stay unreceived while full
FULL = {"blocked": 1, "desired": 0, "applied": 0}
SETTLED = {"blocked": 0, "desired": 1, "applied": 1, "inflight": 0, "recovery_pending": 0, "probe_inflight": 0}
IMAGE = re.compile(r"\[(Image|[0-9]+ attachments)\]")
RECOVERY = "tools/acceptance/phone-journey/journeys/storage_full.py --remove-ballast"

# Runs on the phone as root: `python3 - MODE ARGS...`; prints one JSON object (or {"refused": reason}) and exits 0.
# "grow" drops to the ballast's user before its first allocation, so the kernel keeps it out of root's reserve.
PHONE = r'''import ctypes, errno, json, os, re, socket, stat, struct, sys, time
CHUNK = 512 << 20                      # one allocation at most; halved on ENOSPC down to one block
STEPS = 4000
NAME = re.compile(r"ballast-[0-9]{8}-[0-9]{6}-[0-9a-f]{8}")
CAP_SYS_RESOURCE = 24


class Refused(Exception):
    pass


def folder(path, make=False):
    """The ballast folder opened without following a link: a directory of the running user (root), 0700. Made when
    MAKE and absent. None when absent."""
    if make:
        try:
            os.mkdir(path, 0o700)
        except FileExistsError:
            pass
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError:
        raise Refused("the ballast folder is not a plain directory")
    held = os.fstat(fd)
    if held.st_uid != os.geteuid() or stat.S_IMODE(held.st_mode) != 0o700:
        os.close(fd)
        raise Refused("the ballast folder is not root's own private directory")
    return fd


def create(path, name):
    """A new empty ballast in an empty folder, never over anything: its inode."""
    if not NAME.fullmatch(name):
        raise Refused("not a ballast name")
    fd = folder(path, make=True)
    try:
        if os.listdir(fd):
            raise Refused("the ballast folder is not empty: an earlier run's ballast")
        made = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=fd)
        inode = os.fstat(made).st_ino
        os.close(made)
        os.fsync(fd)
    finally:
        os.close(fd)
    return {"inode": inode}


def opened(path, name, inode):
    """This run's ballast opened for writing: a regular file of the running user, one link, the inode create() gave."""
    fd = folder(path)
    if fd is None:
        raise Refused("the ballast folder is gone")
    try:
        ballast = os.open(name, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=fd)
    except OSError:
        raise Refused("the ballast is gone")
    finally:
        os.close(fd)
    held = os.fstat(ballast)
    if not stat.S_ISREG(held.st_mode) or held.st_uid != os.geteuid() or held.st_nlink != 1 or held.st_ino != inode:
        os.close(ballast)
        raise Refused("the ballast is not this run's file")
    return ballast


def drop(uid, gid, system=os, status="/proc/self/status"):
    """Become UID/GID with no groups and no capabilities, and read back from the kernel that it is so."""
    if uid <= 0 or gid <= 0:
        raise Refused("the ballast's user is root")
    try:
        system.setgroups([])
        system.setresgid(gid, gid, gid)
        system.setresuid(uid, uid, uid)
    except OSError:
        raise Refused("the ballast could not be filled as an unprivileged user")
    with open(status) as kernel:
        fields = dict(line.split(":", 1) for line in kernel.read().splitlines() if ":" in line)
    if (fields["Uid"].split() != [str(uid)] * 4 or fields["Gid"].split() != [str(gid)] * 4 or fields["Groups"].split()
            or int(fields["CapEff"], 16) or int(fields["CapPrm"], 16)):
        raise Refused("the ballast could not be filled as an unprivileged user")


_fallocate = None


def allocate(fd, offset, length):
    """fallocate(2) mode 0 (64-bit offsets on this 32-bit userland); never glibc's emulation that writes zeros."""
    global _fallocate
    if _fallocate is None:
        _fallocate = ctypes.CDLL(None, use_errno=True).fallocate64
        _fallocate.argtypes = (ctypes.c_int, ctypes.c_int, ctypes.c_longlong, ctypes.c_longlong)
    if _fallocate(fd, 0, offset, length):
        number = ctypes.get_errno()
        if number == errno.EOPNOTSUPP:
            raise Refused("the filesystem cannot reserve space without writing it")
        raise OSError(number, os.strerror(number))


def fill(fd, target, exhaust, cap, statvfs, allocate):
    """Grow the ballast FD until the free space for unprivileged users is at most TARGET bytes, or (EXHAUST) until
    the kernel refuses it one more block. Never more than CAP bytes allocated in all. Offsets from fstat: an
    allocation refused part way keeps what it got."""
    request = CHUNK
    for _ in range(STEPS):
        space = statvfs()
        unit = space.f_frsize
        free = space.f_bavail * unit
        held = os.fstat(fd)
        room = cap - held.st_blocks * 512
        gap = free - target
        if not exhaust and gap <= 0:                     # at most TARGET (was: within a block above it)
            return
        want = min(request, max(gap, unit), room) // unit * unit
        if want < unit:
            raise Refused("the ballast reached its cap: space is freed as fast as it is filled")
        try:
            allocate(fd, held.st_size, want)
        except OSError as error:
            if error.errno != errno.ENOSPC:
                raise
            if want <= unit:
                if exhaust:
                    return
                raise Refused("the free space could not be brought to its target")
            request = max(unit, want // 2)
    raise Refused("the ballast did not settle within its steps")


def measure(space):
    return {"frsize": space.f_frsize, "blocks": space.f_blocks, "bfree": space.f_bfree, "bavail": space.f_bavail,
            "readonly": bool(space.f_flag & os.ST_RDONLY)}


def grow(path, name, inode, target, exhaust, cap, uid, gid, system=os, status="/proc/self/status",
         statvfs=None, allocate_=None):
    ballast = opened(path, name, inode)
    try:
        drop(uid, gid, system, status)
        fill(ballast, target, exhaust, cap, statvfs or (lambda: os.fstatvfs(ballast)), allocate_ or allocate)
        held = os.fstat(ballast)
        space = (statvfs or (lambda: os.fstatvfs(ballast)))()
    finally:
        os.close(ballast)
    return {"size": held.st_blocks * 512, "space": measure(space)}


def remove(path, name, inode):
    """Remove the ballast NAME (with INODE, when not 0) and nothing else; the folder too once it is empty."""
    if not NAME.fullmatch(name):
        raise Refused("not a ballast name")
    fd = folder(path)
    if fd is None:
        return {"removed": False, "left": 0}
    try:
        try:
            held = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            held = None
        if held is not None:
            if not stat.S_ISREG(held.st_mode) or held.st_uid != os.geteuid() or (inode and held.st_ino != inode):
                raise Refused("the file in the ballast folder is not this run's ballast; left as it is")
            os.unlink(name, dir_fd=fd)
            os.fsync(fd)
        left = len(os.listdir(fd))
    finally:
        os.close(fd)
    if not left:
        os.rmdir(path)
    return {"removed": held is not None, "left": left}


def remove_all(path):
    """Every ballast left by any run (a restart ends its keeper); anything else in the folder is left."""
    fd = folder(path)
    if fd is None:
        return {"removed": 0, "left": 0}
    names = os.listdir(fd)
    os.close(fd)
    removed = 0
    for name in names:
        if NAME.fullmatch(name):
            try:
                removed += remove(path, name, 0)["removed"]
            except Refused:
                pass
    fd = folder(path)
    left = 0 if fd is None else len(os.listdir(fd))
    if fd is not None:
        os.close(fd)
    return {"removed": removed, "left": left}


def reserve_owners(spool):
    """Who may write into root's reserved blocks: the superblock's s_def_resuid/resgid, unless the mount says other."""
    device = os.stat(spool).st_dev
    major, minor = os.major(device), os.minor(device)
    uevent = dict(line.split("=", 1) for line in open("/sys/dev/block/%d:%d/uevent" % (major, minor)).read().splitlines()
                  if "=" in line)
    with open("/dev/" + uevent["DEVNAME"], "rb") as disk:
        disk.seek(1024)
        block = disk.read(1024)
    if struct.unpack_from("<H", block, 0x38)[0] != 0xEF53:
        raise ValueError("not ext4")
    owners = dict(zip(("uid", "gid"), struct.unpack_from("<HH", block, 0x50)))
    for line in open("/proc/self/mountinfo"):
        fields = line.split()
        if fields[2] == "%d:%d" % (major, minor) and "-" in fields:
            for option in fields[fields.index("-") + 3].split(","):
                key, _, value = option.partition("=")
                if key in ("resuid", "resgid") and value.isdigit():
                    owners[key[3:]] = int(value)
    return owners


def radio_identity():
    """The radio bridge's file-system identity and whether it holds CAP_SYS_RESOURCE (the running RIL of the status)."""
    pid = int(open("/run/flip-modem.sock.status").read().split()[0])
    if open("/proc/%d/comm" % pid).read().strip() != "flip-rild":
        return None
    fields = dict(line.split(":", 1) for line in open("/proc/%d/status" % pid).read().splitlines() if ":" in line)
    return {"uid": int(fields["Uid"].split()[3]), "gid": int(fields["Gid"].split()[3]),
            "groups": [int(g) for g in fields["Groups"].split()],
            "sys_resource": bool(int(fields["CapEff"], 16) >> CAP_SYS_RESOURCE & 1)}


def memory_state():
    """The bridge's SMS memory report (AT+FLIPMEMORYSTATE): blocked, desired, applied, ..."""
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(3)
        connection.connect("/run/flip-modem.sock")
        connection.sendall(b"AT+FLIPMEMORYSTATE\n")
        connection.shutdown(socket.SHUT_WR)
        data = b""
        while len(data) < 4096:
            more = connection.recv(1024)
            if not more:
                break
            data += more
    line = next(l for l in data.decode().splitlines() if l.startswith("{"))
    return json.loads(line)


def events(since):
    """The bridge's SMS-save and memory-report events since SINCE (Unix seconds): [[time, kind]]. Only these kinds
    leave the phone (the journal also holds call events)."""
    found = []
    for path in ("/run/flip-modem.events.1", "/run/flip-modem.events"):
        try:
            lines = open(path, errors="replace").read().splitlines()
        except OSError:
            continue
        for line in lines:
            stamp, _, text = line.partition(" ")
            if not stamp.isdigit() or int(stamp) < since:
                continue
            report = re.fullmatch(r"\+FLIPDEVICE: slot=7 value=([01]) error=(-?[0-9]+)", text)
            if text == "ERROR incoming SMS could not be saved":
                found.append([int(stamp), "nack"])
            elif text == "+FLIPSMS: storage at the full threshold":
                found.append([int(stamp), "threshold"])
            elif text == "+FLIPSMS: stored":
                found.append([int(stamp), "stored"])
            elif report:
                found.append([int(stamp), "memory-%s-error-%s" % report.groups()])
    return found


def integrity(root):
    """PRAGMA integrity_check of every SQLite store under ROOT (two levels), read-only: {relative name: result}."""
    import sqlite3, urllib.parse
    results = {}
    for directory, folders, files in os.walk(root):
        if directory.count(os.sep) - root.count(os.sep) >= 2:
            folders[:] = []
        for name in sorted(files):
            path = os.path.join(directory, name)
            if not name.endswith(".sqlite") or os.path.islink(path):
                continue
            result = "unreadable"
            for _ in range(5):
                try:
                    with sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(path), uri=True, timeout=5) as store:
                        result = store.execute("PRAGMA integrity_check").fetchone()[0]
                    break
                except sqlite3.Error:
                    time.sleep(1)
            results[os.path.relpath(path, root)] = result
    return results


def facts(spool, path, keepers):
    found = {"space": measure(os.statvfs(spool))}
    found["same_filesystem"] = os.stat(spool).st_dev == os.stat(os.path.dirname(path)).st_dev
    try:
        found["root"] = open("/run/flip-root").read().strip()
    except OSError:
        found["root"] = ""
    try:
        found["reserve_owners"] = reserve_owners(spool)
    except (OSError, ValueError, KeyError, IndexError, struct.error):
        found["reserve_owners"] = None
    try:
        found["radio"] = radio_identity()
    except (OSError, ValueError, KeyError, IndexError):
        found["radio"] = None
    try:
        found["memory"] = memory_state()
    except (OSError, ValueError, StopIteration):
        found["memory"] = None
    try:
        fd = folder(path)
        found["ballast_entries"] = 0 if fd is None else len(os.listdir(fd))
        if fd is not None:
            os.close(fd)
    except Refused as refused:
        found["ballast_folder"] = str(refused)
    run = os.path.dirname(keepers)
    found["keepers"] = sum(1 for name in os.listdir(run) if name.startswith(os.path.basename(keepers) + "-"))
    found["spool"] = sum(1 for name in os.listdir(spool)
                         if name.endswith(".pdu") or name.startswith((".incoming-", ".memory-check-")))
    return found


def main(argv):
    mode = argv[0]
    try:
        if mode == "facts":
            out = facts(argv[1], argv[2], argv[3])
        elif mode == "space":
            out = measure(os.statvfs(argv[1]))
        elif mode == "create":
            out = create(argv[1], argv[2])
        elif mode == "grow":
            out = grow(argv[1], argv[2], int(argv[3]), int(argv[4]), argv[5] == "1", int(argv[6]), int(argv[7]),
                       int(argv[8]))
        elif mode == "remove":
            out = remove(argv[1], argv[2], int(argv[3]))
        elif mode == "remove-all":
            out = remove_all(argv[1])
        elif mode == "memory":
            out = memory_state()
        elif mode == "events":
            out = events(int(argv[1]))
        elif mode == "integrity":
            out = integrity(argv[1])
        elif mode == "names":
            out = sorted(os.listdir(argv[1]))
        elif mode == "photo":
            with open(argv[1], "rb") as photo:
                head = photo.read(2)
                photo.seek(-2, os.SEEK_END)
                out = {"jpeg": head == b"\xff\xd8" and photo.read(2) == b"\xff\xd9", "size": os.fstat(photo.fileno()).st_size}
        else:
            raise Refused("no such mode")
    except Refused as refused:
        out = {"refused": str(refused)}
    print(json.dumps(out))


if __name__ == "__main__":
    main(sys.argv[1:])
'''

# The keeper: waits LIFE seconds (on the monotonic and the wall clock: whichever ends first, a suspend or a clock
# step never makes it later), then removes this run's ballast (its inode) and leaves "released". Runs under
# timeout(1) with LIFE + 120 s; the journey stops it (DISARM) only after it removed the ballast itself.
KEEPER = r'''import os, stat, sys, time
folder, name, inode, life, place = sys.argv[1], sys.argv[2], int(sys.argv[3]), float(sys.argv[4]), sys.argv[5]
open(place + "/ready", "x").close()
mono, wall = time.monotonic() + life, time.time() + life
while time.monotonic() < mono and time.time() < wall:
    time.sleep(max(0.05, min(30.0, mono - time.monotonic(), wall - time.time())))
try:
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    held = os.stat(name, dir_fd=fd, follow_symlinks=False)
    if stat.S_ISREG(held.st_mode) and held.st_ino == inode:
        os.unlink(name, dir_fd=fd)
        os.fsync(fd)
        open(place + "/released", "x").close()
except OSError:
    pass
'''


# Runs on the phone as root, read-only: `python3 -B -c DRAFTS`, a spec on stdin ({"number", "salt", "store", "photo"});
# prints one JSON object. The run's own keys are the far-end conversation's (`flip-message thread-for`, the key its
# Reply composer saves under) for each way its number may be written, with their editing sessions ("KEY~id"). Every
# other row of the three draft tables leaves the phone only as an HMAC of the whole row under the run's salt, so the end
# of the run can prove it unchanged; nothing of a draft (key, number, text, path) is printed.
DRAFTS = r"""import hashlib, hmac, json, os, re, sqlite3, subprocess, sys, time, urllib.parse
TABLES = ("message_drafts", "message_draft_heads", "message_draft_deletions")


def read(store):
    # the draft tables (a table not made yet has no row) and the threads of the store's messages, by peer
    for attempt in range(5):
        try:
            db = sqlite3.connect("file:%s?mode=ro" % urllib.parse.quote(store), uri=True, timeout=10)
            try:
                db.row_factory = sqlite3.Row
                names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                tables = {table: [dict(row) for row in db.execute("SELECT * FROM %s" % table)] if table in names else []
                          for table in TABLES}
                peers = []
                if {"message_conversations", "messages"} <= names:
                    peers = [tuple(row) for row in db.execute(
                        "SELECT DISTINCT c.thread, m.peer FROM message_conversations c "
                        "JOIN messages m ON m.id = c.message")]
                return tables, peers
            finally:
                db.close()
        except sqlite3.OperationalError:
            if attempt == 4:
                raise
            time.sleep(1)


def ours(key, own):
    return any(key == k or key.startswith(k + "~") for k in own)


def digest(salt, table, row):
    data = json.dumps([table, sorted(row.items())], default=lambda value: "bytes:" + bytes(value).hex())
    return hmac.new(salt.encode(), data.encode(), hashlib.sha256).hexdigest()


def survey(store, own, salt, number, photo=None):
    tables, peers = read(store)
    foreign = sorted(digest(salt, table, row) for table in TABLES for row in tables[table]
                     if not ours(str(row["key"]), own))
    family = []
    for row in tables["message_drafts"]:
        if not ours(str(row["key"]), own):
            continue
        try:
            paths = json.loads(row["paths"] or "[]")
        except (TypeError, ValueError):
            paths = None
        if not isinstance(paths, list) or not all(isinstance(path, str) for path in paths):
            paths = None
        body = row["body"] or ""
        picked = bool(photo and paths) and [os.path.realpath(p) for p in paths] == [os.path.realpath(photo)]
        family.append({"session": "~" in str(row["key"]), "body": body if body in ("", "Test") else "other",
                       "attachments": -1 if paths is None else len(paths), "photo": picked})
    tail = number[-10:]
    threads = {thread for thread, peer in peers if re.sub(r"[^0-9]", "", peer or "").endswith(tail)}
    return {"foreign": foreign, "family": family,
            "threads": "none" if not threads else "match" if threads <= set(own) else "other"}


def keys(number):
    # the conversation key of every way the far end's number may be written (the store's region decides which of them
    # its messages get; all of them are the run's to refuse at admission and to own afterwards)
    own = set()
    for form in {number, "+" + number, number[-10:], "+1" + number[-10:]}:
        done = subprocess.run(["flip-message", "thread-for", form], capture_output=True, text=True, timeout=60)
        key = done.stdout.strip()
        if done.returncode == 0 and re.fullmatch("[0-9a-f]{64}", key):
            own.add(key)
    if not own:
        raise ValueError("no conversation key")
    return sorted(own)


def main():
    spec = json.loads(sys.stdin.readline())
    number = re.sub(r"[^0-9]", "", spec.get("number") or "")
    try:
        if not 10 <= len(number) <= 15 or not spec.get("salt"):
            raise ValueError("no number")
        out = survey(spec["store"], keys(number), spec["salt"], number, spec.get("photo"))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, sqlite3.Error):
        out = {"refused": "the drafts of the message store cannot be read"}
    print(json.dumps(out))


if __name__ == "__main__":
    main()
"""


class Drafts:
    """The message store's drafts as the run sees them (DRAFTS, read on the phone): the far-end conversation's own
    rows (the run's, once admission found none) and the run-keyed digests of every other row."""

    def __init__(self, phone, number):
        self.phone, self.number, self.salt = phone, number, secrets.token_hex(16)
        self.before = None                                # every other row's digest, as admission read them

    def read(self, photo=None):
        spec = json.dumps({"number": self.number, "salt": self.salt, "store": POWER_CUT.STORE, "photo": photo})
        out = self.phone.ssh("python3 -B -c " + shlex.quote(DRAFTS), stdin=spec + "\n")
        try:
            answer = json.loads(out.strip().splitlines()[-1])
        except (IndexError, ValueError):
            raise j.JourneyError("drafts: no answer from the phone") from None
        if "refused" in answer:
            raise j.JourneyError(f"drafts: {answer['refused']}")
        return answer

    def changed(self, now):
        """How many rows that are not the run's differ between admission and NOW (gone, new or changed)."""
        before, after = collections.Counter(self.before), collections.Counter(now["foreign"])
        return sum(((before - after) + (after - before)).values())


def untouched(phone, drafts):
    """At the end: every draft row that is not the run's (all three tables) as admission read it, and none of the run's
    own drafts left (the tidy-up deleted them with the far-end conversation)."""
    now = drafts.read()
    problems = []
    if drafts.changed(now):
        problems.append(f"{drafts.changed(now)} rows of the drafts that are not the run's differ from before the run "
                        "(they must never change)")
    if now["family"]:
        problems.append(f"{len(now['family'])} of the run's own draft rows are still saved in the far-end conversation")
    if problems:
        raise j.JourneyError("drafts: " + "; ".join(problems))
    phone.steps.append(f"every draft that is not the run's is as before ({len(now['foreign'])} rows of the three "
                       "tables, compared by keyed digest); none of the run's is left")

def call(phone, *arguments, timeout=600):
    """One mode of PHONE on the phone; its answer. A refusal stops the journey with its reason."""
    out = phone.ssh("python3 - " + " ".join(shlex.quote(str(a)) for a in arguments), stdin=PHONE, timeout=timeout)
    lines = out.strip().splitlines()
    try:
        answer = json.loads(lines[-1])
    except (IndexError, ValueError):
        raise j.JourneyError(f"{arguments[0]}: no answer from the phone") from None
    if isinstance(answer, dict) and "refused" in answer:
        raise j.JourneyError(f"{arguments[0]}: {answer['refused']}")
    return answer


def free(space):
    """Bytes an unprivileged user may still allocate (df's Avail)."""
    return space["bavail"] * space["frsize"]


def reserve(space):
    """Root's reserved bytes (what statvfs keeps from unprivileged users)."""
    return (space["bfree"] - space["bavail"]) * space["frsize"]


def used_percent(space):
    """df's Use%: used / (used + available), rounded up."""
    used = (space["blocks"] - space["bfree"]) * space["frsize"]
    return math.ceil(used * 100 / max(1, used + free(space)))


def low_target(space):
    """The free space of the low level: 5 % of what df counts (used + available), so df shows 95 % used, and never
    above stock's LOW threshold. Filling does not change used + available."""
    used = (space["blocks"] - space["bfree"]) * space["frsize"]
    return min(STOCK_LOW, (used + free(space)) * LOW_SHARE // 100)


def may_use_reserve(identity, owners):
    """Whether ext4 lets IDENTITY write into root's reserved blocks (ext4_has_free_clusters' rule)."""
    return (identity["uid"] == owners["uid"] or identity.get("sys_resource", False) or
            (owners["gid"] != 0 and (identity["gid"] == owners["gid"] or owners["gid"] in identity.get("groups", []))))


def refusals(facts):
    """Why the journey must not start, from the phone's facts (PHONE facts): [] when it may."""
    space = facts.get("space")
    if not space or space.get("frsize", 0) <= 0 or space.get("blocks", 0) <= 0 or "bavail" not in space:
        return ["the free space of the phone's storage is unknown"]
    found = []
    if facts.get("root") != "main":
        found.append("the phone is not on its main root (userdata)")
    if space.get("readonly"):
        found.append("the storage is read-only")
    if not facts.get("same_filesystem"):
        found.append("the ballast folder would not be on the stores' filesystem")
    if reserve(space) < RESERVE_FLOOR:
        found.append(f"root's reserved space is {reserve(space) // MIB} MiB, under {RESERVE_FLOOR // MIB} MiB: full would "
                     "leave the system no room")
    owners = facts.get("reserve_owners")
    if not owners:
        found.append("who may use root's reserved space cannot be read")
    else:
        if may_use_reserve({"uid": BALLAST_UID, "gid": BALLAST_GID, "groups": []}, owners):
            found.append("the ballast's user may use root's reserved space")
        if not facts.get("radio"):
            found.append("the radio bridge's identity cannot be read")
        elif may_use_reserve(facts["radio"], owners):
            found.append("the radio bridge may write into root's reserved space: its spool would not fill")
    if free(space) <= low_target(space) + FLOOR_MARGIN:
        found.append(f"the storage is already {used_percent(space)} % used: below the safety floor, not the journey's to fill")
    if facts.get("ballast_folder"):
        found.append(facts["ballast_folder"])
    if facts.get("ballast_entries"):
        found.append(f"an earlier run's ballast is on the phone: {RECOVERY}")
    if facts.get("keepers"):
        found.append(f"an earlier run's keeper is on the phone ({KEEPERS}-*): {RECOVERY}")
    memory = facts.get("memory")
    if not isinstance(memory, dict) or any(memory.get(key) != value for key, value in SETTLED.items()):
        found.append("the radio's SMS memory report is not settled available")
    if facts.get("spool"):
        found.append("the SMS spool is not empty")
    return found


def far_number():
    """The far-end line's digits from its private file (never printed), or None."""
    if not SHARE.NUMBER.is_file():
        return None
    digits = re.sub(r"\D", "", SHARE.NUMBER.read_text())
    return digits if 10 <= len(digits) <= 15 else None


def is_far(peer, number):
    return re.sub(r"\D", "", peer or "").endswith(number[-10:])


def far_conversations(phone, number):
    return [row for row in phone.conversations() if len(row) > 4 and is_far(row[4], number)]


def integrity(phone):
    """Every store's integrity check: [] when all pass, else the failing store names (not personal)."""
    checked = call(phone, "integrity", STORES)
    if not checked:
        raise j.JourneyError("no store was found to check")
    return sorted(name for name, result in checked.items() if result != "ok")


def admit(phone):
    """Everything the run needs, read and nothing changed: (the facts, the far-end number, its Drafts with every other
    draft's digest as it is now). Refuses with every reason."""
    reasons, drafts = [], None
    number = far_number()
    if not number:
        reasons.append("no far end is set up on this host (tools/telephony/far-end)")
    elif not j.far_end_ready():
        reasons.append("the far end is not running (tools/telephony/far-end/voice.py start)")
    facts = call(phone, "facts", SPOOL, BALLAST_DIR, KEEPERS)
    reasons += refusals(facts)
    busy = POWER_CUT.call_state(phone)
    if busy != "IDLE":
        reasons.append(f"the phone is not idle ({busy if busy in POWER_CUT.NOT_IDLE else 'not known'})")
    failing = integrity(phone)
    if failing:
        reasons.append("stores failing SQLite's integrity check: " + ", ".join(failing))
    if not STRESS.registered(phone):
        reasons.append("the radio is not registered")
    if number:
        drafts = Drafts(phone, number)
        try:
            state = drafts.read()
        except j.JourneyError as unread:
            reasons.append(str(unread))
        else:
            if state["family"]:
                reasons.append("a draft is saved for the far-end line's conversation (not this journey's to open; "
                               "the run writes its own there)")
            drafts.before = state["foreign"]
    if number and any(is_far(row[0], number) for row in POWER_CUT.rows(phone, "SELECT peer FROM messages GROUP BY peer")):
        reasons.append("the far-end line has messages on the phone already (delete its conversation first: the run "
                       "deletes its own)")
    if reasons:
        raise j.JourneyError("not started, nothing changed: " + "; ".join(reasons))
    phone.steps.append(f"admitted: {used_percent(facts['space'])} % used, {free(facts['space']) // MIB} MiB free, root's "
                       f"reserve {reserve(facts['space']) // MIB} MiB (the radio cannot use it), every store intact, "
                       f"idle; no draft in the far-end conversation, {len(drafts.before)} other draft rows to keep")
    return facts, number, drafts


class Ballast:
    """This run's ballast on the phone: one file, its keeper, its removal."""

    def __init__(self, phone, run, cap):
        self.phone, self.cap = phone, cap
        self.name, self.place = f"ballast-{run}", f"{KEEPERS}-{run}"
        self.inode, self.started = 0, time.monotonic()

    def create(self):
        self.inode = call(self.phone, "create", BALLAST_DIR, self.name)["inode"]
        self.phone.ssh(f"mkdir -m 700 {self.place} && cat > {self.place}/watch.py || exit 1\n"
                       f"setsid timeout -s KILL {LIFE + 120} python3 {self.place}/watch.py {BALLAST_DIR} {self.name} "
                       f"{self.inode} {LIFE} {self.place} </dev/null >/dev/null 2>&1 &\n"
                       f"i=0; while [ ! -e {self.place}/ready ] && [ $i -lt 100 ]; do sleep 0.1; i=$((i+1)); done; "
                       f"[ -e {self.place}/ready ]", stdin=KEEPER)
        self.phone.steps.append(f"the ballast is made (empty) with its keeper (it removes it after {LIFE // 60} min)")

    def in_time(self):
        if time.monotonic() - self.started > LIFE - TIME_MARGIN:
            raise j.JourneyError("the run is near the keeper's end; stopped so that the journey removes the ballast itself")

    def fill(self, target, exhaust=False):
        """Grow the ballast to TARGET free bytes (or until the kernel refuses one more block); the space after."""
        self.in_time()
        grown = call(self.phone, "grow", BALLAST_DIR, self.name, self.inode, target, int(exhaust), self.cap,
                     BALLAST_UID, BALLAST_GID)
        return grown["space"]

    def release(self):
        """Remove the ballast; then, and only then, stop the keeper. None, or what is left on the phone (loud)."""
        problems = []
        try:
            if self.phone.ssh(f"[ -e {self.place}/released ] && echo yes; true", timeout=30).strip() == "yes":
                problems.append("the keeper had to remove the ballast (the run outlived it)")
            gone = call(self.phone, "remove", BALLAST_DIR, self.name, self.inode, timeout=120)
            if gone["left"]:
                problems.append(f"{gone['left']} other entries are in {BALLAST_DIR} (left as they are)")
        except (j.JourneyError, subprocess.SubprocessError, ValueError) as failed:
            return (f"BALLAST NOT CONFIRMED REMOVED ({failed}): the phone's keeper removes it within {LIFE // 60} min "
                    f"of the start unless the phone restarted; else run {RECOVERY}")
        try:
            if self.phone.ssh(f"python3 - {self.place}", stdin=POWER_CUT.DISARM, timeout=30).split() != ["STOPPED"]:
                problems.append("the ballast is removed but its keeper could not be confirmed stopped (it ends by itself)")
        except (j.JourneyError, subprocess.SubprocessError):
            problems.append("the ballast is removed but its keeper could not be confirmed stopped (it ends by itself)")
        if problems:
            return "; ".join(problems)
        self.phone.steps.append("the ballast is removed and its keeper stopped")
        return None


@contextlib.contextmanager
def ballast(phone, run, cap):
    """The run's ballast for the block, removed when the block ends, however it ends. A failure to remove it is said
    beside the block's own failure, never instead of it."""
    held = Ballast(phone, run, cap)
    try:
        held.create()
        yield held
    except BaseException as problem:
        left = held.release()
        if left and isinstance(problem, (j.JourneyError, subprocess.SubprocessError)):
            raise j.JourneyError(f"{problem}; and {left}") from problem
        if left:
            print(f"  {left}", file=sys.stderr)
        raise
    left = held.release()
    if left:
        raise j.JourneyError(left)


def clock(phone):
    return int(phone.ssh("date +%s").strip())


def space(phone):
    return call(phone, "space", SPOOL)


def events(phone, since):
    return [kind for _, kind in call(phone, "events", since)]


def wait(seconds, check, every=3):
    """CHECK() until it gives something true, for SECONDS at most: its answer, or None."""
    deadline = time.monotonic() + seconds
    while True:
        answer = check()
        if answer or time.monotonic() > deadline:
            return answer
        time.sleep(every)


def fresh(phone, prefix):
    """A far-end text no message of the store has: its copy can only be this run's."""
    for _ in range(5):
        text = f"{prefix} {j.words()}"
        if POWER_CUT.query(phone, "SELECT count(*) FROM messages WHERE body=?", text) == "0":
            return text
    raise j.JourneyError("no unused test text was found")


def copies(phone, text):
    """The incoming rows holding TEXT: [[id, received]] (received: when the radio bridge's PDU was stored)."""
    return POWER_CUT.rows(phone, "SELECT m.id, max(r.received) FROM messages m LEFT JOIN raw_pdus r ON r.message = m.id "
                                 "WHERE m.body=? AND m.direction='incoming' GROUP BY m.id", text)


def far_row(phone, number, rows=12):
    """Messages from Home, the focus moved down row by row until the focused row's first line, the conversation's
    number, is the far end's (read and compared, never printed). The person's drafts of conversations with no message
    are listed before every conversation, so it need not be the first row. Read from the screen only: flip-message
    threads-ui over ssh would run as root and write the store (its index), also while full."""
    phone.home()
    phone.keys(f"{j.Phone.MESSAGES_KEY}:2500")
    phone.expect("Messages", "Open", timeout=12)
    for row in range(rows):
        deadline = time.monotonic() + (5 if row == 0 else 0)          # the first rows may still be loading
        while True:
            if number[-7:] in re.sub(r"\D", "", j.read_focused(phone.screen())):
                phone.steps.append("focus on the far end's conversation (by its number, not printed)")
                return
            if time.monotonic() >= deadline:
                break
            time.sleep(0.6)
        phone.keys(f"{j.DOWN}:600")
    raise j.JourneyError(f"the far end's conversation is not within the first {rows} rows of Messages")


def in_conversation(phone, number, *words, absent=()):
    """The far end's conversation opened from Messages: WORDS shown, none of ABSENT (the title is a real number: never
    published)."""
    far_row(phone, number)
    phone.keys(f"{j.OK}:2500")
    phone.expect(*words, absent=absent, timeout=12)
    phone.home()


def open_reply(phone, number):
    """The far-end conversation's own composer (its draft key is the conversation's): the conversation, the focused
    message's Options, Reply (the centre key opens a photo instead)."""
    far_row(phone, number)
    phone.keys(f"{j.OK}:2500")
    phone.expect("Options", "Back", timeout=12)                       # a message focused: its Options are there
    phone.keys(f"{j.LEFT_SOFT}:2000")
    phone.expect("Options", "Reply")                         # Details is further down, past the first page of rows
    phone.focus_option("Reply")
    phone.keys(f"{j.OK}:2500")
    phone.expect("New message", "Send", timeout=10)


def compose(phone, number, drafts, what, typed):
    """The far-end conversation's composer opened, holding "Test" (TYPED) or nothing. Only the run writes under its key
    (admission found no draft there), so what it loads is the run's own: a draft a refused send kept, or the draft
    written at full. That is used, erased or its attachments removed in the composer as a person would; anything else
    there (more than one draft, a text the run never types) stops the step before the composer opens."""
    state = drafts.read()
    if state["threads"] != "match":
        raise j.JourneyError(f"{what}: the far end's conversation is not under a key admission checked; nothing typed")
    held = [row for row in state["family"] if row["body"] or row["attachments"]]
    if any(row["body"] == "other" or row["attachments"] < 0 for row in held):
        raise j.JourneyError(f"{what}: the far-end conversation holds a draft the run did not write; left as it is")
    if len(held) > 1:
        raise j.JourneyError(f"{what}: the far-end conversation holds {len(held)} drafts (the composer would ask which "
                             "to open); left as they are")
    loaded = held[0] if held else {"body": "", "attachments": 0}
    open_reply(phone, number)
    if loaded["attachments"]:
        count = loaded["attachments"]
        phone.expect(f"{count} attachment{'s' if count > 1 else ''}")
        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options", "Image", "Attachments")
        phone.focus_option("Attachments")
        phone.keys(f"{j.OK}:1500")
        phone.expect("Attachments", "Remove", "Back")
        phone.keys(",".join([f"{j.LEFT_SOFT}:900"] * count))
        phone.expect("Attachments", "No attachments")
        phone.keys(f"{j.BACK}:1200")
        phone.expect("New message", absent=("attachment",))
    if loaded["body"] == "Test":
        phone.expect("Test", "Erase")
        if not typed:
            phone.keys(",".join([f"{j.RIGHT_SOFT}:300"] * 4))
    elif typed:
        phone.keys(DRAFT.WORD)
    if held:
        phone.steps.append(f"{what}: the run's own draft opened with the composer (kept by an earlier step) and was "
                           f"{'used' if typed and not loaded['attachments'] else 'emptied in the composer'}")
    if typed:
        phone.expect("New message", "Test", "Erase", absent=("attachment",))
    else:
        phone.expect("New message", absent=("Test", "attachment"))


def storage_shown(phone, label=None, caption=None):
    """Settings > System > Storage shows the free space statvfs gives (to 0.1 GB, as the page rounds it)."""
    SETTINGS.open_system_page(phone, "Storage")
    deadline = time.monotonic() + 12
    while True:
        left = free(space(phone))
        shown = {f"{max(0, left + slack) / GIB:.1f} GB free" for slack in (-SHOWN_SLACK, 0, SHOWN_SLACK)}
        text = j.read(phone.screen())
        if not j.seen(text, ["Storage", "Available"]) and any(j.shows(text, words) for words in shown):
            phone.steps.append(f"Settings > System > Storage shows {left / GIB:.1f} GB free, as statvfs says")
            if label:
                phone.publish(label, caption)
            return
        if time.monotonic() > deadline:
            raise j.JourneyError(f"Settings > System > Storage does not show the {left / GIB:.1f} GB free the phone has")
        time.sleep(1)


def receive(phone, number, prefix):
    """The far end texts; the text is in the store once, ingested (the spool empty again), and in its conversation."""
    text = fresh(phone, prefix)
    since = clock(phone)
    j.far_end("send-text", text)
    if not wait(180, lambda: copies(phone, text), every=4):
        raise j.JourneyError(f"{prefix}: the far end's text did not reach the store")
    if len(copies(phone, text)) != 1:
        raise j.JourneyError(f"{prefix}: the text is in the store more than once")
    if "stored" not in events(phone, since):
        raise j.JourneyError(f"{prefix}: the radio bridge did not say it stored the text")
    if not wait(30, lambda: call(phone, "facts", SPOOL, BALLAST_DIR, KEEPERS)["spool"] == 0):
        raise j.JourneyError(f"{prefix}: the spool is not empty after the text was stored")
    in_conversation(phone, number, text)
    phone.steps.append(f"{prefix}: the far end's text is in the store once and in its conversation")
    return text


def far_newest():
    """The far end's newest item with the phone: (in|out, text), or None."""
    done = subprocess.run([sys.executable, str(j.VOICE), "last-texts", "--count", "1"], capture_output=True, text=True,
                          timeout=240)
    rows = [line.split("\t", 1) for line in done.stdout.splitlines() if "\t" in line]
    return tuple(rows[-1]) if rows else None


def outgoing(phone, number, since, kind):
    """The phone's outgoing rows of KIND to the far end created since SINCE: [[id, status]]."""
    rows = POWER_CUT.rows(phone, "SELECT id, peer, status, kind FROM messages WHERE direction='outgoing' AND created >= ?",
                          since - 1)
    return [[row[0], row[2]] for row in rows if row[3] == kind and is_far(row[1], number)]


def outcome(phone, number, since, kind, done_word, far_check, findings, what):
    """After Send (a watch of the screen running): the store's row settled, then the screen and the far end must say
    the same. 'sent', 'refused', or 'unclean' (a finding)."""
    def settled():
        rows = outgoing(phone, number, since, kind)
        return rows if rows and not rows[-1][1].startswith(("Sending", "Partially")) else None
    rows = wait(150, settled, every=5)
    rows = rows or outgoing(phone, number, since, kind)
    status = rows[-1][1] if rows else None
    if len(rows) > 1:
        phone.watch_find(done_word)                          # stops the watch; what it saw does not settle this
        findings.append(f"{what}: {len(rows)} rows for one send")
        return "unclean"
    if status in ("Sent", "Delivered"):
        if not phone.watch_find(done_word):
            findings.append(f"{what}: the store says sent and the screen never said {done_word!r}")
            return "unclean"
        if not wait(150, lambda: far_check(far_newest()), every=10):
            findings.append(f"{what}: the store says sent and the far end has not got it")
            return "unclean"
        phone.steps.append(f"{what}: sent (the store, {done_word!r} on the screen, the far end has it)")
        return "sent"
    said = phone.watch_find("Not sent")
    if status in (None, "Failed") and said and not far_check(far_newest()):
        phone.steps.append(f"{what}: refused (\"Not sent\" on the screen, the store {'holds it as Failed' if status else 'holds no row'}, "
                           "the far end has nothing)")
        return "refused"
    findings.append(f"{what}: unclean outcome (store {status or 'no row'}, \"Not sent\" {'shown' if said else 'not shown'})")
    return "unclean"


def send_text(phone, number, drafts, findings, what):
    """A reply in the far end's conversation: "Test" in its composer, Send (OK)."""
    since = clock(phone)
    compose(phone, number, drafts, what, typed=True)
    phone.watch_start(170)
    phone.keys(f"{j.OK}:1500")
    return outcome(phone, number, since, "message", "Message sent", lambda newest: newest == ("in", "Test"),
                   findings, what)


def picker_place(phone, photo):
    """PHOTO's place in the camera folder as the picker lists it (flip-media list, the picker's own command: folders
    first, then by name; 50 a page)."""
    names, offset = [], 0
    while True:
        rows = [line.split("\t") for line in phone.ssh(f"flip-media list images {CAMERA} {offset}").splitlines()]
        names += [row[3] for row in rows if len(row) > 3 and row[1] != "meta"]
        if not any(len(row) > 2 and row[1] == "meta" and row[2] == "1" for row in rows) or offset > 20000:
            break
        offset += 50
    if photo not in names:
        raise j.JourneyError("the run's photo is not in the picker's list of the camera folder")
    return names.index(photo)


def attach(phone, photo):
    """The composer's Options, Image: the picker's Phone, DCIM, Camera, then PHOTO by its place (a page's last row is
    More, a later page's first row Previous)."""
    page, place = divmod(picker_place(phone, photo), 50)
    phone.keys(f"{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Image", "Video", "File")          # Voice note only where the carrier allows audio
    phone.focus_option("Image")
    phone.keys(f"{j.OK}:2500")
    for folder in ("Phone", "DCIM", "Camera"):
        phone.focus_option(folder, limit=40)
        phone.keys(f"{j.OK}:2500")
    for earlier in range(page):
        phone.keys(",".join([f"{j.DOWN}:250"] * ((1 if earlier else 0) + 50)) + f",{j.OK}:2500")
    if place or page:
        phone.keys(",".join([f"{j.DOWN}:250"] * ((1 if page else 0) + place)))
    phone.expect_focus("Photo")
    phone.keys(f"{j.OK}:2500")
    phone.expect("New message", "1 attachment", "Send")


def carries(phone, number, since, photo):
    """Whether the picture message sent since SINCE holds the run's PHOTO (its stored part's digest is the file's);
    None when no picture message was stored."""
    rows = outgoing(phone, number, since, "mms")
    if not rows:
        return None
    want = phone.ssh(f"sha256sum {shlex.quote(CAMERA + '/' + photo)}").split()[0]
    parts = POWER_CUT.rows(phone, "SELECT sha256 FROM mms_parts WHERE message=? AND content_type LIKE 'image/%'",
                           rows[-1][0])
    return [part[0] for part in parts] == [want]


def gallery_select(phone, count):
    """Gallery from Home, its Options, Select, the newest COUNT photos ticked, the selection's Options open."""
    phone.home()
    phone.keys(f"{j.OK}:1500,{SHARE.MENU_GALLERY}:600,{j.OK}:3500")
    phone.expect("Gallery", "Options", "Open")
    phone.keys(f"{j.LEFT_SOFT}:1200," + ",".join([f"{j.DOWN}:300"] * 6))
    phone.expect_focus("Select")
    phone.keys(f"{j.OK}:1500," + f",{j.RIGHT}:500,".join([f"{j.OK}:800"] * count) + f",{j.LEFT_SOFT}:1200")
    phone.expect("Options", "Select all", "Share", "Delete")


def newest_are(phone, made):
    """The run's photos MADE are the newest of the folder (camera names sort by time), so the first tiles are theirs."""
    names = sorted(phone.files(CAMERA))
    return bool(made) and set(made) <= set(names) and set(names[-len(made):]) == set(made)


def share_photo(phone, number, drafts, made, findings, what, full=False):
    """The run's newest photo as a picture message, from the far end's conversation: its composer's Options, Image,
    the photo, Send. Gallery's Share is not used: it opens New message, whose draft is the person's. Which file was
    picked is proved before Send by the composer's own draft (it names the file), or, when full keeps that draft from
    being saved, by the stored part's digest after Send."""
    if not newest_are(phone, made[-1:]):
        raise j.JourneyError(f"{what}: the newest photo is not the run's; nothing is shared")
    since = clock(phone)
    compose(phone, number, drafts, what, typed=False)
    attach(phone, made[-1])
    time.sleep(4)                                            # the composer's autosave (2 s) and its store write
    family = drafts.read(photo=f"{CAMERA}/{made[-1]}")["family"]
    if any(row["attachments"] and not row["photo"] for row in family):
        raise j.JourneyError(f"{what}: the composer holds another file than the run's photo; nothing sent")
    picked = any(row["photo"] for row in family)
    if not picked and not full:
        raise j.JourneyError(f"{what}: the composer's draft does not name the run's photo; nothing sent")
    phone.steps.append(f"{what}: " + ("the composer's draft names the run's photo" if picked else
                                      "the composer's draft was not saved (checked after Send by the part's digest)"))
    phone.watch_start(170)
    phone.keys(f"{j.OK}:1500")
    result = outcome(phone, number, since, "mms", "Message sent",
                     lambda newest: bool(newest) and newest[0] == "in" and IMAGE.fullmatch(newest[1]) is not None,
                     findings, what)
    phone.home()
    if carries(phone, number, since, made[-1]) is False:
        raise j.JourneyError(f"{what}: the picture message holds another file than the run's photo")
    return result


def shoot(phone, made, findings, what):
    """One photo with the camera: saved (a new complete JPEG, "Saved" shown) or refused ("Storage full" shown, no new
    or partial file). Anything else is a finding."""
    before = set(phone.ssh(f"ls -A1 {CAMERA} 2>/dev/null; true").split())
    phone.open_app("Camera", wait=4000)
    phone.expect("Capture", "Gallery", timeout=12)
    phone.watch_start(30)
    phone.keys(f"{j.OK}:300")
    wait(15, lambda: set(phone.files(CAMERA)) - before, every=1)
    time.sleep(3)
    new = sorted(set(phone.ssh(f"ls -A1 {CAMERA} 2>/dev/null; true").split()) - before)
    complete = [name for name in new if not name.startswith(".")]
    made.extend(complete)                                    # the run's, whatever else is wrong with them
    said = phone.watch_find("Saved" if new else "Storage full")
    phone.home()
    if len(new) == 1 and complete and call(phone, "photo", f"{CAMERA}/{complete[0]}")["jpeg"]:
        if not newest_are(phone, made[-1:]):
            raise j.JourneyError(f"{what}: the new photo is not the newest of the folder")
        if said:
            phone.steps.append(f"{what}: the photo is saved (a complete JPEG, the newest; \"Saved\" on the screen)")
            return "saved"
        findings.append(f"{what}: the photo is saved and the screen never said so")
    elif not new:
        if said:
            phone.steps.append(f"{what}: refused (\"Storage full\" on the screen, no file made)")
            return "refused"
        findings.append(f"{what}: no photo was saved and the screen did not say \"Storage full\"")
    else:
        findings.append(f"{what}: {len(new)} new files ({len(new) - len(complete)} partial, or not a complete JPEG) "
                        "after one press")
    return "unclean"


def draft_at_full(phone, number, drafts, findings):
    """A draft written when full, in the far end's conversation (the run's own key, empty: admission found no draft
    there and the low phase's sends cleared theirs): kept (the store and the composer have it) or refused on the
    screen. Lost without a word is a finding. A kept draft is the run's and is
    what the next text sends (the composer opens with it); the tidy-up's Delete conversation takes any left."""
    compose(phone, number, drafts, "full: a draft", typed=True)
    phone.watch_start(20)
    phone.keys(f"{j.BACK}:2000")
    time.sleep(4)
    said = phone.watch_find("not saved")
    phone.expect("Options", absent=("New message",))
    kept = any(row["body"] == "Test" for row in drafts.read()["family"])
    open_reply(phone, number)
    shown = not j.seen(j.read(phone.screen()), ["Test"])
    if kept and shown:
        phone.steps.append("full: the draft is kept (the store and the composer have it)")
    elif not kept and not shown and said:
        phone.steps.append("full: the draft is refused (\"not saved\" on the screen, nothing in the store)")
    elif not kept and not shown:
        findings.append("full: the draft was lost and the screen said nothing")
    else:
        findings.append(f"full: the draft is {'in the store' if kept else 'not in the store'} and the composer "
                        f"{'shows' if shown else 'does not show'} it")
    phone.keys(f"{j.BACK}:2000")                          # nothing changed in the composer: nothing saved
    return kept


def low_phase(phone, held, number, drafts, made, findings):
    before = space(phone)
    target = low_target(before)
    now = held.fill(target)
    if not (target - 64 * MIB <= free(now) <= target) or used_percent(now) < 95:
        raise j.JourneyError(f"low: the fill reached {free(now) // MIB} MiB free ({used_percent(now)} %), not "
                             f"{target // MIB} MiB")
    phone.steps.append(f"low: {used_percent(now)} % used, {free(now) // MIB} MiB free (stock's LOW level is "
                       f"{STOCK_LOW // MIB} MiB), root's reserve {reserve(now) // MIB} MiB")
    storage_shown(phone, "storage-95", "Settings > System > Storage with the journey's ballast taking the phone to 95 % used")
    receive(phone, number, "low")
    hard = []
    results = [send_text(phone, number, drafts, hard, "low: a text"), shoot(phone, made, hard, "low: a photo")]
    if results[1] == "saved":
        results.append(share_photo(phone, number, drafts, made, hard, "low: a picture message"))
    if hard or results[:2] != ["sent", "saved"] or results[2:] != ["sent"]:
        raise j.JourneyError("low: with 5 % free everything must work: " + "; ".join(hard or ["a write was refused"]))
    if integrity(phone):
        raise j.JourneyError("low: a store fails its integrity check")


def threshold(phone, held):
    """At stock's FULL level (usable at most 1 MiB, not yet exhausted) the bridge reports the SMS memory full within its
    30 s check, before any save has failed, as stock's SmsStorageMonitor does (DEVICE_STORAGE_FULL)."""
    since = clock(phone)
    now = held.fill(STOCK_FULL // 2)
    if free(now) > STOCK_FULL or not now["bavail"]:
        raise j.JourneyError(f"threshold: the fill reached {free(now) // 1024} KiB free, not stock's FULL level short "
                             "of exhausted")
    def reported():
        return {"threshold", "memory-0-error-0"} <= set(events(phone, since)) and \
            call(phone, "memory").items() >= FULL.items()
    if not wait(CHECK_WAIT, reported):
        raise j.JourneyError(f"threshold: at {free(now) // 1024} KiB free the bridge did not report the SMS memory "
                             f"full within {CHECK_WAIT} s (RIL 102 with 0)")
    if "nack" in events(phone, since):
        raise j.JourneyError("threshold: the memory was reported full only after a refused text")
    phone.steps.append(f"threshold: at {free(now) // 1024} KiB free (stock's FULL level) the bridge reported the SMS "
                       "memory full to the modem before any save failed (RIL 102, 0)")


def refused_text(phone, held, number, findings, exhaust=True):
    """The far end's text while the SMS memory is reported full: held by the network, nothing of it written. EXHAUST:
    the storage topped up to full first (else it stays at stock's FULL level, as threshold() left it)."""
    text = fresh(phone, "full")
    spool_before = call(phone, "names", SPOOL)
    prints = POWER_CUT.fingerprints(phone)
    if exhaust:
        now = held.fill(0, exhaust=True)                     # topped up just before the text
        if now["bavail"]:
            raise j.JourneyError(f"full: {now['bavail']} blocks are still free for unprivileged users")
    since = clock(phone)
    j.far_end("send-text", text)
    def received():
        seen = events(phone, since)
        return seen if {"nack", "stored"} & set(seen) or copies(phone, text) else None
    seen = wait(HOLD_WAIT, received, every=4) or []
    if copies(phone, text) or "stored" in seen:
        raise j.JourneyError(f"full: a text was saved although full ({free(space(phone)) // 1024} KiB free now)")
    if "nack" in seen:
        findings.append("full: the modem passed a text up although told the memory is full; the bridge refused it "
                        "with memory-full (stock's modem holds it)")
    if not call(phone, "memory").items() >= FULL.items():
        raise j.JourneyError("full: the bridge's report is no longer memory full")
    if call(phone, "names", SPOOL) != spool_before:
        raise j.JourneyError("full: the held text left a file in the spool")
    if copies(phone, text) or POWER_CUT.altered(prints, POWER_CUT.fingerprints(phone)):
        raise j.JourneyError("full: the store holds a row of the held text, or an older message changed")
    if integrity(phone):
        raise j.JourneyError("full: a store fails its integrity check while full")
    in_conversation(phone, number, "Options", absent=(text,))
    phone.steps.append(f"full: the far end's text was {'refused by the bridge' if 'nack' in seen else 'held by the network'}"
                       f" for {HOLD_WAIT} s with the memory reported full; no spool file, no row; every store intact; "
                       "its conversation does not show it")
    return text, since


def full_phase(phone, held, number, drafts, made, findings):
    now = held.fill(0, exhaust=True)
    if now["bavail"] or reserve(now) < RESERVE_FLOOR:
        raise j.JourneyError("full: the storage could not be held full with root's reserve kept")
    phone.steps.append(f"full: 0 blocks free for unprivileged users (the kernel refused the ballast one more); root's "
                       f"reserve {reserve(now) // MIB} MiB kept")
    storage_shown(phone, "storage-full", "Settings > System > Storage with the phone's storage full (root's reserve kept)")
    held_text = refused_text(phone, held, number, findings)
    kept = draft_at_full(phone, number, drafts, findings)
    held.fill(0, exhaust=True)
    send_text(phone, number, drafts, findings, "full: a text")
    held.fill(0, exhaust=True)
    shoot(phone, made, findings, "full: a photo")
    held.fill(0, exhaust=True)
    if made:
        share_photo(phone, number, drafts, made, findings, "full: a picture message", full=True)
    if integrity(phone):
        raise j.JourneyError("full: a store fails its integrity check")
    phone.steps.append("full: every store passes SQLite's integrity check")
    return held_text, kept


def recovery(phone, number, drafts, held_text, removed, findings, send=True):
    text, refused_at = held_text
    def available():
        return ("memory-1-error-0" in events(phone, removed) and
                call(phone, "memory").items() >= {"blocked": 0, "desired": 1, "applied": 1}.items())
    if not wait(150, available, every=5):
        raise j.JourneyError("after: the bridge did not report the memory available (RIL 102 with 1)")
    reported = max(stamp for stamp, kind in call(phone, "events", removed) if kind == "memory-1-error-0")
    phone.steps.append("after: the bridge reported the memory available to the modem (RIL 102, 1)")
    storage_shown(phone)
    found = wait(HELD_WAIT, lambda: copies(phone, text), every=10)
    if not found:
        findings.append(f"after: the network did not deliver the held text within {HELD_WAIT // 60} min of the memory-"
                        "available report")
    elif len(found) != 1:
        findings.append("after: the held text is in the store more than once")
    elif found[0][1] is None or found[0][1] < reported - 2:
        findings.append("after: the held text's receipt time is unknown or before the memory-available report")
    else:
        in_conversation(phone, number, text)
        late = found[0][1] - reported
        phone.steps.append(f"after: the held text arrived {int(late) // 60} min {int(late) % 60} s after the report, "
                           "once, and is in its conversation")
    receive(phone, number, "after")
    if send and send_text(phone, number, drafts, findings, "after: a text") != "sent":
        raise j.JourneyError("after: a text could not be sent with the storage free again")
    if call(phone, "facts", SPOOL, BALLAST_DIR, KEEPERS)["spool"] or integrity(phone):
        raise j.JourneyError("after: the spool is not empty or a store fails its integrity check")
    phone.steps.append("after: every store intact, the spool empty")


def tidy(phone, number, drafts, made, camera_before):
    """The run's own data, through the interface: its photos, and the far-end conversation with the run's drafts in it
    (Delete conversation removes the conversation's draft and editing sessions, flip-message delete-thread)."""
    photos = [name for name in phone.files(CAMERA) if name in made]
    if photos:
        if not newest_are(phone, photos):
            raise j.JourneyError("the run's photos are no longer the newest: left as they are")
        gallery_select(phone, len(photos))
        phone.keys(f"{j.DOWN}:300,{j.DOWN}:500")
        phone.expect_focus("Delete")
        phone.keys(f"{j.OK}:1500")
        phone.expect("Delete photos?", f"{len(photos)} photo{'s' if len(photos) > 1 else ''}", "Cancel")
        phone.keys(f"{j.LEFT_SOFT}:300")
        phone.expect("deleted", timeout=6)
    if sorted(phone.files(CAMERA)) != sorted(camera_before):
        raise j.JourneyError("the camera folder is not what it was before the journey")
    if far_conversations(phone, number):
        if drafts.read()["threads"] == "other":
            raise j.JourneyError("the far end's conversation is not under a key admission checked (its drafts are not "
                                 "known to be the run's): left as it is")
        far_row(phone, number)
        phone.keys(f"{j.LEFT_SOFT}:1200")
        phone.expect("Options", "New")
        phone.focus_option("Delete conversation")
        phone.keys(f"{j.OK}:1500")
        phone.expect("Delete conversation?", "Cancel")
        phone.keys(f"{j.LEFT_SOFT}:300")
        phone.expect_brief("deleted", 10)
        if far_conversations(phone, number):
            raise j.JourneyError("the far end's conversation is still listed after Delete")
    phone.steps.append("the run's photos, drafts and far-end conversation are removed; the camera folder is as before")


def run(phone):
    facts, number, drafts = admit(phone)
    camera_before = phone.files(CAMERA)
    made, findings = [], []
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    problem = None
    with phone.silent():
        try:
            with ballast(phone, stamp, free(facts["space"]) + CAP_SLACK) as held:
                low_phase(phone, held, number, drafts, made, findings)
                threshold(phone, held)
                held_text = full_phase(phone, held, number, drafts, made, findings)[0]
                removed = clock(phone) - 1                   # before the removal: the probe may report within seconds
            after = space(phone)
            if free(after) < free(facts["space"]) - 2 * CAP_SLACK:
                raise j.JourneyError("after: the free space did not come back with the ballast removed")
            recovery(phone, number, drafts, held_text, removed, findings)
        except (j.JourneyError, subprocess.SubprocessError) as failed:
            problem = failed
        try:
            tidy(phone, number, drafts, made, camera_before)
        except (j.JourneyError, subprocess.SubprocessError) as untidy:
            problem = j.JourneyError((f"{problem}; and " if problem else "") + f"NOT TIDIED: {untidy}")
        try:
            untouched(phone, drafts)
        except (j.JourneyError, subprocess.SubprocessError) as touched:
            problem = j.JourneyError((f"{problem}; and " if problem else "") + str(touched))
    if problem:
        raise problem
    if integrity(phone):
        raise j.JourneyError("a store fails its integrity check at the end")
    if findings:
        raise j.JourneyError("findings: " + "; ".join(findings))
    phone.home()


def main(argv):
    """`storage_full.py --remove-ballast`: remove every ballast a run left (a restart ends the keeper, never the
    ballast) and stop any keeper left; nothing else."""
    if argv != ["--remove-ballast"]:
        print(__doc__.split("\n\n")[0] + f"\n\nusage: journey.py storage_full | {RECOVERY}")
        return 2
    phone = j.Phone()
    try:
        gone = call(phone, "remove-all", BALLAST_DIR)
        print(f"removed {gone['removed']} ballast file(s); {gone['left']} other entries left in {BALLAST_DIR}")
        stopped = 0
        for place in phone.ssh(f"ls -d {KEEPERS}-* 2>/dev/null; true").split():
            if re.fullmatch(re.escape(KEEPERS) + r"-[0-9]{8}-[0-9]{6}-[0-9a-f]{8}", place):
                stopped += phone.ssh(f"python3 - {place}", stdin=POWER_CUT.DISARM).split() == ["STOPPED"]
        print(f"stopped {stopped} keeper(s)")
        return 0
    finally:
        phone.close(keep=False)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

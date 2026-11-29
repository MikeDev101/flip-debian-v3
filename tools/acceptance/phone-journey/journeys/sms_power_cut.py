"""An abrupt kernel reset during SMS receipt (crash coverage). Three times the far end sends a
text and the phone is reset by the kernel at once, with no sync and no orderly shutdown (sysrq b: a kernel crash,
not removal of electrical power). The trigger observes these coarse conditions:
  spool  the first new radio bridge spool filename
  store  a database rollback journal after a new spool filename
  after  that observed journal has disappeared
These conditions do not prove the target text's transaction or whether its spool file still exists at reset.
The trigger does not identify the run's text: it acts on the first new spool file of anyone's text and on the store's
journal of any transaction.
After each restart: the message database passes SQLite's integrity check, the text is in it exactly once (stored from
the spool at boot, or sent again by the network), every message that was there before the test is there with its
address, text, kind, direction and time unchanged (its status may change: read, delivered), and the spool is empty.
The phone is silent for the test. Restarts the phone three times.
Safety, whatever happens:
- the store is backed up on the phone first, into a new file of this run (/var/lib/flip/.power-cut-backup-RUN.sqlite,
  root only, created exclusively and synced before the first reset). The check for an earlier backup, the creation
  and the sync are one step under a root-only lock (two runs started at once: one is admitted); a run does not start
  while an earlier run's backup is still there (unresolved: check the store, then restore or remove it), and the
  backup is removed only once every check of the run has passed;
- the phone must be on no call (the radio's call snapshot exactly idle, the rule of init_radio_idle): the run does not
  start otherwise, and the trigger checks it again itself just before the reset; if a call is listed then, or the
  snapshot cannot be read, it resets nothing and hangs up nothing, leaves the reason in its folder ("aborted"), and the
  run stops with that reason, its backup kept;
- the trigger that resets the phone is a process of this run (its own folder in /run) with a lifetime of its own
  (timeout(1) kills it LIFE seconds after it started); it is killed and confirmed gone before each step returns, on
  success, failure or Ctrl-C;
- at the end only the run's own three texts are removed (flip-sms delete, the message view's Delete), each proven
  its own: absent before the run (the store's ids then), exactly the run's fresh text. Every other message is kept,
  one that arrived during the run included; when the run fails, or a text cannot be proven its own, nothing is
  removed and the journey says so."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import contextlib
import json
import re
import secrets
import shlex
import subprocess
import time

import journey as j

STORE, SPOOL = "/var/lib/flip/messages.sqlite", "/var/lib/flip/messages"
BACKUPS = "/var/lib/flip/.power-cut-backup"          # + "-RUN.sqlite"; the name before 2026-11-23 had no RUN
ADMISSION = "/var/lib/flip/.power-cut-admission.lock"  # held while a run checks for, makes and syncs its backup
WATCHERS = "/run/flip-power-cut"                     # + "-RUN-MODE/": one folder per armed trigger
LIFE = 240                                           # seconds a trigger lives at most, whatever the host does
MODES = ("spool", "store", "after")
# Whether the phone is on no call, by the rule the init service applies before it restarts the radio
# (init_radio_idle, build/tools/android-init-services.h): the radio's call snapshot, read without following a link and
# only as a regular file, is exactly "<pid>\n+FLIPCALL: idle\n", with <pid> the running flip-rild named by
# /run/flip-modem.sock.status (the producer check of tools/radio-recovery-check.py). Anything else is busy: a listed
# call (ringing, dialling, active, held), or a snapshot that cannot be read or is not the running radio's.
# calls_busy() gives None, or the reason (never a number).
NOT_IDLE = ("a call is listed", "the call snapshot cannot be read", "the call snapshot is not the running radio's")
CALLS = r'''import os, stat
def calls_busy():
    try:
        status = open("/run/flip-modem.sock.status").read().split()
        producer = int(status[0]) if len(status) >= 5 else -1
        if producer < 1 or open("/proc/%d/comm" % producer).read().strip() != "flip-rild":
            return "the call snapshot is not the running radio's"
        descriptor = os.open("/run/flip-modem.sock.calls", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            snapshot = os.read(descriptor, 4096) if stat.S_ISREG(os.fstat(descriptor).st_mode) else b""
        finally:
            os.close(descriptor)
    except (OSError, ValueError):
        return "the call snapshot cannot be read"
    if snapshot == ("%d\n+FLIPCALL: idle\n" % producer).encode():
        return None
    lines = snapshot.split(b"\n")
    if (snapshot.endswith(b"\n") and lines[0] == b"%d" % producer and len(lines) > 2 and
            all(line.startswith(b"+FLIPCALL: ") and line != b"+FLIPCALL: idle" for line in lines[1:-1])):
        return "a call is listed"
    return "the call snapshot cannot be read"
'''
# runs on the phone, detached: waits for MODE's moment (at most LIFE s) and resets the phone at once, unless the phone
# is not idle at that instant: then it resets nothing, hangs up nothing, and leaves the reason in PLACE/aborted.
# "ready" once it knows the spool's files as they were, so the far end is told to send only after that.
CUT = CALLS + r'''import os, sys, time
mode, place, life = sys.argv[1], sys.argv[2], float(sys.argv[3])
spool, journal = "/var/lib/flip/messages", "/var/lib/flip/messages.sqlite-journal"
old = set(os.listdir(spool))
open(place + "/ready", "x").close()
def new_pdu():
    return any(name.endswith(".pdu") and name not in old for name in os.listdir(spool))
end = time.monotonic() + life
stage = 0                                    # store/after: 1 once a new spool file exists, 2 once the journal did
while time.monotonic() < end:
    if mode == "spool" and new_pdu():
        break
    if mode != "spool":
        if stage == 0 and new_pdu():
            stage = 1
        if stage >= 1 and os.path.exists(journal):
            if mode == "store":
                break
            stage = 2
        if stage == 2 and not os.path.exists(journal):
            break
    time.sleep(0.0005)
else:
    sys.exit(0)
busy = calls_busy()                          # the last thing before the reset: a call now stops it
if busy:
    with open(place + "/aborted", "x") as marker:
        marker.write(busy + "\n")
    sys.exit(0)
with open("/proc/sysrq-trigger", "w") as trigger:
    trigger.write("b")
'''
# kills every process of one trigger (its argv names that trigger's script: timeout(1) and python) and removes its
# folder, or only its script when it left an "aborted" marker (kept as the evidence, until the next boot); STOPPED
# once none is left
DISARM = r'''import os, shutil, signal, sys, time
place = sys.argv[1]
script = (place + "/watch.py").encode()
def alive():
    found = []
    for pid in os.listdir("/proc"):
        if pid.isdigit() and int(pid) != os.getpid():
            try:
                argv = open("/proc/%s/cmdline" % pid, "rb").read().split(b"\0")
            except OSError:
                continue
            if script in argv:
                found.append(int(pid))
    return found
for _ in range(50):
    pids = alive()
    if not pids:
        break
    for pid in pids:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    time.sleep(0.1)
if os.path.exists(place + "/aborted"):
    for name in ("watch.py", "ready"):
        try:
            os.unlink(os.path.join(place, name))
        except FileNotFoundError:
            pass
else:
    shutil.rmtree(place, ignore_errors=True)
left = alive()
print("RUNNING %d" % len(left) if left else "STOPPED")
'''
# a new backup file of the store, never over another. Under one lock (root's own private regular file, opened without
# following a link, held 30 s at most), so two runs started at once cannot both pass: refused while any earlier
# backup is there; created exclusively (O_EXCL, root only), checked, and synced with its folder before the lock is
# let go. From then on that backup itself keeps every other run out.
BACKUP = r'''import fcntl, glob, os, sqlite3, stat, sys, time
store, path, admission = sys.argv[1], sys.argv[2], sys.argv[3]
folder = os.path.dirname(path)
try:
    lock = os.open(admission, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
except OSError:
    print("UNSAFE")
    sys.exit(0)
held = os.fstat(lock)
if not stat.S_ISREG(held.st_mode) or held.st_uid != os.geteuid() or held.st_mode & 0o077 or held.st_nlink != 1:
    print("UNSAFE")
    sys.exit(0)
end = time.monotonic() + 30
while True:
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        break
    except BlockingIOError:
        if time.monotonic() > end:
            print("BUSY")
            sys.exit(0)
        time.sleep(0.1)
left = glob.glob(os.path.join(folder, ".power-cut-backup*.sqlite"))
if left:
    print("UNRESOLVED %d" % len(left))
    sys.exit(0)
os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
try:
    source, copy = sqlite3.connect("file:%s?mode=ro" % store, uri=True), sqlite3.connect(path)
    source.backup(copy)
    checked = copy.execute("PRAGMA integrity_check").fetchone()[0]
    copy.close()
    source.close()
    for name, flags in ((path, os.O_RDONLY), (folder, os.O_RDONLY | os.O_DIRECTORY)):
        descriptor = os.open(name, flags)
        os.fsync(descriptor)
        os.close(descriptor)
except BaseException:
    os.unlink(path)
    raise
print("MADE " + checked)
'''
# every message's identity -> [status, direction, full digest, untimed digest, created digest]. Status
# changes (read, delivered) are not in a digest; a resend moves an outgoing "Failed" message's time; a "Receiving"
# multipart message gets its text, kind and address when its last part arrives, but its original created time
# never changes (message_store.py). Keep that timestamp separately without freezing those mutable fields.
FINGERPRINTS = r'''import hashlib, json, sqlite3, sys
d = sqlite3.connect("file:%s?mode=ro" % sys.argv[1], uri=True)
def digest(*fields):
    return hashlib.sha256(json.dumps(fields, default=lambda b: "bytes:" + bytes(b).hex()).encode()).hexdigest()
print(json.dumps({i: [s, w, digest(w, p, c, b, k), digest(w, p, b, k), digest(c)] for i, w, p, c, b, s, k in
                  d.execute("SELECT id, direction, peer, created, body, status, kind FROM messages")}))
'''
READ = r'''import json, sqlite3, sys
d = sqlite3.connect("file:%s?mode=ro" % sys.argv[1], uri=True)
print(json.dumps(d.execute(sys.argv[2], sys.argv[3:]).fetchall()))
'''


def flip(*arguments, timeout=30):
    return subprocess.run([str(j.FLIP), *arguments], capture_output=True, text=True, timeout=timeout)


def boot_id():
    try:
        done = flip("ssh", "cat /proc/sys/kernel/random/boot_id", timeout=15)
    except subprocess.TimeoutExpired:
        return None
    return done.stdout.strip().splitlines()[-1] if done.returncode == 0 and done.stdout.strip() else None


def rows(phone, sql, *args):
    """The rows of a query of the message store, read on the phone (never printed)."""
    return json.loads(phone.ssh("python3 - " + " ".join(shlex.quote(str(a)) for a in (STORE, sql, *args)), stdin=READ))


def query(phone, sql, *args):
    """One value from the message store, read on the phone."""
    return str(rows(phone, sql, *args)[0][0])


def fingerprints(phone):
    """Every message of the store as FINGERPRINTS gives it (identities and digests: no content leaves the phone)."""
    return json.loads(phone.ssh(f"python3 - {STORE}", stdin=FINGERPRINTS))


def altered(before, now):
    """How many messages of BEFORE are gone from NOW, or changed in what cannot change for them as they were then."""
    def kept(held, was):
        status, direction, fixed, untimed, created = was
        if status == "Receiving":
            return held[1] == direction and held[4] == created
        if status == "Failed":
            return held[3] == untimed
        return held[2] == fixed
    return sum(identity not in now or not kept(now[identity], was) for identity, was in before.items())


def spooled(phone):
    return int(phone.ssh(f"ls {SPOOL} | grep -c '\\.pdu$'; true").strip() or 0)


def disarm(phone, place):
    """Kill the trigger in PLACE and confirm it is gone: None, or what could not be confirmed."""
    try:
        if phone.ssh(f"python3 - {place}", stdin=DISARM, timeout=30).split() == ["STOPPED"]:
            return None
    except (j.JourneyError, subprocess.SubprocessError):
        pass
    return f"the reset trigger could not be confirmed stopped on the phone (it ends on its own within {LIFE} s)"


@contextlib.contextmanager
def armed(phone, place, mode, script=None):
    """The trigger of MODE (SCRIPT: CUT, or another journey's, e.g. mms_power_cut's) running on the phone for the
    block, and killed (confirmed) when the block ends, however it ends. A failure to confirm is said beside the
    block's own failure, never instead of it."""
    try:
        phone.ssh(f"mkdir -m 700 {place} && cat > {place}/watch.py || exit 1\n"
                  f"setsid timeout -s KILL {LIFE} python3 {place}/watch.py {mode} {place} {LIFE} </dev/null >/dev/null 2>&1 &\n"
                  f"i=0; while [ ! -e {place}/ready ] && [ $i -lt 100 ]; do sleep 0.1; i=$((i+1)); done; [ -e {place}/ready ]",
                  stdin=script or CUT)
        yield
    except BaseException as problem:
        left = disarm(phone, place)
        if left and isinstance(problem, (j.JourneyError, subprocess.SubprocessError)):
            raise j.JourneyError(f"{problem}; and {left}") from problem
        if left:
            print(f"  {left}", file=sys.stderr)
        raise
    left = disarm(phone, place)
    if left:
        raise j.JourneyError(left)


def aborted(phone, place):
    """The reason the trigger in PLACE gave for not resetting (one of NOT_IDLE), or ""; "" too while the phone cannot
    be reached (it may be resetting)."""
    try:
        said = phone.ssh(f"cat {place}/aborted 2>/dev/null; true", timeout=15).strip()
    except (j.JourneyError, subprocess.SubprocessError):
        return ""
    return said if said in NOT_IDLE or not said else "a reason it does not know"


def fresh_text(phone, mode):
    """A text for MODE that no message in the store has: its copy in the store can only be this run's."""
    for _ in range(5):
        text = f"cut {mode} {j.words(3)}"
        if query(phone, "SELECT count(*) FROM messages WHERE body=?", text) == "0":
            return text
    raise j.JourneyError(f"{mode}: no test text unused in the store was found")


def call_state(phone):
    """'IDLE', or why the phone is not (one of NOT_IDLE): the radio's call snapshot, read on the phone (CALLS). The one
    reader every journey that must not disturb a call uses."""
    return phone.ssh("python3 -", stdin=CALLS + "print(calls_busy() or 'IDLE')\n").strip()


def ensure_idle(phone, wait=120):
    """The phone on no call before a run starts (the radio's call snapshot exactly idle). A snapshot that cannot be
    read yet (the radio still starting, e.g. just after another run's reset) is waited for, WAIT seconds at most; a
    call listed stops the run at once. Nothing is started, sent or backed up otherwise."""
    deadline = time.monotonic() + wait
    while True:
        busy = call_state(phone)
        if busy == "IDLE":
            return
        if busy == "a call is listed" or time.monotonic() > deadline:
            raise j.JourneyError(f"the phone is not idle ({busy if busy in NOT_IDLE else 'not known'}): nothing was "
                                 "started, sent or backed up")
        time.sleep(5)


def reset_during(phone, place, mode, script, act, limit=300):
    """MODE's trigger (SCRIPT) armed in PLACE, ACT() done, the phone's reset awaited (a new boot), the new boot
    committed. Shared by every power-cut journey (texts, picture messages, contacts, settings)."""
    was = boot_id()
    if not was:
        raise j.JourneyError(f"{mode}: the phone's boot cannot be read, so its reset could not be told")
    with armed(phone, place, mode, script):
        try:
            act()
            interrupted = None
        except (j.JourneyError, subprocess.SubprocessError) as problem:
            # the reset can come while the key that caused the write is still being sent (found 2026-11-26,
            # settings_power_cut): that failure is the reset itself only if a new boot follows
            interrupted = problem
        deadline = time.monotonic() + (limit if interrupted is None else 120)
        while True:                                                # down, then up with a new boot
            now = boot_id()
            if now and now != was:
                break
            if interrupted is not None and now == was and time.monotonic() > deadline - 100:
                raise interrupted                                  # the phone is up on the same boot: a real failure
            reason = aborted(phone, place) if now else ""
            if reason:
                raise j.JourneyError(f"{mode}: the reset was aborted on the phone: {reason}; nothing was reset or hung up")
            if time.monotonic() > deadline:
                raise j.JourneyError(f"{mode}: the phone was not reset (the moment never came)")
            time.sleep(3)
    committed = flip("commit", timeout=60)
    if committed.returncode or "committed" not in committed.stdout:
        raise j.JourneyError(f"{mode}: the boot after the reset could not be committed")
    phone.steps.append(f"{mode}: a new boot was observed and committed on the main root; the trigger phase is coarse")


def cut(phone, mode, run, before):
    """One reset at MODE's moment and its checks. Returns {the identity of the run's text in the store: its text}."""
    if spooled(phone):
        raise j.JourneyError("the spool holds a text already; this journey starts from an empty spool")
    text = fresh_text(phone, mode)
    reset_during(phone, f"{WATCHERS}-{run}-{mode}", mode, CUT, lambda: j.far_end("send-text", text))
    deadline = time.monotonic() + 420                              # the radio, the boot's ingest, a resent text
    while True:
        try:
            count = int(query(phone, "SELECT count(*) FROM messages WHERE body=?", text))
        except (j.JourneyError, ValueError):
            count = 0
        if count:
            break
        if time.monotonic() > deadline:
            raise j.JourneyError(f"{mode}: the text is not in the store 7 minutes after the restart "
                                 f"({spooled(phone)} spool files)")
        time.sleep(5)
    time.sleep(20)                                                 # a late second copy would show by now
    integrity = query(phone, "PRAGMA integrity_check")
    mine = [row[0] for row in rows(phone, "SELECT id FROM messages WHERE body=?", text)]
    changed = altered(before, fingerprints(phone))
    left = spooled(phone)
    if integrity != "ok":
        raise j.JourneyError(f"{mode}: the message store fails SQLite's integrity check after the reset")
    if len(mine) != 1:
        raise j.JourneyError(f"{mode}: the text is in the store {len(mine)} times")
    if mine[0] in before:
        raise j.JourneyError(f"{mode}: the text's copy in the store is not new; it cannot be told the run's own")
    if changed:
        raise j.JourneyError(f"{mode}: {changed} messages that were in the store before the test are gone or changed "
                             "after the reset")
    if left:
        raise j.JourneyError(f"{mode}: {left} spool files are left after the restart")
    phone.steps.append(f"{mode}: the store passes its integrity check; the text is in it once; every older message is "
                       "there unchanged; the spool is empty")
    # A service-centre timestamp can survive network redelivery. These observations establish a single stored
    # copy after restart, not whether its bytes came from the old spool or a new network delivery.
    phone.steps.append(f"{mode}: recovery source and exact target transaction phase are not determined")
    return {mine[0]: text}


def check_own(phone, own, cleared=False):
    """Each fresh phase text must still have its exact recorded identity, or no copy after cleanup."""
    if not own or not all(re.fullmatch(r"[0-9a-f]{32,64}", identity) for identity in own):
        raise j.JourneyError("the run's texts cannot be identified; nothing is removed")
    copies = dict(rows(phone, "SELECT id, body FROM messages WHERE body IN (%s)" %
                       ",".join("?" * len(own)), *own.values()))
    if copies != ({} if cleared else own):
        raise j.JourneyError("the run's texts have missing, replaced or extra copies; nothing further is removed")


def remove_own(phone, own):
    """Remove the run's own texts (OWN: identity -> text) one by one, each only while it is still exactly that text,
    and prove every other message is still there unchanged (older ones, and any that arrived during the run)."""
    held = fingerprints(phone)
    check_own(phone, own)
    for identity in own:
        phone.ssh(f"flip-sms delete {identity}")
    now = fingerprints(phone)
    if set(now) & set(own):
        raise j.JourneyError("a text of the run is still in the store after flip-sms delete")
    check_own(phone, own, cleared=True)
    if altered({identity: was for identity, was in held.items() if identity not in own}, now):
        raise j.JourneyError("STOP: a message that is not the run's is gone or changed after the run's texts were removed")
    phone.steps.append(f"the run's {len(own)} texts are removed by their identities; every other message is kept")


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("the far end is not running (tools/telephony/far-end/voice.py start)")
    if phone.ssh("cat /run/flip-root").strip() != "main":
        raise j.JourneyError("the phone is not on its main root")
    if query(phone, "PRAGMA integrity_check") != "ok":
        raise j.JourneyError("the message store fails its integrity check before the test")
    ensure_idle(phone)
    run = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(4)
    backup = f"{BACKUPS}-{run}.sqlite"
    made = phone.ssh(f"python3 - {STORE} {backup} {ADMISSION}", stdin=BACKUP).split()
    if made == ["BUSY"]:
        raise j.JourneyError("another run held the admission lock for 30 s; this one did not start")
    if made == ["UNSAFE"]:
        raise j.JourneyError(f"the admission lock {ADMISSION} is not root's own private file; this run did not start")
    if made[:1] == ["UNRESOLVED"]:
        raise j.JourneyError(f"{made[1]} backup(s) of the message store from an earlier run are on the phone "
                             f"({BACKUPS}*.sqlite): resolve each first (check the store; restore or remove the backup)")
    if made != ["MADE", "ok"]:
        raise j.JourneyError("the message store's backup could not be made, or fails its integrity check")
    phone.steps.append("the message store is backed up on the phone first, into a new file of this run")
    try:
        with phone.silent():
            before, own = fingerprints(phone), {}
            for mode in MODES:
                own.update(cut(phone, mode, run, before))
                check_own(phone, own)
            remove_own(phone, own)
        if query(phone, "PRAGMA integrity_check") != "ok":
            raise j.JourneyError("the message store fails its integrity check after the run's texts were removed")
    except BaseException as problem:
        kept = (f"the store's backup is kept at {backup} (no later run starts until it is resolved); "
                "any text of the run is left in the store")
        if isinstance(problem, (j.JourneyError, subprocess.SubprocessError)):
            raise j.JourneyError(f"{problem}; {kept}") from problem
        print(f"  {kept}", file=sys.stderr)
        raise
    phone.ssh(f"rm -- {backup}")
    phone.steps.append("every check passed: the run's backup is removed")
    phone.home()

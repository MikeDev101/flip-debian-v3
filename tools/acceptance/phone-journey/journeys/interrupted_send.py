"""A real interrupted send (the stale-"Sending" fix, tools/platform/sqlite-durability/stale-sending, installed since
7bfc347a). The phone's own sender (flip-sms send) texts the test far end, and is stopped and then killed at
a chosen point of its submission. Three phases, one per place that settles a dead sender's row:
  before/event      the sender is stopped when it is about to submit (its AT+CMGS never reaches the radio adapter);
                    killed; then flip-sms-event (what the radio bridge runs for every incoming text) settles the row
  inflight/messages the submission reaches the radio adapter (it is in flight to the network), then the sender is
                    stopped, the conversation is read on the screen ("Sending..."), and the sender killed; then opening
                    Messages (the interface's own flip-message run, as its user) settles the row
  before/send       as the first, then the sender's next run (a second text, sent normally) settles the row before
                    it submits its own text
Each phase checks: while the stopped sender holds the modem lock its row is "Sending 0/1", the lock is busy, and a
settle run leaves the row as it is; after the kill the sender is gone, and the named run turns the row into
"Unconfirmed" (never Failed, never deleted); Resend is refused (flip-message resend and flip-sms resend: a non-zero
exit, the row and its time unchanged, still one copy). The interrupted phase also reads the conversation once settled:
the bubble shows neither "Sending..." nor "Not sent" (the interface's rule for Unconfirmed: a plain bubble, no Resend).
At the end the far end's conversation is read: a text never submitted ("before") must not have arrived (anything else
means something sent it); the in-flight text's arrival is recorded, never required (the adapter's answer is recorded
too); none arrived twice.

The hook: flip-sms reads its radio adapter socket from FLIP_MODEM_SOCK (production code, unchanged). The sender is
started by a relay of this run (a process in its own folder in /run, alive at most LIFE seconds) with that variable
pointing at the relay's own socket; the relay passes each command to the real adapter (/run/flip-modem.sock) and its
answer back, and at the AT+CMGS either holds it back ("before") or passes it on whole and then stops the sender
("inflight"). The adapter sees an ordinary client: one command per connection, read whole, answered; the relay keeps
the connection and reads the answer itself (the adapter waits for the radio's answer whatever the client does, and a
reply to a gone client is an ignored EPIPE: flip-rild ignores SIGPIPE and serves each client on its own thread). The
modem is never touched otherwise: no reset, no AT command of this run's own. The sender is a child of the relay tied
to it (PR_SET_PDEATHSIG SIGKILL): it never outlives the relay, so it cannot stay stopped holding the modem lock; the
relay kills it HOLD seconds after stopping it at most; a stopped sender holds no store transaction (its row was
committed before its first command). Only SIGSTOP and SIGKILL are used, on the run's own sender process.

Admission (nothing is started, sent or written otherwise): the far end runs and its number is set up on this host; the
phone is on its main root; it is on no call (the radio's call snapshot exactly idle, the rule sms_power_cut uses);
the message store passes its integrity check and holds no message already "Sending" (text or picture), so every row
settled in the run is the run's own; the modem lock exists, is a regular file and is free; the installed code has the
fix (settle_stale_sending in the store and its three callers; flip-sms reads FLIP_MODEM_SOCK); no earlier run's relay
folder is left. Before each phase the call snapshot is read again.

Cleanup: the run's own rows (each new in the run, exactly its fresh text, one copy) are removed with flip-sms delete
by their identities; every other message is proven unchanged (sms_power_cut.remove_own). When a relay could not be
confirmed stopped, nothing is removed and the journey says so.

Not covered: a picture message (MMS) left sending: its submission is an HTTP POST to the carrier's MMSC over mobile
data, which this line refuses (GAPS #33); the MMS settle is covered on the host (stale-sending test_stale_sending.py,
27 cases). A power cut or reset mid-send (a kill is not a reset: the kernel releases the lock the same way, but the
radio and the store are not restarted). The adapter's EPIPE path (the relay keeps the adapter's connection). Nothing
is published: the conversation shows the far end's real number. Needs tools/telephony/far-end; no number is printed."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import contextlib
import inspect
import json
import re
import secrets
import shlex
import subprocess
import time

import journey as j

spc = j.load("sms_power_cut")             # its store readers, call rule, relay killer and own-row removal

ADAPTER = "/run/flip-modem.sock"
PLACES = "/run/flip-interrupt"            # + "-RUN-PHASE/": one folder per relay
LIFE = 300                                # s: a relay (and so its sender) lives at most this long, whatever the host does
HOLD = 120                                # s: a sender is held stopped at most this long, then the relay kills it
NUMBER = pathlib.Path.home() / ".local/share/flip-far-end/voice-number"
PHASES = (("before", "event"), ("inflight", "messages"), ("before", "send"))
# each phase's text: "cut TAG word word word" (sms_power_cut.fresh_text), short so a list row shows its start whole;
# "be" and "bs" are never submitted, "ns" is the next text of the send phase
TAGS = {("before", "event"): "be", ("inflight", "messages"): "im", ("before", "send"): "bs"}
NEVER_SUBMITTED = ("be", "bs")
FIX = ("def settle_stale_sending", 'settle_stale_sending(held=("message",))', "store.settle_stale_sending",
       "store.settle_stale_sending()", 'os.environ.get("FLIP_MODEM_SOCK"')


def kill_point(mode, line):
    """What the relay does with one command line of the sender. "forward": to the adapter, its answer back. At the
    submission (AT+CMGS) of mode "before": "hold" (the sender is stopped; the command never reaches the adapter); of
    mode "inflight": "forward-hold" (the command reaches the adapter whole, then the sender is stopped)."""
    if mode not in ("before", "inflight"):
        raise ValueError("no such kill point")
    if not line.startswith(b"AT+CMGS="):
        return "forward"
    return "hold" if mode == "before" else "forward-hold"


# runs on the phone, detached (setsid, timeout -s KILL LIFE): starts the sender (spec.json, read once and removed) with
# FLIP_MODEM_SOCK on its own socket, relays it, and at the kill point stops it and later kills it. Leaves its states
# as files in PLACE: ready (the sender's pid), commands (their names only, never a PDU: it holds the number), held,
# killed, adapter (accepted / refused / unclear / no answer / never sent), exited (the sender's exit code), done.
RELAY = "import ctypes, json, os, signal, socket, subprocess, sys, threading, time\n" + \
    inspect.getsource(kill_point) + r'''
place, mode, adapter, hold, life = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4]), float(sys.argv[5])
end = time.monotonic() + life
def mark(name, text=""):
    temporary = os.path.join(place, "." + name)
    with open(temporary, "w") as out:
        out.write(text)
    os.rename(temporary, os.path.join(place, name))
with open(os.path.join(place, "spec.json")) as source:
    spec = json.load(source)
os.unlink(os.path.join(place, "spec.json"))
path = os.path.join(place, "modem.sock")
listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
listener.bind(path)
os.chmod(path, 0o600)
listener.listen(4)
listener.settimeout(0.1)
relay = os.getpid()
libc = ctypes.CDLL(None, use_errno=True)
def tied():
    libc.prctl(1, signal.SIGKILL)                  # PR_SET_PDEATHSIG: the sender dies with the relay
    if os.getppid() != relay:                      # the relay died before that: never run untied
        os._exit(1)
with open(os.path.join(place, "sender.out"), "wb") as out:
    sender = subprocess.Popen(spec["argv"], env=dict(os.environ, **spec.get("env", {}), FLIP_MODEM_SOCK=path),
                              stdin=subprocess.DEVNULL, stdout=out, stderr=out, preexec_fn=tied, close_fds=True)
mark("ready", str(sender.pid))
names = []
def command_of(connection):
    connection.settimeout(5)
    data = b""
    try:
        while b"\n" not in data and len(data) < 8192:
            chunk = connection.recv(4096)
            if not chunk:
                break
            data += chunk
    except OSError:
        pass
    return data.split(b"\n")[0].rstrip(b"\r")
def upstream(line):
    link = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    link.settimeout(80)
    link.connect(adapter)
    link.sendall(line + b"\n")
    link.shutdown(socket.SHUT_WR)
    return link
def drain(link):
    data = b""
    try:
        while len(data) < 65536:
            chunk = link.recv(4096)
            if not chunk:
                break
            data += chunk
    except OSError:
        pass
    link.close()
    return data
def answer(data):
    lines = data.decode(errors="replace").replace("\r", "").strip().splitlines()
    if not lines:
        return "no answer"
    if lines[-1] == "OK" and any(line.startswith("+CMGS:") for line in lines):
        return "accepted"
    return "refused" if lines[-1].startswith(("ERROR", "+CMS ERROR", "+CME ERROR")) else "unclear"
def stopped(pid):
    try:
        return open("/proc/%d/stat" % pid).read().rsplit(")", 1)[1].split()[0] in ("T", "t")
    except (OSError, IndexError):
        return False
while time.monotonic() < end:
    if sender.poll() is not None:
        mark("exited", str(sender.returncode))
        mark("done", "exited")
        sys.exit(0)
    try:
        connection, _ = listener.accept()
    except socket.timeout:
        continue
    line = command_of(connection)
    action = kill_point(mode, line)
    names.append(line.split(b"=")[0].decode("ascii", "replace")[:16])
    mark("commands", ",".join(names))
    if action == "forward":
        try:
            connection.sendall(drain(upstream(line)))
        except OSError:
            pass
        connection.close()
        continue
    link = upstream(line) if action == "forward-hold" else None    # the whole command is with the adapter first
    os.kill(sender.pid, signal.SIGSTOP)
    while not stopped(sender.pid) and sender.poll() is None:
        time.sleep(0.005)
    reply = {}
    reader = threading.Thread(target=lambda: reply.update(data=drain(link)), daemon=True) if link else None
    if reader:
        reader.start()
    mark("held", action)
    limit = min(end, time.monotonic() + hold)
    while time.monotonic() < limit and not os.path.exists(os.path.join(place, "kill")):
        time.sleep(0.05)
    os.kill(sender.pid, signal.SIGKILL)
    sender.wait()
    connection.close()
    mark("killed", "asked" if os.path.exists(os.path.join(place, "kill")) else "held too long")
    if reader:
        reader.join(max(0.0, end - time.monotonic()))
        mark("adapter", "no answer yet" if reader.is_alive() else answer(reply.get("data", b"")))
    else:
        mark("adapter", "never sent")
    mark("done", "killed")
    sys.exit(0)
if sender.poll() is None:
    os.kill(sender.pid, signal.SIGKILL)
    sender.wait()
mark("done", "expired")
'''

# the modem lock as a settle sees it: opened read-only without following a link, taken without waiting
LOCK_STATE = r'''import fcntl, os, stat
def lock_state(path):
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "unsafe"
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return "unsafe"
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "busy"
        return "free"
    finally:
        os.close(descriptor)
'''
# admission facts, read on the phone (ROOT: "/"; a fixture folder in the host tests); counts and words only
FACTS = spc.CALLS + LOCK_STATE + r'''import glob, json, sqlite3, sys
root = sys.argv[1]
def at(path):
    return os.path.join(root, path.lstrip("/"))
facts = {"calls": calls_busy()}
try:
    facts["root"] = open(at("/run/flip-root")).read().strip()
except OSError:
    facts["root"] = None
try:
    d = sqlite3.connect("file:%s?mode=ro" % at("/var/lib/flip/messages.sqlite"), uri=True)
    facts["integrity"] = d.execute("PRAGMA integrity_check").fetchone()[0]
    facts["sending"] = d.execute("SELECT count(*) FROM messages WHERE direction='outgoing' AND status LIKE 'Sending%'").fetchone()[0]
    mms = d.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mms'").fetchone()
    facts["mms_sending"] = d.execute("SELECT count(*) FROM mms WHERE state='sending'").fetchone()[0] if mms else 0
    d.close()
except sqlite3.Error:
    facts["integrity"] = None
facts["lock"] = lock_state(at("/run/lock/flip-modem.lock"))
code = ""
for name in ("/usr/local/lib/flip/message_store.py", "/usr/local/sbin/flip-sms", "/usr/local/sbin/flip-message",
             "/usr/local/sbin/flip-sms-event"):
    try:
        code += open(at(name)).read() + "\0"
    except OSError:
        code += "\0"
parts = code.split("\0")
facts["fix"] = [parts[0].count(FIX[0]) == 1, FIX[1] in parts[1], FIX[2] in parts[2], FIX[3] in parts[3], FIX[4] in parts[1]]
facts["relays"] = len(glob.glob(at("/run/flip-interrupt-*")))
print(json.dumps(facts))
'''
FACTS = "FIX = " + json.dumps(FIX) + "\n" + FACTS

# a command run on the phone with one message's status and time read just before and just after it; the spec (JSON
# on stdin: the command may hold the far end's number) never comes back, nor the command's output: its exit code only
OBSERVED = r'''import json, sqlite3, subprocess, sys
spec = json.loads(sys.stdin.readline())
def row():
    d = sqlite3.connect("file:/var/lib/flip/messages.sqlite?mode=ro", uri=True)
    try:
        found = d.execute("SELECT status, created FROM messages WHERE id=?", (spec["id"],)).fetchone()
    finally:
        d.close()
    return list(found) if found else None
before = row()
done = subprocess.run(spec["argv"], stdin=subprocess.DEVNULL, capture_output=True, timeout=spec.get("timeout", 150))
print(json.dumps({"before": before, "code": done.returncode, "after": row()}))
'''


def refusal(facts):
    """Why this run must not start on a phone with these FACTS (FACTS's own words), or None."""
    if facts.get("calls"):
        return f"the phone is not idle ({facts['calls'] if facts['calls'] in spc.NOT_IDLE else 'not known'})"
    if facts.get("root") != "main":
        return "the phone is not on its main root"
    if facts.get("integrity") != "ok":
        return "the message store's state is unknown (unreadable, or it fails its integrity check)"
    if facts.get("sending") or facts.get("mms_sending"):
        return ("the message store already holds a message in Sending (a send under way, or one left by an earlier "
                "sender): a settle in this run would not be the run's own alone")
    lock = facts.get("lock")
    if lock != "free":
        return {"busy": "a sender or the SIM setup holds the modem lock",
                "absent": "the modem lock does not exist (no settle can run before flip-modem creates it)"}.get(
                    lock, "the modem lock is not a plain file")
    if not (isinstance(facts.get("fix"), list) and len(facts["fix"]) == len(FIX) and all(facts["fix"])):
        return "the stale-Sending fix (settle_stale_sending, its three callers, FLIP_MODEM_SOCK) is not installed"
    if facts.get("relays"):
        return f"an earlier run's relay folder is on the phone ({PLACES}-*): check it is stopped, then remove it"
    return None


def far_number():
    """The far end's own number (a private file of this host, never printed)."""
    number = NUMBER.read_text().strip() if NUMBER.is_file() else ""
    if not re.fullmatch(r"\+?[0-9]{10,15}", number):
        raise j.JourneyError("no far end number is set up on this host (tools/telephony/far-end: voice-number)")
    return number


def own_row(found, earlier, text):
    """The identity of the run's row of TEXT: FOUND is [(id, status)] of outgoing rows with that text now; exactly one,
    and not one of EARLIER (the identities before the run)."""
    if len(found) != 1:
        raise j.JourneyError(f"the run's text is in the store {len(found)} times, not once")
    identity = found[0][0]
    if identity in earlier or not re.fullmatch(r"[0-9a-f]{32,64}", identity):
        raise j.JourneyError("the run's row is not new in the run; it cannot be told the run's own")
    return identity


def observed(phone, identity, argv, timeout=150):
    """Run ARGV on the phone and read the row's [status, created] just before and just after: (before, code, after)."""
    spec = json.dumps({"id": identity, "argv": argv, "timeout": timeout})
    done = json.loads(phone.ssh("python3 -c " + shlex.quote(OBSERVED), stdin=spec + "\n", timeout=timeout + 30))
    return done["before"], done["code"], done["after"]


class Relay:
    def __init__(self, phone, place):
        self.phone, self.place = phone, place

    def read(self, name):
        said = self.phone.ssh(f"cat {self.place}/{name} 2>/dev/null; true", timeout=15).strip()
        return said or None

    def wait(self, names, seconds):
        """The first of NAMES the relay has left, with what it says: (name, text); (None, None) after SECONDS."""
        deadline = time.monotonic() + seconds
        while True:
            present = self.phone.ssh(f"cd {self.place} 2>/dev/null && ls; true", timeout=15).split()
            for name in names:
                if name in present:
                    return name, self.read(name) or ""
            if time.monotonic() > deadline:
                return None, None
            time.sleep(0.5)

    def kill(self):
        self.phone.ssh(f": > {self.place}/kill")


def stop_relay(phone, place, pid):
    """Kill the relay of PLACE (sms_power_cut's DISARM: every process whose argv names its script) and confirm its
    sender PID gone too. None, or what could not be confirmed."""
    try:
        if phone.ssh(f"python3 - {place}", stdin=spc.DISARM, timeout=30).split() != ["STOPPED"]:
            return f"the relay in {place} could not be confirmed stopped (it ends on its own within {LIFE} s)"
        if pid and phone.ssh(f"tr '\\0' ' ' < /proc/{int(pid)}/cmdline 2>/dev/null | grep -c flip-sms; true",
                             timeout=15).strip() not in ("", "0"):
            return f"the run's sender (pid {int(pid)}) is still running"
    except (j.JourneyError, subprocess.SubprocessError):
        return f"the relay in {place} could not be confirmed stopped (it ends on its own within {LIFE} s)"
    return None


@contextlib.contextmanager
def relayed(phone, place, mode, argv, stopped):
    """A relay of MODE running ARGV on the phone for the block; killed, and its sender confirmed gone, however the
    block ends (STOPPED["all"] becomes False when that cannot be confirmed). A failure to confirm is said beside the
    block's own failure, never instead of it."""
    relay = Relay(phone, place)
    pid = None
    try:
        phone.ssh(f"mkdir -m 700 {place} && cat > {place}/watch.py", stdin=RELAY)
        phone.ssh(f"umask 077 && cat > {place}/spec.json", stdin=json.dumps({"argv": argv}))
        phone.ssh(f"setsid timeout -s KILL {LIFE} python3 {place}/watch.py {place} {mode} {ADAPTER} {HOLD} {LIFE - 15} "
                  f"</dev/null >/dev/null 2>&1 &\n"
                  f"i=0; while [ ! -e {place}/ready ] && [ ! -e {place}/done ] && [ $i -lt 100 ]; do sleep 0.1; "
                  f"i=$((i+1)); done; [ -e {place}/ready ]")
        pid = relay.read("ready")
        yield relay
    except BaseException as problem:
        left = stop_relay(phone, place, pid)
        if left:
            stopped["all"] = False
            if isinstance(problem, (j.JourneyError, subprocess.SubprocessError)):
                raise j.JourneyError(f"{problem}; and {left}") from problem
            print(f"  {left}", file=sys.stderr)
        raise
    left = stop_relay(phone, place, pid)
    if left:
        stopped["all"] = False
        raise j.JourneyError(left)


def idle(phone, what):
    busy = spc.call_state(phone)
    if busy != "IDLE":
        raise j.JourneyError(f"{what}: the phone is not idle ({busy if busy in spc.NOT_IDLE else 'not known'}); "
                             "nothing more is sent")


def conversation(phone, text, *words, absent=(), peer=None):
    """Messages (the interface runs flip-message, its settle included), the run's conversation at the top, opened:
    TEXT and WORDS on the screen, none of ABSENT. The title shows a real number: never published. PEER (the far end's
    number) identifies the focused row by its first line, which reads reliably; it is compared here, never printed."""
    phone.home()
    phone.keys(f"{phone.MESSAGES_KEY}:2500")
    head = " ".join(text.split()[:3])                  # a long preview is cut at the row's end
    phone.expect("Messages", head, timeout=12)
    if peer:
        # the focused row's second line (the preview: small grey text on the dark band) does not read reliably
        # (dst_change, 2026-11-24: "cut s2 pearl lemon" read as "var crit cd nocarl laman"); its first line, the
        # conversation's number, does: the last 7 digits of the run's far end must be on it
        wanted = re.sub(r"\D", "", peer)[-7:]
        deadline = time.monotonic() + 5
        while wanted not in re.sub(r"\D", "", j.read_focused(phone.screen())):
            if time.monotonic() > deadline:
                raise j.JourneyError("the focus is not on the run's conversation")
            time.sleep(0.6)
        phone.steps.append("focus on the run's conversation (by its number, not printed)")
    else:
        phone.expect_focus(*[word for word in text.split()[:4] if word.isalpha()])
    phone.keys(f"{j.OK}:2500")
    phone.expect(text, *words, absent=absent, timeout=12)
    phone.home()


def status_of(phone, identity):
    found = spc.rows(phone, "SELECT status FROM messages WHERE id=?", identity)
    return found[0][0] if found else None


def interrupt(phone, run, point, settler, number, earlier, own, stopped, notes):
    """One phase: the sender interrupted at POINT, its row settled by SETTLER. OWN gains the phase's rows."""
    label = f"{point}/{settler}"
    idle(phone, label)
    text = spc.fresh_text(phone, TAGS[(point, settler)])
    place = f"{PLACES}-{run}-{point}-{settler}"
    with relayed(phone, place, point, ["flip-sms", "send", number, text], stopped) as relay:
        state, said = relay.wait(("held", "done"), 60)
        if state != "held":
            raise j.JourneyError(f"{label}: the sender did not reach its submission ({relay.read('exited') or 'no exit'} "
                                 f"exit code; commands {relay.read('commands') or 'none'})")
        identity = own_row(spc.rows(phone, "SELECT id, status FROM messages WHERE body=? AND direction='outgoing'", text),
                           earlier, text)
        own[identity] = text
        if said != ("hold" if point == "before" else "forward-hold") or relay.read("commands") != "AT+CMGF,AT+CMGS":
            raise j.JourneyError(f"{label}: the relay stopped the sender somewhere else than at its submission")
        if status_of(phone, identity) != "Sending 0/1":
            raise j.JourneyError(f"{label}: the stopped sender's row is not 'Sending 0/1'")
        if phone.ssh("python3 - /run/lock/flip-modem.lock", stdin=LOCK_STATE + "import sys\nprint(lock_state(sys.argv[1]))\n").strip() != "busy":
            raise j.JourneyError(f"{label}: the stopped sender does not hold the modem lock")
        before, code, after = observed(phone, identity, ["flip-sms-event"])
        if (before or [None])[0] != "Sending 0/1" or (after or [None])[0] != "Sending 0/1":
            raise j.JourneyError(f"{label}: a settle run changed the row while its sender held the lock")
        phone.steps.append(f"{label}: the sender stopped {'before' if point == 'before' else 'after'} its submission "
                           "reached the adapter; its row 'Sending 0/1', the modem lock held; a settle run left it")
        if settler == "messages":
            conversation(phone, text, "Sending...", absent=("Not sent",), peer=number)
            if status_of(phone, identity) != "Sending 0/1":
                raise j.JourneyError(f"{label}: opening Messages settled the row while its sender held the lock")
            phone.steps.append(f"{label}: Messages (the interface's own run) shows 'Sending...' and leaves the row")
        relay.kill()
        state, said = relay.wait(("killed",), 30)
        if state != "killed" or said != "asked":
            raise j.JourneyError(f"{label}: the sender was not killed when asked ({said or 'no answer'})")
        state, adapter = relay.wait(("adapter",), 100)
        notes.append(f"{label}: the adapter's answer to the submission: {adapter or 'not known'}")
    if (status_of(phone, identity) or "") != "Sending 0/1":
        raise j.JourneyError(f"{label}: the row changed before the run that is to settle it (another run settled it; "
                             "the phase does not show which)")
    if settler == "event":
        before, code, after = observed(phone, identity, ["flip-sms-event"])
        what = "flip-sms-event"
    elif settler == "send":
        second = spc.fresh_text(phone, "ns")
        before, code, after = observed(phone, identity, ["flip-sms", "send", number, second])
        own[own_row(spc.rows(phone, "SELECT id, status FROM messages WHERE body=? AND direction='outgoing'", second),
                    earlier, second)] = second
        notes.append(f"{label}: the next text's own send exited {code}")
        what = "the next flip-sms send"
    else:
        before = [status_of(phone, identity)]
        conversation(phone, text, absent=("Sending...", "Not sent"), peer=number)
        after, code = [status_of(phone, identity)], 0
        what = "Messages (flip-message, as the interface's user)"
    if (before or [None])[0] != "Sending 0/1" or (after or [None])[0] != "Unconfirmed":
        raise j.JourneyError(f"{label}: {what} did not turn the dead sender's row into Unconfirmed "
                             f"(it is {(after or ['gone'])[0]!r})")
    phone.steps.append(f"{label}: the sender gone, {what} settled its row: Unconfirmed")
    if settler == "messages":
        phone.steps.append(f"{label}: the settled bubble shows neither 'Sending...' nor 'Not sent'")
    for argv in (["flip-message", "resend", identity], ["flip-sms", "resend", identity]):
        held = spc.rows(phone, "SELECT status, created FROM messages WHERE id=?", identity)
        _, code, now = observed(phone, identity, argv)
        copies = int(spc.query(phone, "SELECT count(*) FROM messages WHERE body=?", text))
        if code == 0 or [now] != [list(r) for r in held] or copies != 1:
            raise j.JourneyError(f"{label}: {argv[0]} resend was not refused, or changed the row")
    phone.steps.append(f"{label}: Resend refused by flip-message and flip-sms; the row and its time unchanged, one copy")


def arrivals(texts):
    """How many times the far end's conversation with the phone shows each of TEXTS as received (never printed)."""
    shown = j.far_end("last-texts", "--count", "40").stdout
    rows = [line.split("\t", 1) for line in shown.splitlines() if "\t" in line]
    return {text: sum(1 for side, body in rows if side == "in" and body.strip() == text) for text in texts}


def far_end_check(phone, own, notes):
    """A text never submitted must not have arrived; none twice; the in-flight one recorded."""
    time.sleep(30)                                                  # Voice shows a text some seconds after it arrives
    seen = arrivals(own.values())
    for text, count in seen.items():
        kind = text.split()[1]
        if kind in NEVER_SUBMITTED and count:
            raise j.JourneyError(f"{kind}: the far end received a text that was never submitted: something sent it")
        if count > 1:
            raise j.JourneyError(f"{kind}: the far end received the text {count} times")
        notes.append(f"{kind}: the far end {'received' if count else 'did not show'} the text")


def run(phone):
    if not j.far_end_ready():
        raise j.JourneyError("not started: the far end is not running (tools/telephony/far-end/voice.py start)")
    number = far_number()
    reason = refusal(json.loads(phone.ssh("python3 - /", stdin=FACTS)))
    if reason:
        raise j.JourneyError(f"not started: {reason}")
    run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3)
    earlier = spc.fingerprints(phone)
    own, notes, stopped = {}, [], {"all": True}
    problem = None
    try:
        with phone.silent():
            for point, settler in PHASES:
                interrupt(phone, run_id, point, settler, number, set(earlier), own, stopped, notes)
            far_end_check(phone, own, notes)
    except BaseException as failed:
        problem = failed
    cleanup = None
    try:
        if own and stopped["all"]:
            spc.remove_own(phone, own)
            if spc.altered(earlier, spc.fingerprints(phone)):
                cleanup = "STOP: a message that is not the run's is gone or changed after the run"
        elif own:
            cleanup = "the run's rows are left in the store: a relay could not be confirmed stopped"
    except (j.JourneyError, subprocess.SubprocessError) as failed:
        cleanup = f"the run's rows could not be removed: {failed}"
    phone.steps.extend(notes)
    if problem is not None:
        if cleanup and isinstance(problem, (j.JourneyError, subprocess.SubprocessError)):
            raise j.JourneyError(f"{problem}; and {cleanup}") from problem
        if cleanup:
            print(f"  {cleanup}", file=sys.stderr)
        raise problem
    if cleanup:
        raise j.JourneyError(cleanup)
    phone.steps.append("every other message is as it was before the run")

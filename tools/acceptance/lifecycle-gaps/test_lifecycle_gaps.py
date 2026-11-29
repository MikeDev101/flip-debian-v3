#!/usr/bin/python3 -B
"""Host tests of the two lifecycle journeys (README.md here): interrupted_send (a real interrupted send, the
stale-"Sending" fix) and dst_change (a daylight-saving change). No phone: the journeys' phone-side scripts run here
as real processes against fixture folders, the relay runs the real flip-sms sender code (its send(), from
build/rootfs-overlay) against a fake radio adapter, and the journeys' run() is driven through a fake phone.

    python3 -B tools/acceptance/lifecycle-gaps/test_lifecycle_gaps.py
LIFECYCLE_JOURNEYS=DIR runs the same tests on other copies of the two journeys (run_mutants.py)."""
import base64
import contextlib
import fcntl
import importlib.util
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

REPO = Path(__file__).resolve().parents[3]
FRAMEWORK = REPO / "tools/acceptance/phone-journey"
JOURNEYS = Path(os.environ.get("LIFECYCLE_JOURNEYS") or FRAMEWORK / "journeys")
OVERLAY = REPO / "build/rootfs-overlay/usr/local"
LIB = OVERLAY / "lib/flip"
ALARM_RULES = REPO / "tools/ux/clock-alarm"
sys.path[:0] = [str(FRAMEWORK), str(LIB)]
import journey as j                                                    # noqa: E402
import message_store                                                   # noqa: E402

STORE = "/var/lib/flip/messages.sqlite"
NUMBER = "+15550100123"                                               # a fictional number (555-01xx)


def load(name):
    spec = importlib.util.spec_from_file_location(f"lifecycle_{name}", JOURNEYS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


isd = load("interrupted_send")
dst = load("dst_change")
spc = isd.spc


def script(source, *arguments, stdin="", timeout=60):
    """A phone-side script run here, as the journeys run it on the phone (python3 -, the script on stdin)."""
    done = subprocess.run([sys.executable, "-B", "-c", source, *map(str, arguments)], input=stdin,
                          capture_output=True, text=True, timeout=timeout)
    if done.returncode:
        raise AssertionError(f"script failed: {done.stderr[-2000:]}")
    return done.stdout


def make_store(path, rows=()):
    store = message_store.MessageStore(path)
    with store.db:
        for row in rows:
            store.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)", row)
    store.close()
    return Path(path) / "messages.sqlite"


class FakePhone:
    """The calls a journey makes on the phone, answered here: the message store's readers run against a local store,
    flip-sms delete is the real one on that store, ANSWERS maps a script (the stdin) or a command prefix to its
    output, anything else answers "". Every command is kept (never a real phone)."""
    MESSAGES_KEY = 30

    def __init__(self, store_root=None, answers=()):
        self.store_root, self.answers, self.commands, self.steps = store_root, list(answers), [], []

    def ssh(self, command, binary=False, timeout=60, stdin=None):
        self.commands.append((command, stdin))
        for key, answer in self.answers:
            if key == stdin or (isinstance(key, str) and key.startswith("$ ") and command.startswith(key[2:])):
                if isinstance(answer, BaseException):
                    raise answer
                return answer(command, stdin) if callable(answer) else answer
        if self.store_root and command.startswith("python3 - ") and STORE in command:
            arguments = [str(self.store_root / "messages.sqlite") if a == STORE else a for a in shlex.split(command[10:])]
            return script(stdin, *arguments)
        if self.store_root and command.startswith("flip-sms delete "):
            done = subprocess.run([sys.executable, "-B", str(OVERLAY / "sbin/flip-sms"), *command.split()[1:]],
                                  env=dict(os.environ, FLIP_SMS_STORE=str(self.store_root)), capture_output=True, text=True)
            if done.returncode:
                raise j.JourneyError("the phone refused: flip-sms")
            return done.stdout
        return ""

    def sent(self, fragment):
        return [command for command, _ in self.commands if fragment in command]

    def keys(self, spec):
        pass

    def home(self):
        pass

    def silent(self):
        return contextlib.nullcontext()


# ============================================================================================ interrupted_send
FACTS_OK = {"calls": None, "root": "main", "integrity": "ok", "sending": 0, "mms_sending": 0, "lock": "free",
            "fix": [True] * 5, "relays": 0}


class KillPoint(unittest.TestCase):
    def test_only_the_submission_is_held_and_only_inflight_passes_it_on_first(self):
        for mode in ("before", "inflight"):
            self.assertEqual(isd.kill_point(mode, b"AT+CMGF=0"), "forward")
            self.assertEqual(isd.kill_point(mode, b"AT+CPMS?"), "forward")
        self.assertEqual(isd.kill_point("before", b'AT+CMGS=23,"0001"'), "hold")
        self.assertEqual(isd.kill_point("inflight", b'AT+CMGS=23,"0001"'), "forward-hold")
        with self.assertRaises(ValueError):
            isd.kill_point("later", b"AT+CMGS=1")

    def test_the_relay_holds_the_journeys_own_kill_point_function(self):
        self.assertIn("def kill_point(mode, line):", isd.RELAY)
        self.assertEqual(isd.RELAY.count("def kill_point"), 1)


class Admission(unittest.TestCase):
    def test_every_unsafe_fact_refuses(self):
        self.assertIsNone(isd.refusal(FACTS_OK))
        bad = {"calls": ("a call is listed", "not idle"), "root": ("recovery", "main root"),
               "integrity": (None, "unknown"), "sending": (1, "Sending"), "mms_sending": (2, "Sending"),
               "lock": ("busy", "holds the modem lock"), "relays": (1, "relay folder")}
        for name, (value, words) in bad.items():
            with self.subTest(name=name):
                self.assertIn(words, isd.refusal(dict(FACTS_OK, **{name: value})))
        self.assertIn("does not exist", isd.refusal(dict(FACTS_OK, lock="absent")))
        self.assertIn("not a plain file", isd.refusal(dict(FACTS_OK, lock="unsafe")))
        self.assertIn("unknown", isd.refusal(dict(FACTS_OK, integrity="*** in database main ***")))
        for index in range(5):
            fix = [True] * 5
            fix[index] = False
            self.assertIn("not installed", isd.refusal(dict(FACTS_OK, fix=fix)))
        self.assertIn("not installed", isd.refusal(dict(FACTS_OK, fix=None)))

    def fixture(self, root, rows=()):
        (root / "run/lock").mkdir(parents=True)
        (root / "run/flip-root").write_text("main\n")
        (root / "run/lock/flip-modem.lock").write_text("")
        make_store(root / "var/lib/flip", rows)
        for name in ("lib/flip/message_store.py", "sbin/flip-sms", "sbin/flip-message", "sbin/flip-sms-event"):
            (root / "usr/local" / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(OVERLAY / name, root / "usr/local" / name)

    def test_the_facts_script_reads_the_store_the_lock_and_the_installed_fix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.fixture(root, [("a" * 32, "outgoing", NUMBER, 1.0, "hi", "Sent", "message")])
            facts = json.loads(script(isd.FACTS, root))
            self.assertEqual((facts["root"], facts["integrity"], facts["sending"], facts["lock"], facts["fix"],
                              facts["relays"]), ("main", "ok", 0, "free", [True] * 5, 0))
            # this host has no radio: its call snapshot cannot be read, which refuses like a call
            self.assertIn("not idle", isd.refusal(facts))
            facts["calls"] = None
            self.assertIsNone(isd.refusal(facts))
            with contextlib.closing(sqlite3.connect(root / "var/lib/flip/messages.sqlite")) as d, d:
                d.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)", ("b" * 32, "outgoing", NUMBER, 2.0, "x",
                                                                         "Sending 1/2", "message"))
            with open(root / "run/lock/flip-modem.lock") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                facts = json.loads(script(isd.FACTS, root))
            self.assertEqual((facts["sending"], facts["lock"]), (1, "busy"))
            store = root / "usr/local/lib/flip/message_store.py"
            store.write_text(store.read_text().replace("def settle_stale_sending", "def settle_later"))
            (root / "run/flip-interrupt-x").mkdir()
            facts = json.loads(script(isd.FACTS, root))
            self.assertFalse(facts["fix"][0])
            self.assertEqual(facts["relays"], 1)
            (root / "run/lock/flip-modem.lock").unlink()
            os.symlink(root / "run/flip-root", root / "run/lock/flip-modem.lock")
            self.assertEqual(json.loads(script(isd.FACTS, root))["lock"], "unsafe")

    def test_run_refuses_before_anything_is_started(self):
        for facts in (dict(FACTS_OK, calls="a call is listed"), dict(FACTS_OK, integrity=None),
                      dict(FACTS_OK, sending=1), dict(FACTS_OK, lock="busy")):
            phone = FakePhone(answers=[(isd.FACTS, json.dumps(facts))])
            with mock.patch.object(isd.j, "far_end_ready", return_value=True), \
                    mock.patch.object(isd, "far_number", return_value=NUMBER):
                with self.assertRaisesRegex(j.JourneyError, "not started"):
                    isd.run(phone)
            self.assertEqual([command for command, _ in phone.commands], ["python3 - /"])
        phone = FakePhone(answers=[(isd.FACTS, json.dumps(FACTS_OK))])
        with mock.patch.object(isd.j, "far_end_ready", return_value=False):
            with self.assertRaisesRegex(j.JourneyError, "far end"):
                isd.run(phone)
        self.assertEqual(phone.commands, [])

    def test_the_far_end_number_must_be_set_up(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(isd, "NUMBER", Path(tmp) / "voice-number"):
                with self.assertRaises(j.JourneyError):
                    isd.far_number()
                (Path(tmp) / "voice-number").write_text("not a number\n")
                with self.assertRaises(j.JourneyError):
                    isd.far_number()
                (Path(tmp) / "voice-number").write_text(NUMBER + "\n")
                self.assertEqual(isd.far_number(), NUMBER)


class OwnRows(unittest.TestCase):
    def test_only_a_single_new_row_is_the_runs(self):
        self.assertEqual(isd.own_row([("c" * 32, "Sending 0/1")], {"a" * 32}, "t"), "c" * 32)
        for found, earlier in (([], set()), ([("c" * 32, "x"), ("d" * 32, "x")], set()),
                               ([("a" * 32, "Sent")], {"a" * 32}), ([("not-hex", "x")], set())):
            with self.assertRaises(j.JourneyError):
                isd.own_row(found, earlier, "t")

    def rows(self):
        others = [(c * 32, "outgoing" if i % 2 else "incoming", NUMBER, float(i), f"other {i}", "Sent", "message")
                  for i, c in enumerate("abc")]
        own = {"d" * 32: "cut before-event amber birch cedar", "e" * 32: "cut next-send delta ember fable"}
        mine = [(identity, "outgoing", NUMBER, 9.0, text, "Unconfirmed", "message") for identity, text in own.items()]
        return others, own, mine

    def test_cleanup_removes_the_runs_rows_and_nothing_else(self):
        others, own, mine = self.rows()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_store(root, others + mine)
            phone = FakePhone(root)
            before = spc.fingerprints(phone)
            spc.remove_own(phone, own)
            after = spc.fingerprints(phone)
            self.assertEqual(set(after), {row[0] for row in others})
            self.assertEqual({k: v for k, v in before.items() if k not in own}, after)

    def test_cleanup_removes_nothing_when_a_text_has_another_copy(self):
        others, own, mine = self.rows()
        twin = ("f" * 32, "outgoing", NUMBER, 3.0, own["d" * 32], "Sent", "message")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_store(root, others + mine + [twin])
            phone = FakePhone(root)
            before = spc.fingerprints(phone)
            with self.assertRaises(j.JourneyError):
                spc.remove_own(phone, own)
            self.assertEqual(spc.fingerprints(phone), before)
            self.assertEqual(phone.sent("flip-sms delete"), [])

    def test_run_removes_nothing_while_a_relay_is_not_confirmed_stopped(self):
        others, own, mine = self.rows()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_store(root, others + mine)
            phone = FakePhone(root, answers=[(isd.FACTS, json.dumps(FACTS_OK))])
            def failing(phone, run, point, settler, number, earlier, own_rows, stopped, notes):
                own_rows.update(own)
                stopped["all"] = False
                raise j.JourneyError("relay trouble")
            with mock.patch.object(isd.j, "far_end_ready", return_value=True), \
                    mock.patch.object(isd, "far_number", return_value=NUMBER), \
                    mock.patch.object(isd, "interrupt", failing):
                with self.assertRaisesRegex(j.JourneyError, "relay trouble.*left in the store"):
                    isd.run(phone)
            self.assertEqual(phone.sent("flip-sms delete"), [])

    def test_run_removes_its_rows_after_a_failure_once_the_relays_are_stopped(self):
        others, own, mine = self.rows()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_store(root, others)
            phone = FakePhone(root, answers=[(isd.FACTS, json.dumps(FACTS_OK))])
            def failing(phone, run, point, settler, number, earlier, own_rows, stopped, notes):
                with contextlib.closing(sqlite3.connect(root / "messages.sqlite")) as d, d:
                    d.executemany("INSERT INTO messages VALUES(?,?,?,?,?,?,?)", mine)
                own_rows.update(own)
                raise KeyboardInterrupt
            with mock.patch.object(isd.j, "far_end_ready", return_value=True), \
                    mock.patch.object(isd, "far_number", return_value=NUMBER), \
                    mock.patch.object(isd, "interrupt", failing):
                with self.assertRaises(KeyboardInterrupt):
                    isd.run(phone)
            self.assertEqual(len(phone.sent("flip-sms delete")), 2)
            self.assertEqual(set(spc.fingerprints(phone)), {row[0] for row in others})


class FarEnd(unittest.TestCase):
    def check(self, seen):
        notes = []
        with mock.patch.object(isd, "arrivals", return_value=seen), mock.patch.object(isd.time, "sleep"):
            isd.far_end_check(FakePhone(), {str(i): text for i, text in enumerate(seen)}, notes)
        return notes

    def test_a_text_never_submitted_must_not_arrive_and_none_twice(self):
        for tag in isd.NEVER_SUBMITTED:
            with self.assertRaisesRegex(j.JourneyError, "never submitted"):
                self.check({f"cut {tag} amber birch cedar": 1})
        with self.assertRaisesRegex(j.JourneyError, "2 times"):
            self.check({"cut im amber birch cedar": 2})
        notes = self.check({"cut im amber birch cedar": 1, "cut ns delta ember fable": 0, "cut be kite lemon maple": 0})
        self.assertEqual(len(notes), 3)

    def test_every_phase_has_its_own_short_tag(self):
        self.assertEqual(set(isd.TAGS), set(isd.PHASES))
        self.assertEqual(len(set(isd.TAGS.values())), len(isd.TAGS))
        self.assertEqual({isd.TAGS[phase] for phase in isd.PHASES if phase[0] == "before"}, set(isd.NEVER_SUBMITTED))


class FakeAdapter:
    """The radio adapter's socket: one command per connection, read whole; "OK" to anything, "+CMGS: 7 OK" to a
    submission after DELAY s. Keeps (time, command name) of what it read."""
    def __init__(self, path, delay=0.3):
        self.path, self.delay, self.seen = path, delay, []
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(path))
        self.server.listen(8)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return
            threading.Thread(target=self.answer, args=(connection,), daemon=True).start()

    def answer(self, connection):
        data = b""
        while not data.endswith(b"\n"):
            chunk = connection.recv(4096)
            if not chunk:
                break
            data += chunk
        line = data.strip()
        self.seen.append((time.monotonic(), line.split(b"=")[0].decode()))
        if line.startswith(b"AT+CMGS="):
            time.sleep(self.delay)
            reply = b"+CMGS: 7\nOK\n"
        else:
            reply = b"OK\n"
        try:
            connection.sendall(reply)
        except OSError:
            pass
        connection.close()

    def close(self):
        self.server.close()


SENDER = r'''import fcntl, runpy, sys
sys.path.insert(0, sys.argv[1])
import message_store
message_store.MessageStore.MODEM_LOCK = sys.argv[3]
flip_sms = runpy.run_path(sys.argv[2], run_name="flip_sms_under_test")
with open(sys.argv[3], "a") as lock:                  # as flip-sms main(): the modem lock, without waiting
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    sys.stdout.write(flip_sms["send"](sys.argv[4], sys.argv[5]))
'''


class Relay(unittest.TestCase):
    """The relay as it runs on the phone, starting the real flip-sms send() (build/rootfs-overlay) through its
    FLIP_MODEM_SOCK, against a fake adapter; only the lock path differs (a test file, as test_stale_sending.py)."""
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="flip-relay-")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.place = self.root / "place"
        self.place.mkdir(mode=0o700)
        self.lock = self.root / "flip-modem.lock"
        self.lock.write_text("")
        self.store = self.root / "store"
        make_store(self.store)
        self.adapter = FakeAdapter(self.root / "adapter.sock")
        self.addCleanup(self.adapter.close)
        (self.root / "sender.py").write_text(SENDER)
        self.patch = mock.patch.object(message_store.MessageStore, "MODEM_LOCK", str(self.lock))
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def start(self, mode, hold=20, life=40):
        (self.place / "watch.py").write_text(isd.RELAY)
        (self.place / "spec.json").write_text(json.dumps({
            "argv": [sys.executable, "-B", str(self.root / "sender.py"), str(LIB), str(OVERLAY / "sbin/flip-sms"),
                     str(self.lock), NUMBER, f"cut {mode} amber birch cedar"],
            "env": {"FLIP_SMS_STORE": str(self.store)}}))
        self.relay = subprocess.Popen([sys.executable, "-B", str(self.place / "watch.py"), str(self.place), mode,
                                       str(self.adapter.path), str(hold), str(life)])
        self.addCleanup(self.stop_relay)

    def stop_relay(self):
        if self.relay.poll() is None:
            self.relay.kill()
        self.relay.wait()

    def wait(self, name, seconds=20):
        deadline = time.monotonic() + seconds
        while not (self.place / name).exists():
            if time.monotonic() > deadline:
                self.fail(f"the relay left no {name!r} (it left {sorted(p.name for p in self.place.iterdir())})")
            time.sleep(0.02)
        return (self.place / name).read_text()

    def status(self):
        store = message_store.MessageStore(self.store)
        try:
            return [tuple(row) for row in store.db.execute("SELECT id, status FROM messages")]
        finally:
            store.close()

    def settle(self):
        store = message_store.MessageStore(self.store)
        try:
            return store.settle_stale_sending()
        finally:
            store.close()

    def state(self, pid):
        try:
            return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:
            return None

    def test_inflight_the_submission_reaches_the_adapter_before_the_sender_is_stopped(self):
        self.start("inflight")
        pid = int(self.wait("ready"))
        self.assertEqual(self.wait("held"), "forward-hold")
        deadline = time.monotonic() + 3
        while "AT+CMGS" not in [name for _, name in self.adapter.seen] and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual([name for _, name in self.adapter.seen], ["AT+CMGF", "AT+CMGS"])
        self.assertEqual(self.wait("commands"), "AT+CMGF,AT+CMGS")
        self.assertIn(self.state(pid), ("T", "t"))
        [(identity, status)] = self.status()
        self.assertEqual(status, "Sending 0/1")
        self.assertEqual(script(isd.LOCK_STATE + "import sys\nprint(lock_state(sys.argv[1]))\n", self.lock).strip(), "busy")
        self.assertEqual(self.settle(), 0)                                 # a live (stopped) sender's row stays
        self.assertEqual(self.status(), [(identity, "Sending 0/1")])
        (self.place / "kill").touch()
        self.assertEqual(self.wait("killed"), "asked")
        self.assertEqual(self.wait("adapter"), "accepted")
        self.assertEqual(self.wait("done"), "killed")
        self.assertIn(self.state(pid), (None, "Z"))
        self.assertEqual(self.settle(), 1)
        self.assertEqual(self.status(), [(identity, "Unconfirmed")])
        store = message_store.MessageStore(self.store)
        try:
            with self.assertRaises(ValueError):
                store.retry(identity, 1)                                   # Resend refused
        finally:
            store.close()
        self.assertEqual(self.status(), [(identity, "Unconfirmed")])

    def test_before_the_submission_never_reaches_the_adapter(self):
        self.start("before")
        self.assertEqual(self.wait("held"), "hold")
        [(identity, status)] = self.status()
        self.assertEqual(status, "Sending 0/1")
        (self.place / "kill").touch()
        self.assertEqual(self.wait("adapter"), "never sent")
        self.wait("done")
        time.sleep(0.5)
        self.assertEqual([name for _, name in self.adapter.seen], ["AT+CMGF"])
        self.assertEqual(self.settle(), 1)
        self.assertEqual(self.status(), [(identity, "Unconfirmed")])

    def test_a_sender_held_too_long_is_killed_by_the_relay_itself(self):
        self.start("before", hold=1)
        self.wait("held")
        self.assertEqual(self.wait("killed", 10), "held too long")
        self.assertEqual(self.settle(), 1)

    def test_the_sender_dies_with_its_relay_and_frees_the_lock(self):
        self.start("inflight")
        pid = int(self.wait("ready"))
        self.wait("held")
        self.relay.kill()                                                  # as timeout(1), or the host's DISARM
        self.relay.wait()
        deadline = time.monotonic() + 10
        while self.state(pid) not in (None, "Z") and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertIn(self.state(pid), (None, "Z"))
        lock_state = isd.LOCK_STATE + "import sys\nprint(lock_state(sys.argv[1]))\n"
        deadline = time.monotonic() + 5
        while script(lock_state, self.lock).strip() != "free" and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertEqual(script(lock_state, self.lock).strip(), "free")

    def test_a_sender_that_ends_before_its_submission_is_reported(self):
        with open(self.lock) as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)                               # "Radio is busy": it never submits
            self.start("inflight")
            self.assertEqual(self.wait("done"), "exited")
        self.assertEqual(self.wait("exited"), "1")
        self.assertFalse((self.place / "held").exists())
        self.assertEqual(self.status(), [])


# ============================================================================================ dst_change
def utc(*fields):
    return int(datetime(*fields, tzinfo=timezone.utc).timestamp())


NOW = utc(2026, 11, 23, 12)
DST_FACTS = {"calls": None, "root": "main", "record": False, "alarms": 0, "timer": "0", "stopwatch": "0",
             "switches": {"auto_time": None, "auto_time_zone": None},
             "stores": {"alarms": None, "timer": None, "stopwatch": None}, "timezone": None,
             "sounds": {name: None for name in dst.SOUNDS}, "link_times": [1_700_000_000_000_000_000] * 2,
             "nitz": True, "link": "/usr/share/zoneinfo/America/New_York", "integrity": "ok", "offset": 1.7e9,
             "boot": "b1", "time_format": "12", "rtc": None, "realtime": 1.8e9}
HOST = {"ntp": "yes", "offset": 0.3, "uncertainty": 0.2}


class Changes(unittest.TestCase):
    def test_the_next_spring_forward_and_fall_back_of_the_zone(self):
        plan = dst.choose("America/New_York", NOW)
        self.assertEqual((plan["zone"], plan["change_zone"]), ("America/New_York", False))
        self.assertEqual(plan["spring"], (utc(2027, 3, 14, 7), -18000, -14400))
        self.assertEqual(plan["fall"], (utc(2027, 11, 7, 6), -14400, -18000))

    def test_the_southern_hemisphere_has_its_own_changes(self):
        plan = dst.choose("Australia/Sydney", NOW)
        self.assertEqual(plan["zone"], "Australia/Sydney")
        self.assertEqual(plan["fall"], (utc(2027, 4, 3, 16), 39600, 36000))
        self.assertEqual(plan["spring"], (utc(2027, 10, 2, 16), 36000, 39600))

    def test_a_zone_without_daylight_saving_uses_one_with_it_for_the_run(self):
        for zone in ("America/Phoenix", "Asia/Tokyo", None, "No/Such_Zone"):
            plan = dst.choose(zone, NOW)
            self.assertEqual((plan["zone"], plan["change_zone"]), ("America/New_York", True))

    def test_the_zone_name_comes_only_from_a_tz_database_link(self):
        self.assertEqual(dst.zone_of("/usr/share/zoneinfo/America/New_York"), "America/New_York")
        self.assertEqual(dst.zone_of("../usr/share/zoneinfo/Europe/London"), "Europe/London")
        for link in (None, "/etc/fake", "/usr/share/zoneinfo/a;reboot", "/usr/share/zoneinfo/"):
            self.assertIsNone(dst.zone_of(link))

    def test_the_status_bar_and_message_times(self):
        spring, before, after = dst.choose("America/New_York", NOW)["spring"]
        self.assertEqual(dst.clock_text(spring + 3, after, False), "3:00")
        self.assertEqual(dst.clock_text(spring + 3, before, False), "2:00")
        self.assertEqual(dst.clock_text(spring - 150, before, True), "01:57")
        self.assertEqual(dst.clock_text(utc(2027, 1, 1, 17), 0, False), "5:00")
        self.assertEqual(dst.clock_text(utc(2027, 1, 1, 12), 0, False), "12:00")
        self.assertEqual(dst.list_time(spring - 100, before, False), "1:58 AM")
        self.assertEqual(dst.list_time(spring + 30, after, False), "3:00 AM")
        self.assertEqual(dst.list_time(spring + 30, after, True), "03:00")


class Alarms(unittest.TestCase):
    ZONE = "America/New_York"

    def test_a_day_across_spring_forward_is_23_hours(self):
        made = utc(2027, 3, 14, 6, 57, 30)                                   # 01:57:30 EST
        self.assertEqual(dst.expected_alarm(made, 1, 57, self.ZONE), utc(2027, 3, 15, 5, 57))
        self.assertEqual(dst.expected_alarm(made, 1, 57, self.ZONE) - made, 23 * 3600 - 30)

    def test_a_skipped_time_moves_on_by_the_gap(self):
        self.assertEqual(dst.expected_alarm(utc(2027, 3, 14, 6, 57, 30), 2, 30, self.ZONE), utc(2027, 3, 14, 7, 30))

    def test_a_time_that_occurs_twice_is_the_later_one(self):
        made = utc(2027, 11, 7, 5, 57, 30)                                   # 01:57:30 EDT, the first 1:57
        self.assertEqual(dst.expected_alarm(made, 1, 57, self.ZONE), utc(2027, 11, 7, 6, 57))
        self.assertEqual(dst.expected_alarm(utc(2027, 11, 7, 6, 58), 1, 57, self.ZONE), utc(2027, 11, 8, 6, 57))

    @unittest.skipUnless(shutil.which("cc"), "needs a C compiler")
    def test_the_journeys_rule_is_the_interfaces_rule(self):
        """alarm_rules.c (the interface's own, host-built) and expected_alarm agree on every minute around both
        changes of three zones."""
        harness = r'''#include "alarm_rules.h"
#include <stdio.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    struct alarm a = {.id = 1, .hour = atoi(argv[2]), .minute = atoi(argv[3]), .enabled = 1};
    struct alarm_when w = alarm_next(&a, (time_t)atoll(argv[1]));
    printf("%lld\n", (long long)alarm_resolve(&w));
    return 0;
}'''
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "h.c").write_text(harness)
            binary = Path(tmp) / "h"
            subprocess.run(["cc", "-O1", "-I", str(ALARM_RULES), str(Path(tmp) / "h.c"), str(ALARM_RULES / "alarm_rules.c"),
                            "-o", str(binary)], check=True, capture_output=True)
            for zone in ("America/New_York", "Europe/Berlin", "Australia/Lord_Howe"):
                plan = dst.choose(zone, NOW)
                for kind in ("spring", "fall"):
                    instant = plan[kind][0]
                    for made in range(instant - 7200, instant + 7200, 1500):
                        for hour, minute in ((0, 30), (1, 57), (2, 0), (2, 30), (3, 15)):
                            with self.subTest(zone=zone, made=made, hour=hour, minute=minute):
                                c = subprocess.run([str(binary), str(made), str(hour), str(minute)], capture_output=True,
                                                   text=True, env=dict(os.environ, TZ=":" + zone), check=True).stdout
                                self.assertEqual(int(c), dst.expected_alarm(made, hour, minute, zone))


def timerfd(fd, clock, flags, left, interval=0.0, ticks=0):
    return {"fd": fd, "clock": clock, "flags": flags, "left": left, "interval": interval, "ticks": ticks}


# what the interface holds on the phone with an alarm and the timer set (build/gui): the alarm (clock.c timer_init,
# arm), the timer (countdown_start, countdown_arm), the clock-change watch a year ahead (platform.c clock_init,
# clock_arm), a monotonic timer of another library, and the power-on alarm in the instant it is open (power_on_alarm)
ALARM = timerfd(5, 8, 3, 3600.5)
COUNTDOWN = timerfd(6, 9, 0, 1700.0)
CLOCK_WATCH = timerfd(9, 0, 3, 366 * 86400 - 40.0)
OTHERS = [timerfd(11, 1, 0, 0.016, interval=0.016, ticks=4), timerfd(12, 12, 0, 0.0)]


def reading(*timers):
    return {"realtime": 1000.0, "timers": list(timers)}


class Timers(unittest.TestCase):
    def test_the_alarm_is_the_one_realtime_alarm_timer_among_all(self):
        """The first phone run (2026-11-24) failed on the clock-change watch: CLOCK_REALTIME with the alarm's flags."""
        full = reading(ALARM, COUNTDOWN, CLOCK_WATCH, *OTHERS)
        self.assertEqual(dst.alarm_deadline(full), 4600.5)
        self.assertEqual(dst.countdown_left(full), 1700.0)
        self.assertEqual(dst.alarm_deadline(reading(CLOCK_WATCH, ALARM)), 4600.5)

    def test_unarmed_timers_are_none(self):
        unarmed = reading(dict(ALARM, left=0.0), dict(COUNTDOWN, left=0.0), CLOCK_WATCH, *OTHERS)
        self.assertIsNone(dst.alarm_deadline(unarmed))
        self.assertIsNone(dst.countdown_left(unarmed))

    def test_indistinguishable_alarm_candidates_fail_and_none_is_picked(self):
        two = reading(ALARM, dict(ALARM, fd=7, left=50.0), COUNTDOWN, CLOCK_WATCH)
        with self.assertRaisesRegex(j.JourneyError, r"alarm timer .*cannot be singled out \(2 candidates\).*fd 7"):
            dst.alarm_deadline(two)
        one_unarmed = reading(ALARM, dict(ALARM, fd=7, left=0.0), CLOCK_WATCH)
        with self.assertRaisesRegex(j.JourneyError, "cannot be singled out"):
            dst.alarm_deadline(one_unarmed)

    def test_the_plain_clock_fallback_cannot_be_told_from_the_clock_watch(self):
        fallback = dict(ALARM, clock=0)
        for timers in ((fallback, CLOCK_WATCH), (CLOCK_WATCH,), (fallback,), ()):
            with self.subTest(timers=timers), self.assertRaisesRegex(j.JourneyError, "no CLOCK_REALTIME_ALARM timer"):
                dst.alarm_deadline(reading(*timers, COUNTDOWN))

    def test_an_alarm_timer_armed_otherwise_than_the_interface_does_fails(self):
        with self.assertRaisesRegex(j.JourneyError, "settime flags 01, not 03"):
            dst.alarm_deadline(reading(dict(ALARM, flags=1), CLOCK_WATCH))
        with self.assertRaisesRegex(j.JourneyError, "settime flags 01, not 00"):
            dst.countdown_left(reading(dict(COUNTDOWN, flags=1)))

    def test_the_countdown_is_the_one_boot_clock_timer(self):
        self.assertEqual(dst.countdown_left(reading(dict(COUNTDOWN, clock=7), ALARM, *OTHERS)), 1700.0)
        for timers in ((COUNTDOWN, dict(COUNTDOWN, fd=8, clock=7)), (COUNTDOWN, dict(COUNTDOWN, fd=8)), (ALARM, *OTHERS)):
            with self.subTest(timers=timers), self.assertRaisesRegex(j.JourneyError, "timer .*cannot be singled out"):
                dst.countdown_left(reading(*timers))

    def test_every_timer_is_in_the_evidence(self):
        text = dst.timer_text([*OTHERS, CLOCK_WATCH, COUNTDOWN, ALARM])
        self.assertEqual(text, "fd 5 REALTIME_ALARM flags 03 3600.5 s left ticks 0; fd 6 BOOTTIME_ALARM flags 00 "
                               "1700.0 s left ticks 0; fd 9 REALTIME flags 03 31622360.0 s left ticks 0; "
                               "fd 11 MONOTONIC flags 00 0.0 s left every 0.016 s ticks 4; "
                               "fd 12 POWER_OFF_ALARM flags 00 unarmed ticks 0")
        phone = FakePhone(answers=[(dst.TIMERS, json.dumps(reading(ALARM, CLOCK_WATCH)))])
        dst.timers(phone)
        self.assertEqual(phone.steps, ["the interface's timerfds: fd 5 REALTIME_ALARM flags 03 3600.5 s left ticks 0; "
                                       "fd 9 REALTIME flags 03 31622360.0 s left ticks 0"])

    def test_the_timers_script_reads_fdinfo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            process = root / "proc/321"
            (process / "fd").mkdir(parents=True)
            (process / "fdinfo").mkdir()
            (process / "comm").write_text("flip-ui\n")
            (root / "proc/400").mkdir()
            (root / "proc/400/comm").write_text("flip-rild\n")
            (root / "proc/self").mkdir()
            info = "pos:\t0\nflags:\t02004002\nmnt_id:\t15\nclockid: %d\nticks: %d\nsettime flags: 0%o\n" \
                   "it_value: (%d, %d)\nit_interval: (%d, %d)\n"
            infos = {"5": info % (8, 0, 3, 82799, 500000000, 0, 0), "6": info % (9, 0, 0, 1700, 0, 0, 0),
                     "9": info % (0, 0, 3, 31622360, 0, 0, 0), "11": info % (1, 4, 0, 0, 16000000, 0, 16000000)}
            for fd, text in infos.items():
                os.symlink("anon_inode:[timerfd]", process / "fd" / fd)
                (process / "fdinfo" / fd).write_text(text)
            os.symlink("socket:[77]", process / "fd/7")
            (process / "fdinfo/7").write_text("clockid: 8\nsettime flags: 03\nit_value: (5, 0)\n")
            found = json.loads(script(dst.TIMERS, root))
            self.assertEqual(sorted(found["timers"], key=lambda t: t["fd"]),
                             [timerfd(5, 8, 3, 82799.5), timerfd(6, 9, 0, 1700.0), timerfd(9, 0, 3, 31622360.0),
                              timerfd(11, 1, 0, 0.016, interval=0.016, ticks=4)])
            self.assertEqual(dst.alarm_deadline(found), found["realtime"] + 82799.5)
            (process / "fdinfo/9").write_text("clockid: 0\n")
            self.assertIn("not as fs/timerfd.c", json.loads(script(dst.TIMERS, root))["error"])
            (process / "fdinfo/9").write_text(infos["9"])
            (root / "proc/400/comm").write_text("flip-ui\n")
            self.assertIn("error", json.loads(script(dst.TIMERS, root)))


class DstAdmission(unittest.TestCase):
    def test_every_unsafe_fact_refuses(self):
        self.assertIsNone(dst.refusal(DST_FACTS, HOST))
        cases = [({"calls": "a call is listed"}, {}, "not idle"), ({"root": "spare"}, {}, "main root"),
                 ({"record": True}, {}, "FLIP_DST_RESTORE"), ({}, {"ntp": "no"}, "NTP"),
                 ({}, {"offset": 4.0}, "differs"), ({}, {"offset": None}, "differs"),
                 ({"alarms": 1}, {}, "alarms"), ({"alarms": None}, {}, "unreadable"),
                 ({"timer": "1"}, {}, "timer"), ({"stopwatch": "2"}, {}, "stopwatch"), ({"timer": None}, {}, "timer"),
                 ({"nitz": False}, {}, "flip-nitz"), ({"link": "/etc/zone"}, {}, "zone"),
                 ({"integrity": None}, {}, "message store"), ({"boot": ""}, {}, "boot clock"),
                 ({"switches": {"auto_time": ["unsafe"], "auto_time_zone": None}}, {}, "plain file"),
                 ({"sounds": dict(DST_FACTS["sounds"], timer_sound=["unsafe"])}, {}, "plain file"),
                 ({"sounds": {}}, {}, "plain file"),
                 ({"timezone": ["unsafe"]}, {}, "plain file")]
        for facts, host, words in cases:
            with self.subTest(facts=facts, host=host):
                self.assertIn(words, dst.refusal(dict(DST_FACTS, **facts), dict(HOST, **host)) or "")

    def test_the_facts_script_reads_what_is_to_be_put_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "etc/flip").mkdir(parents=True)
            (root / "run").mkdir()
            (root / "run/flip-root").write_text("main\n")
            (root / "etc/flip/auto_time").write_text("1\n")
            (root / "etc/flip/alarms").write_text("flip-alarms 1\n")
            (root / "etc/flip/timer").write_text("timer 1 0 300000 300000 0 0 -\n")
            os.symlink("/usr/share/zoneinfo/America/New_York", root / "etc/localtime")
            (root / "etc/flip/time_format").write_text("24\n")
            facts = json.loads(script(dst.FACTS, root))
            self.assertEqual((facts["alarms"], facts["timer"], facts["stopwatch"], facts["record"], facts["time_format"]),
                             (0, "0", "0", False, "24"))
            self.assertEqual(base64.b64decode(facts["switches"]["auto_time"][1]), b"1\n")
            self.assertIsNone(facts["switches"]["auto_time_zone"])
            self.assertEqual(facts["link"], "/usr/share/zoneinfo/America/New_York")
            (root / "etc/flip/alarms").write_text("flip-alarms 1\n1\t7\t0\t0\t1\t0\t1\t2026-11-24 07:00\t0\t-\t\t\n")
            (root / "etc/flip/stopwatch").write_text("stopwatch 1 1 0 5 5 b 0 -\n")
            os.symlink("/etc/shadow", root / "etc/flip/auto_time_zone")
            (root / "var/lib/flip").mkdir(parents=True)
            (root / "var/lib/flip/.dst-journey.json").write_text("{}")
            facts = json.loads(script(dst.FACTS, root))
            self.assertEqual((facts["alarms"], facts["stopwatch"], facts["record"]), (1, "1", True))
            self.assertEqual(facts["switches"]["auto_time_zone"], ["unsafe"])
            (root / "etc/flip/alarms").write_text("garbage\n")
            self.assertIsNone(json.loads(script(dst.FACTS, root))["alarms"])

    def test_the_record_is_made_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / ".dst-journey.json"
            self.assertEqual(script(dst.MAKE_RECORD, path, stdin='{"run": "1"}').strip(), "MADE")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(script(dst.MAKE_RECORD, path, stdin='{"run": "2"}').strip(), "UNRESOLVED")
            self.assertEqual(json.loads(path.read_text()), {"run": "1"})


class Restore(unittest.TestCase):
    """RESTORE (the host's and the watchdog's one way to put everything back) on a fixture root."""
    ORIGINAL = {"etc/flip/auto_time": b"1\n", "etc/flip/alarms": b"flip-alarms 1\n",
                "etc/flip/timer": b"timer 1 0 300000 300000 0 0 -\n", "etc/flip/stopwatch": b"stopwatch 1 0 0 0 0 - 0 -\n",
                "etc/timezone": b"America/Chicago\n", "etc/flip/timer_sound": b"1\n", "etc/flip/timer_vibrate": b"1\n"}
    LINK = "/usr/share/zoneinfo/America/Chicago"
    WAS = 1_763_000_000_123_456_789               # each file's times before the run (ns): November 2025
    MOVED = 1_804_900_000_000_000_000              # a time under the run's clock: March 2027

    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="flip-dst-")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        for number, (name, data) in enumerate(self.ORIGINAL.items()):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(data)
            os.utime(self.root / name, ns=(self.WAS - 7, self.WAS + number))
        os.chmod(self.root / "etc/flip/alarms", 0o640)
        os.symlink(self.LINK, self.root / "etc/localtime")
        os.utime(self.root / "etc/localtime", ns=(self.WAS - 7, self.WAS - 1), follow_symlinks=False)
        (self.root / "fixture").mkdir()
        (self.root / "usr/local/sbin").mkdir(parents=True)
        nitz = self.root / "usr/local/sbin/flip-nitz"
        nitz.write_text(f"#!/bin/sh\necho \"$@\" >> {self.root}/fixture/nitz-args\necho 'time=- zone=- clock=kept tz=kept rtc=-'\n")
        nitz.chmod(0o755)
        (self.root / "run").mkdir()
        (self.root / "run/flip-root").write_text("main\n")
        facts = json.loads(script(dst.FACTS, self.root))
        self.record = self.root / "record.json"
        self.record.write_text(json.dumps({"run": "1", "boot": "b1", "offset": 1_000_000.0, "switches": facts["switches"],
                                           "stores": facts["stores"], "sounds": facts["sounds"], "link": facts["link"],
                                           "link_times": facts["link_times"], "timezone": facts["timezone"]}))
        self.clocks(boot="b1", boottime=500.0, realtime=99.0)

    def clocks(self, **kept):
        (self.root / "fixture/clocks.json").write_text(json.dumps(kept))

    def write_moved(self, name, data):
        """NAME written under the run's clock (a time in March 2027)."""
        (self.root / name).write_bytes(data)
        os.utime(self.root / name, ns=(self.MOVED, self.MOVED), follow_symlinks=False)

    def disturb(self):
        """What a run leaves, written under its clock: both switches off, the run's alarm, a used timer, another zone,
        a sound setting written back with its own bytes (Phone.silent), one removed, one made that was not there."""
        self.write_moved("etc/flip/auto_time", b"0\n")
        self.write_moved("etc/flip/auto_time_zone", b"0\n")
        self.write_moved("etc/flip/alarms", b"flip-alarms 1\n1\t1\t57\t0\t1\t0\t1\t2027-03-15 01:57\t0\t-\t\t\n")
        self.write_moved("etc/flip/timer", b"timer 1 1 1800000 1800000 9 9 b1\n")
        self.write_moved("etc/timezone", b"America/New_York\n")
        self.write_moved("etc/flip/timer_sound", self.ORIGINAL["etc/flip/timer_sound"])
        os.unlink(self.root / "etc/flip/timer_vibrate")
        self.write_moved("etc/flip/call_sound", b"0\n")
        os.unlink(self.root / "etc/localtime")
        os.symlink("/usr/share/zoneinfo/America/New_York", self.root / "etc/localtime")
        os.utime(self.root / "etc/localtime", ns=(self.MOVED, self.MOVED), follow_symlinks=False)

    def restore(self):
        return json.loads(script(dst.RESTORE, "restore", self.record, self.root))

    def assert_as_before(self):
        for number, (name, data) in enumerate(self.ORIGINAL.items()):
            self.assertEqual((self.root / name).read_bytes(), data, name)
            self.assertEqual(os.stat(self.root / name).st_mtime_ns, self.WAS + number, name)
        self.assertEqual(os.stat(self.root / "etc/flip/alarms").st_mode & 0o777, 0o640)
        self.assertFalse((self.root / "etc/flip/auto_time_zone").exists())
        self.assertFalse((self.root / "etc/flip/call_sound").exists())
        self.assertEqual(os.readlink(self.root / "etc/localtime"), self.LINK)
        self.assertEqual(os.lstat(self.root / "etc/localtime").st_mtime_ns, self.WAS - 1)

    def test_everything_is_put_back_and_the_clock_from_the_boot_clock(self):
        self.disturb()
        report = self.restore()
        self.assert_as_before()
        self.assertEqual(report["left"], [])
        self.assertEqual(sorted(report["stores"]), ["alarms", "timer"])
        self.assertEqual(sorted(report["times"]), ["/etc/flip/alarms", "/etc/flip/auto_time", "/etc/flip/timer",
                                                   "/etc/flip/timer_sound", "/etc/flip/timer_vibrate", "/etc/localtime",
                                                   "/etc/timezone"])
        self.assertEqual(report["clock"], "set")
        self.assertEqual(float((self.root / "fixture/clock-set").read_text()), 1_000_500.0)
        self.assertEqual(report["zone"], "put back")
        self.assertTrue((self.root / "fixture/interface-restarted").exists())
        self.assertEqual((self.root / "fixture/nitz-args").read_text().split(), ["--apply", "--replay"])
        self.assertIn("clock=kept", report["replay"])

    def test_a_second_restore_changes_nothing_more(self):
        self.disturb()
        self.restore()
        (self.root / "fixture/interface-restarted").unlink()
        report = self.restore()
        self.assertEqual((report["stores"], report["left"]), ([], []))
        self.assertNotIn("zone", report)
        self.assertFalse((self.root / "fixture/interface-restarted").exists())
        self.assert_as_before()

    def test_a_file_written_back_with_its_own_bytes_gets_only_its_time_back(self):
        """The first phone run left /etc/flip/timer, timer_sound and timer_vibrate with their bytes but a March 2027
        time: compared by content only, they were not touched. Now the time is put back, in place, with no restart."""
        for name in ("etc/flip/timer", "etc/flip/timer_sound"):
            self.write_moved(name, self.ORIGINAL[name])
        inode = os.stat(self.root / "etc/flip/timer").st_ino
        report = self.restore()
        self.assertEqual((report["stores"], report["left"]), ([], []))
        self.assertEqual(sorted(report["times"]), ["/etc/flip/timer", "/etc/flip/timer_sound"])
        self.assertEqual(os.stat(self.root / "etc/flip/timer").st_ino, inode)
        self.assertFalse((self.root / "fixture/interface-restarted").exists())
        self.assert_as_before()

    def test_a_time_left_wrong_is_reported_and_keeps_the_record(self):
        """same() (the restore's one comparison): a modification time apart is a difference; an access time is not."""
        held = {}
        exec(dst.HELD, held)
        was = ["644", "MQo=", "0:0", 5, 3]
        self.assertTrue(held["same"](was, list(was)))
        self.assertTrue(held["same"](["644", "MQo=", "0:0", 5, 9], was))
        self.assertFalse(held["same"](["644", "MQo=", "0:0", 6, 3], was))
        self.assertTrue(held["same"](["644", "MQo=", "0:0", 6, 3], was, times=False))
        self.assertFalse(held["same"](["644", "MAo=", "0:0", 5, 3], was, times=False))
        self.assertTrue(held["same"](["644", "MQo=", "0:0", 6, 3], was[:3]))      # a record from before times were kept
        self.assertFalse(held["same"](None, was))
        self.assertTrue(held["same"](None, None))

    def test_a_record_from_before_times_were_kept_is_still_put_back(self):
        kept = json.loads(self.record.read_text())
        for group in ("stores", "switches"):
            kept[group] = {name: was[:3] if was else was for name, was in kept[group].items()}
        kept["timezone"] = kept["timezone"][:3]
        del kept["sounds"], kept["link_times"]
        self.record.write_text(json.dumps(kept))
        self.disturb()
        report = self.restore()
        self.assertEqual(report["left"], [])
        self.assertEqual((self.root / "etc/flip/timer").read_bytes(), self.ORIGINAL["etc/flip/timer"])
        self.assertEqual(os.readlink(self.root / "etc/localtime"), self.LINK)

    def test_after_a_restart_the_clock_is_left_to_the_hardware_clock(self):
        self.disturb()
        self.clocks(boot="b2", boottime=5.0, realtime=99.0)
        report = self.restore()
        self.assertIn("another boot", report["clock"])
        self.assertFalse((self.root / "fixture/clock-set").exists())
        self.assert_as_before()

    def test_a_clock_already_right_is_not_set(self):
        self.clocks(boot="b1", boottime=500.0, realtime=1_000_500.1)
        self.assertEqual(self.restore()["clock"], "kept")
        self.assertFalse((self.root / "fixture/clock-set").exists())

    def test_no_network_replay_when_automatic_time_was_off(self):
        (self.root / "etc/flip/auto_time").write_bytes(b"0\n")
        kept = json.loads(self.record.read_text())
        kept["switches"]["auto_time"] = json.loads(script(dst.FACTS, self.root))["switches"]["auto_time"]
        self.record.write_text(json.dumps(kept))
        report = self.restore()
        self.assertNotIn("replay", report)
        self.assertFalse((self.root / "fixture/nitz-args").exists())

    def watch(self, deadline):
        place = self.root / "place"
        place.mkdir(exist_ok=True)
        watchdog = subprocess.Popen([sys.executable, "-B", "-c", dst.RESTORE, "watch", str(self.record), str(self.root),
                                     str(place), str(deadline)])
        self.addCleanup(lambda: (watchdog.kill(), watchdog.wait()) if watchdog.poll() is None else None)
        return place, watchdog

    def test_the_watchdog_restores_by_itself_at_its_deadline(self):
        self.disturb()
        place, watchdog = self.watch(deadline=600)
        time.sleep(1.5)
        self.assertIsNone(watchdog.poll())
        self.assertFalse((place / "restored").exists())
        self.clocks(boot="b1", boottime=601.0, realtime=99.0)
        self.assertEqual(watchdog.wait(timeout=15), 0)
        self.assertEqual(json.loads((place / "restored").read_text())["left"], [])
        self.assert_as_before()

    def test_the_watchdog_does_nothing_once_the_host_has_finished(self):
        self.disturb()
        place, watchdog = self.watch(deadline=600)
        (place / "done").touch()
        self.assertEqual(watchdog.wait(timeout=15), 0)
        self.assertFalse((place / "restored").exists())
        self.assertEqual((self.root / "etc/flip/auto_time").read_bytes(), b"0\n")


class TouchFuture(unittest.TestCase):
    """FLIP_DST_TOUCH_FUTURE=1: the repair of files a run left with a future modification time."""
    NOW = 1_795_000_000_000_000_000                # the fixture's real time (ns)
    AHEAD = 1_804_900_000_000_000_000              # March 2027
    PAST = 1_763_000_000_000_000_000

    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="flip-dst-touch-")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        (self.root / "etc/flip").mkdir(parents=True)
        (self.root / "fixture").mkdir()
        (self.root / "fixture/clocks.json").write_text(json.dumps({"boot": "b1", "boottime": 5.0,
                                                                  "realtime": self.NOW / 1e9}))
        self.files = {"etc/flip/timer": self.AHEAD, "etc/flip/timer_sound": self.AHEAD,
                      "etc/flip/timer_vibrate": (self.PAST, self.AHEAD), "etc/flip/alarms": self.PAST,
                      "etc/flip/auto_time": self.PAST, "etc/flip/brightness": self.AHEAD, "etc/timezone": self.PAST}
        for name, times in self.files.items():
            atime, mtime = times if isinstance(times, tuple) else (times, times)
            (self.root / name).write_bytes(b"1\n")
            os.utime(self.root / name, ns=(atime, mtime))
        os.symlink("/usr/share/zoneinfo/America/Chicago", self.root / "etc/localtime")
        os.utime(self.root / "etc/localtime", ns=(self.PAST, self.PAST), follow_symlinks=False)
        self.record = self.root / "var/lib/flip/.dst-journey.json"

    def future(self):
        return json.loads(script(dst.RESTORE, "future", self.record, self.root))

    def test_only_tracked_files_ahead_of_now_get_now(self):
        before = {name: os.stat(self.root / name) for name in self.files}
        self.assertEqual(self.future(), {"touched": ["timer", "timer_sound", "timer_vibrate"], "ahead": []})
        self.assertEqual(os.stat(self.root / "etc/flip/timer").st_atime_ns, self.NOW)       # before a read moves it
        self.assertEqual(os.stat(self.root / "etc/flip/timer_vibrate").st_atime_ns, self.PAST)
        for name in ("etc/flip/timer", "etc/flip/timer_sound", "etc/flip/timer_vibrate"):
            st = os.stat(self.root / name)
            self.assertEqual(st.st_mtime_ns, self.NOW, name)
            self.assertEqual((self.root / name).read_bytes(), b"1\n")
            self.assertEqual(st.st_ino, before[name].st_ino)
        for name in ("etc/flip/alarms", "etc/flip/auto_time", "etc/timezone"):       # not ahead: untouched
            self.assertEqual(os.stat(self.root / name).st_mtime_ns, self.PAST, name)
        self.assertEqual(os.stat(self.root / "etc/flip/brightness").st_mtime_ns, self.AHEAD)   # not the journey's
        self.assertEqual(os.lstat(self.root / "etc/localtime").st_mtime_ns, self.PAST)
        self.assertEqual(self.future(), {"touched": [], "ahead": []})

    def test_a_run_record_on_the_phone_refuses_and_changes_nothing(self):
        self.record.parent.mkdir(parents=True)
        self.record.write_text("{}")
        self.assertEqual(self.future(), {"refused": "record"})
        self.assertEqual(os.stat(self.root / "etc/flip/timer").st_mtime_ns, self.AHEAD)

    def test_the_host_side_needs_the_network_time_and_says_the_names(self):
        def ran(host, answer):
            phone = FakePhone(answers=[("$ python3 - future", answer)])
            with mock.patch.dict(os.environ, {"FLIP_DST_TOUCH_FUTURE": "1"}), \
                    mock.patch.object(dst, "host_clock", return_value=host):
                try:
                    dst.run(phone)
                    return phone, None
                except j.JourneyError as failed:
                    return phone, str(failed)
        phone, failed = ran(HOST, '{"touched": ["timer", "timer_sound"], "ahead": []}')
        self.assertIsNone(failed)
        self.assertEqual([c for c, _ in phone.commands], [f"python3 - future {dst.RECORD} /"])
        self.assertEqual(phone.steps, ["modification times ahead of now set to now: timer, timer_sound"])
        phone, failed = ran(dict(HOST, offset=30.0), "{}")
        self.assertIn("not started", failed)
        self.assertEqual(phone.commands, [])
        phone, failed = ran(dict(HOST, ntp="no"), "{}")
        self.assertIn("NTP", failed)
        self.assertEqual(phone.commands, [])
        self.assertIn("FLIP_DST_RESTORE", ran(HOST, '{"refused": "record"}')[1])
        self.assertIn("still ahead of now: alarms", ran(HOST, '{"touched": [], "ahead": ["alarms"]}')[1])


class DstRun(unittest.TestCase):
    """run() through a fake phone: admission refuses before anything is changed; a failure or Ctrl-C in the body
    still puts everything back and stops the watchdog."""
    def phone(self, facts=DST_FACTS, restore='{"left": [], "clock": "set", "stores": []}', made="MADE\n"):
        plan = dst.choose(dst.zone_of(facts["link"]), time.time())
        offsets = " ".join(str(plan[kind][side]) for kind in ("spring", "fall") for side in (1, 2))
        answers = [(dst.FACTS, json.dumps(facts)), (dst.ZONECHECK, offsets + "\n"), ("$ python3 - restore", restore),
                   (spc.DISARM, "STOPPED\n"),
                   ("$ python3 -c " + shlex.quote(dst.MAKE_RECORD), made), ("$ python3 -c 'import time; print", "1000.0\n")]
        return FakePhone(answers=answers)

    def run_with(self, phone, body):
        with mock.patch.object(dst.j, "far_end_ready", return_value=True), \
                mock.patch.object(dst.isd, "far_number", return_value=NUMBER), \
                mock.patch.object(dst, "host_clock", return_value=HOST), \
                mock.patch.object(dst, "body", body):
            dst.run(phone)

    def test_admission_refuses_before_anything_is_changed(self):
        phone = self.phone(dict(DST_FACTS, alarms=2))
        with self.assertRaisesRegex(j.JourneyError, "not started"):
            self.run_with(phone, mock.Mock())
        self.assertEqual([command for command, _ in phone.commands], ["python3 - /"])
        phone = self.phone(made="UNRESOLVED\n")
        with self.assertRaisesRegex(j.JourneyError, "not started"):
            self.run_with(phone, mock.Mock())
        self.assertEqual(phone.sent("mkdir"), [])

    def test_ctrl_c_in_the_body_still_puts_everything_back(self):
        phone = self.phone()
        def interrupted(*arguments):
            raise KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.run_with(phone, interrupted)
        commands = [command for command, _ in phone.commands]
        restore = commands.index(f"python3 - restore {dst.RECORD} /")
        watchdog = next(i for i, c in enumerate(commands) if "watch.py watch" in c)
        self.assertLess(watchdog, restore)
        self.assertTrue(any(c.endswith("/done; true") for c in commands[restore:]))
        self.assertIn(f"rm -- {dst.RECORD}", commands[restore:])

    def test_a_failed_body_and_a_failed_restore_are_both_said_and_the_record_kept(self):
        phone = self.phone(restore=j.JourneyError("the phone refused: python3"))
        def failing(*arguments):
            raise j.JourneyError("the body failed")
        with self.assertRaisesRegex(j.JourneyError, "the body failed; and .*could not be put back"):
            self.run_with(phone, failing)
        self.assertEqual(phone.sent(f"rm -- {dst.RECORD}"), [])

    def test_a_file_left_unrestored_keeps_the_record(self):
        phone = self.phone(restore='{"left": ["/etc/flip/auto_time"], "clock": "set", "stores": []}')
        with self.assertRaisesRegex(j.JourneyError, "NOT PUT BACK: /etc/flip/auto_time"):
            self.run_with(phone, mock.Mock(return_value=None))
        self.assertEqual(phone.sent(f"rm -- {dst.RECORD}"), [])

    def test_a_good_run_removes_its_record(self):
        phone = self.phone()
        self.run_with(phone, mock.Mock(return_value=None))
        self.assertEqual(len(phone.sent(f"rm -- {dst.RECORD}")), 1)

    def test_the_record_holds_the_sound_settings_and_the_zone_links_times(self):
        phone = self.phone()
        self.run_with(phone, mock.Mock(return_value=None))
        record = json.loads(next(stdin for command, stdin in phone.commands if dst.MAKE_RECORD in command))
        self.assertEqual((record["sounds"], record["link_times"]), (DST_FACTS["sounds"], DST_FACTS["link_times"]))


if __name__ == "__main__":
    unittest.main()

"""DB-4: the SMS spool ingest in batches (MessageStore.ingest: INGEST_BATCH entries per transaction, the marks settled
in pages, IngestSummary counts). Real MessageStore, real SQLite, real spool files; synthetic PDUs only.

usage: [FLIP_TEST_ROOT=TREE] python3 -I tools/platform/sqlite-durability/bounded-ingest/test_bounded_ingest.py [-v]
       (FLIP_FAULT_SHIM=fault.so: a prebuilt ../native-review/fault.c instead of compiling it here)

Each docstring starts with what it holds the code before this change to (main fadb3f72: one transaction for the whole
spool, a list of message ids): "must fail before" (on behaviour: these tests read the store, the spool and SQLite's
statements, never the return value) or "control" (passes before too), or "new API" (the return value itself). The
older code ignores INGEST_BATCH set on an instance, so the same test runs on both. Faults are Python-level
(sqlite_durable.sync_directory, os.unlink, os.fsync of the spool) except the poisoned COMMIT (../native-review/fault.c
under LD_PRELOAD, in a child process).
"""
import contextlib
import errno
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = Path(os.environ.get("FLIP_TEST_ROOT") or HERE.parents[3])
LIB = ROOT / "build/rootfs-overlay/usr/local/lib/flip"
SBIN = ROOT / "build/rootfs-overlay/usr/local/sbin"
PDUS = HERE.parent / "inbound-dedup"                   # the synthetic PDU builder (pdus.py), read-only
sys.path[:0] = [str(PDUS), str(LIB)]
import message_store                                   # noqa: E402
import sqlite_durable                                  # noqa: E402
from pdus import deliver                               # noqa: E402

UNSETTLED = getattr(message_store, "SpoolSyncUncertain", sqlite_durable.CommitUncertain)
TOKEN = "1111111111111111"
SECOND = 1795469823
WHEN = time.time()                                     # one PDU timestamp per run: the same text gives the same bytes


def name(serial, second=SECOND, extra=""):
    """The adapter's spool name; sorted by SERIAL (fixed width), EXTRA sorts right after SERIAL's own name."""
    return f"{second}-{10000 + serial:05d}{extra}-n{serial}.r{TOKEN}.pdu"


def text(body):
    return deliver(text=body, when=WHEN)


def segment(body, reference, total, sequence):
    return deliver(text=body, when=WHEN, concat=(reference, total, sequence))


class Spool(unittest.TestCase):
    batch = 64

    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="flip-bounded-")
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root = self.work / "store"
        self.spool = self.root / "messages"
        self.spool.mkdir(parents=True)
        self.open()
        self.addCleanup(lambda: self.store and self.store.close())

    def open(self, batch=None):
        """The store opened (again: a new process), with BATCH entries per ingest transaction."""
        if getattr(self, "store", None):
            self.store.close()
        self.store = message_store.MessageStore(self.root)
        self.store.INGEST_BATCH = batch or self.batch

    def put(self, serial, pdu, **naming):
        path = self.spool / name(serial, **naming)
        path.write_text(pdu + "\n")
        return path

    def count(self, sql, *arguments):
        with contextlib.closing(sqlite3.connect(self.root / "messages.sqlite")) as fresh:   # what was committed
            return fresh.execute(sql, arguments).fetchone()[0]

    def bodies(self):
        with contextlib.closing(sqlite3.connect(self.root / "messages.sqlite")) as fresh:
            return sorted(r[0] for r in fresh.execute(
                "SELECT body FROM messages WHERE direction='incoming' AND status!='Receiving'"))

    def marks(self):
        return self.count("SELECT count(*) FROM raw_pdus WHERE removal_pending=1")

    def left(self):
        return sorted(p.name for p in self.spool.iterdir())

    def notices(self):
        """The notification hints one drain of the outbox writes now (one aggregate hint, or none)."""
        hints = self.work / "events"
        before = hints.read_text().count("+FLIPSMS: received") if hints.exists() else 0
        self.store.notify_pending(str(hints))
        return (hints.read_text().count("+FLIPSMS: received") if hints.exists() else 0) - before

    @contextlib.contextmanager
    def transactions(self):
        """Each committed transaction of the store's connection, in order, as its statements (SQLite's own trace)."""
        committed, current = [], [None]

        def seen(statement):
            if statement.startswith("BEGIN"):
                current[0] = []
            elif statement == "COMMIT" and current[0] is not None:
                committed.append(current[0])
                current[0] = None
            elif current[0] is not None:
                current[0].append(" ".join(statement.split()))
        self.store.db.set_trace_callback(seen)
        try:
            yield committed
        finally:
            self.store.db.set_trace_callback(None)

    @staticmethod
    def rows_per_transaction(committed):
        """The raw rows each transaction that inserted any inserted."""
        counts = [sum(s.startswith("INSERT INTO raw_pdus") for s in statements) for statements in committed]
        return [n for n in counts if n]

    @staticmethod
    def clears(committed):
        """The transactions that cleared removal marks."""
        return [t for t in committed if any("SET removal_pending=NULL" in s for s in t)]

    def settled(self):
        """Ingest, which must settle the spool; its result."""
        try:
            return self.store.ingest()
        except UNSETTLED as error:
            self.fail(f"spool not settled: {error}")


class Batches(Spool):
    def backlog(self, count):
        """COUNT single texts, then two multipart messages: one whose three parts lie far apart in the spool (first,
        middle, last name), one whose two parts are neighbours; the texts each body. Returns the expected bodies."""
        expected = []
        for serial in range(count):
            self.put(serial, text(f"Text {serial}"))
            expected.append(f"Text {serial}")
        far = ["Far one ", "far two ", "far three"]
        for sequence, serial in zip((1, 2, 3), (0, count // 2, count + 5)):    # first, middle and last
            self.put(serial, segment(far[sequence - 1], 41, 3, sequence), extra=f"f{sequence}")
        for sequence in (1, 2):
            self.put(count + 1, segment(("Near one ", "near two")[sequence - 1], 42, 2, sequence), extra=f"m{sequence}")
        return sorted(expected + ["".join(far), "Near one near two"])

    def test_every_batch_size_stores_each_message_once_with_parts_across_batches(self):
        """control. Batch sizes 1, 2, 3 and 64 over 70 texts and two multipart messages whose parts lie in different
        batches: every message once, complete, one notice for the whole run, the spool empty, no mark left."""
        for batch in (1, 2, 3, 64):
            with self.subTest(batch=batch):
                for path in self.spool.iterdir():
                    path.unlink()
                self.store.close()
                (self.root / "messages.sqlite").unlink()
                self.open(batch)
                expected = self.backlog(70)
                self.settled()
                self.assertEqual(self.bodies(), expected)
                self.assertEqual(self.count("SELECT count(*) FROM messages"), 72)
                self.assertEqual(self.count("SELECT count(*) FROM message_notification_outbox"), 72)
                self.assertEqual((self.left(), self.marks()), ([], 0))
                self.assertEqual(self.notices(), 1)

    def test_one_transaction_per_batch_not_per_backlog(self):
        """must fail before (one transaction held every raw row of the backlog). 130 files, 64 per batch: three
        transactions of 64, 64 and 2 raw rows; with 1 per batch, five files are five transactions."""
        for serial in range(130):
            self.put(serial, text(f"Text {serial}"))
        with self.transactions() as committed:
            self.settled()
        self.assertEqual(self.rows_per_transaction(committed), [64, 64, 2])
        self.assertEqual(self.count("SELECT count(*) FROM messages"), 130)
        self.open(1)
        for serial in range(200, 205):
            self.put(serial, text(f"Text {serial}"))
        with self.transactions() as committed:
            self.settled()
        self.assertEqual(self.rows_per_transaction(committed), [1] * 5)

    def test_marks_are_settled_in_pages(self):
        """must fail before (one clear for every mark). 130 marks left by an earlier ingest whose spool sync failed:
        the next ingest removes and clears them in pages of 64 (three directory syncs, three clears), every mark
        cleared, nothing stored again."""
        for serial in range(130):
            self.put(serial, text(f"Text {serial}"))
        syncs, real = [], os.fsync
        spool = os.stat(self.spool)

        def fsync(descriptor, fail=[True]):
            if os.path.samestat(os.fstat(descriptor), spool):
                syncs.append("spool")
                if fail[0]:
                    fail[0] = False
                    raise OSError(errno.EIO, "injected spool directory sync failure")
            return real(descriptor)
        with mock.patch("os.fsync", fsync):
            with self.assertRaises(UNSETTLED):
                self.store.ingest()
            self.assertEqual(self.marks(), 130)
            syncs.clear()
            with self.transactions() as committed:
                self.settled()
        self.assertEqual((self.marks(), len(syncs), len(self.clears(committed))), (0, 3, 3))
        self.assertEqual(self.count("SELECT count(*) FROM messages"), 130)
        self.assertEqual(self.notices(), 1)


class Known(Spool):
    batch = 2

    def test_a_known_file_in_a_batch_is_consumed_never_stored_again(self):
        """control. A file whose name and bytes are already recorded (it came back) between new ones, across batches:
        removed, not stored again, no notice of its own; the new ones stored once, each with its notice row."""
        self.put(2, text("Came back"))
        self.settled()
        self.assertEqual(self.notices(), 1)
        for serial in (0, 1, 3, 4):
            self.put(serial, text(f"New {serial}"))
        self.put(2, text("Came back"))
        self.settled()
        self.assertEqual(self.bodies(), ["Came back", "New 0", "New 1", "New 3", "New 4"])
        self.assertEqual((self.left(), self.marks()), ([], 0))
        self.assertEqual(self.count("SELECT count(*) FROM message_notification_outbox"), 4)

    def test_a_spool_of_only_known_files_is_confirmed_before_any_removal(self):
        """control. Every file already recorded: nothing is written, the barrier still comes before the first
        removal."""
        for serial in range(5):
            self.put(serial, text(f"Known {serial}"))
        self.settled()
        for serial in range(5):
            self.put(serial, text(f"Known {serial}"))
        events, unlink, barrier = [], os.unlink, sqlite_durable.Connection.barrier

        def logged_unlink(path, *arguments, **options):
            events.append("unlink")
            return unlink(path, *arguments, **options)

        def logged_barrier(db):
            events.append("barrier")
            return barrier(db)
        with mock.patch("os.unlink", logged_unlink), mock.patch.object(sqlite_durable.Connection, "barrier",
                                                                       logged_barrier):
            self.settled()
        self.assertEqual(events[0], "barrier")
        self.assertEqual(events.count("unlink"), 5)
        self.assertEqual((self.left(), self.count("SELECT count(*) FROM messages")), ([], 5))


class Failures(Spool):
    batch = 2

    def texts(self, count):
        return [self.put(serial, text(f"Text {serial}")) for serial in range(count)]

    def test_a_failed_unlink_is_said_after_every_batch_and_removed_by_the_next_ingest(self):
        """control. The unlink of the second file fails: every batch is still stored (the later ones too), the call
        then says the spool is not settled; that file and its mark stay, and the next ingest removes it without a
        second message or notice."""
        paths = self.texts(7)
        unlink = os.unlink

        def failing(path, *arguments, **options):
            if os.fsdecode(path).endswith(paths[1].name):
                raise OSError(errno.EIO, "injected unlink failure")
            return unlink(path, *arguments, **options)
        with mock.patch("os.unlink", failing):
            with self.assertRaises(UNSETTLED):
                self.store.ingest()
        self.assertEqual(self.count("SELECT count(*) FROM messages"), 7)
        self.assertEqual((self.left(), self.marks()), ([paths[1].name], 1))
        self.settled()
        self.assertEqual((self.left(), self.marks(), self.count("SELECT count(*) FROM messages")), ([], 0, 7))
        self.assertEqual(self.notices(), 1)

    def fail_sync(self, call):
        """The store's directory sync number CALL (counted from now) fails: each batch's commit syncs before COMMIT
        (1, 3, ...) and after it (2, 4, ...)."""
        real, calls = sqlite_durable.sync_directory, [0]

        def sync(path):
            calls[0] += 1
            if calls[0] == call:
                raise OSError(errno.EIO, "injected directory sync failure")
            return real(path)
        return mock.patch.object(sqlite_durable, "sync_directory", sync)

    def test_a_failure_before_a_batch_commit_keeps_the_batches_before_it(self):
        """must fail before (one transaction: nothing stored). The second batch's sync before COMMIT fails: the
        first batch is committed with its notices, every file is still in the spool (none removed before the
        barrier), the call raises a plain error; the next run stores the rest, removes everything, each message once."""
        self.texts(6)
        with self.fail_sync(3), self.assertRaises(sqlite3.Error) as caught:
            self.store.ingest()
        self.assertNotIsInstance(caught.exception, sqlite_durable.CommitUncertain)
        self.assertEqual(self.count("SELECT count(*) FROM messages"), 2)
        self.assertEqual(self.count("SELECT count(*) FROM message_notification_outbox"), 2)
        self.assertEqual(len(self.left()), 6)
        self.open()
        self.settled()
        self.assertEqual((self.bodies(), self.left(), self.marks()), ([f"Text {n}" for n in range(6)], [], 0))
        self.assertEqual(self.notices(), 1)

    def test_an_uncertain_sync_after_a_batch_commit_stops_the_call(self):
        """must fail before (its one commit was confirmed: every file removed). The second batch's sync after COMMIT
        fails: CommitUncertain, the connection is not poisoned, the two batches are in the store, every file stays,
        the third batch is not recorded; the next ingest on the same connection confirms, stores the third, removes
        all six, each message once."""
        self.texts(6)
        with self.fail_sync(4), self.assertRaises(sqlite_durable.CommitUncertain):
            self.store.ingest()
        self.assertFalse(self.store.db.poisoned)
        self.assertEqual(self.count("SELECT count(*) FROM messages"), 4)
        self.assertEqual(len(self.left()), 6)
        self.settled()
        self.assertEqual((self.bodies(), self.left(), self.marks()), ([f"Text {n}" for n in range(6)], [], 0))
        self.assertEqual(self.notices(), 1)


POISONED = r"""
import json, os, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import sqlite3, message_store, sqlite_durable
root = Path(sys.argv[3]).resolve()
store = message_store.MessageStore(root)
store.INGEST_BATCH = 2
os.environ["SQLITE_AUDIT_DB"] = str(root / "messages.sqlite")
read, reads = message_store.spool_read, [0]
def arming(*arguments):
    reads[0] += 1
    if reads[0] == 3:                                  # the first file of the second batch: its COMMIT will fail
        os.environ["SQLITE_AUDIT_FAULT"] = "db-all"
    return read(*arguments)
message_store.spool_read = arming
log = {}
try:
    store.ingest()
    log["first"] = "ok"
except sqlite_durable.CommitUncertain:
    log["first"] = "uncertain"
log["poisoned"] = bool(store.db.poisoned)
os.environ["SQLITE_AUDIT_FAULT"] = "off"
try:
    store.ingest()
    log["reused"] = "ok"
except sqlite_durable.CommitUncertain:
    log["reused"] = "uncertain"
store.close()
print(json.dumps(log))
"""


class Poisoned(Spool):
    """A COMMIT that fails inside SQLite (its sync of the database file: ../native-review/fault.c, LD_PRELOAD) in the
    second batch, in a child process."""
    batch = 2

    @classmethod
    def setUpClass(cls):
        import platform
        cls.build = tempfile.TemporaryDirectory(prefix="flip-bounded-fault-")
        if os.environ.get("FLIP_FAULT_SHIM"):
            cls.shim = Path(os.environ["FLIP_FAULT_SHIM"]).resolve()
            return
        cls.shim = Path(cls.build.name) / "fault.so"
        compiler = "arm-linux-gnueabihf-gcc" if platform.machine().startswith("arm") else "cc"
        subprocess.run([compiler, "-shared", "-fPIC", "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-DSQLITE_AUDIT_NO_WRITE_TRACE", str(HERE.parent / "native-review/fault.c"), "-ldl",
                        "-o", str(cls.shim)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def test_a_poisoned_commit_keeps_the_batches_before_it_and_is_never_reused(self):
        """must fail before (its one COMMIT failed: nothing stored). The second batch's COMMIT fails inside SQLite:
        CommitUncertain, the connection poisoned and refused again; opened again (the next run), the first batch's
        two messages and their notices are there, every file is still in the spool; that run stores the other four,
        removes all six, each message once."""
        for serial in range(6):
            self.put(serial, text(f"Text {serial}"))
        self.store.close()
        self.store = None
        result = subprocess.run([sys.executable, "-I", "-B", "-c", POISONED, str(LIB), str(PDUS), str(self.root)],
                                env=dict(os.environ, LD_PRELOAD=str(self.shim)), capture_output=True, text=True,
                                timeout=300)
        self.assertEqual(result.returncode, 0, result.stderr)
        log = json.loads(result.stdout.splitlines()[-1])
        self.assertEqual(log, dict(first="uncertain", poisoned=True, reused="uncertain"))
        self.open()
        self.assertEqual(self.count("SELECT count(*) FROM messages"), 2)
        self.assertEqual(self.count("SELECT count(*) FROM message_notification_outbox"), 2)
        self.assertEqual(len(self.left()), 6)
        self.settled()
        self.assertEqual((self.bodies(), self.left(), self.marks()), ([f"Text {n}" for n in range(6)], [], 0))
        self.assertEqual(self.notices(), 1)


class Producer(Spool):
    batch = 2

    def during(self, publish):
        """Patch the spool read so PUBLISH(number of reads so far) runs before each read (a producer in the call)."""
        read, reads = message_store.spool_read, [0]

        def reading(*arguments):
            reads[0] += 1
            publish(reads[0])
            return read(*arguments)
        return mock.patch.object(message_store, "spool_read", reading)

    def test_names_published_during_the_call(self):
        """must fail before (its one listing never saw the name ahead of the cursor). While the second batch is read,
        three files appear: one behind the cursor is left for the next ingest; one ahead of the cursor, before the
        last name listed at the start, is taken now, in place of that last file (the budget: as many files as were
        listed), and one after every listed name is not reached; the next ingest takes the three left."""
        for serial in range(6):
            self.put(serial, text(f"Text {serial}"))
        behind, ahead, beyond = name(0, extra="b"), name(4, extra="a"), name(0, second=SECOND + 1)

        def publish(reads):
            if reads == 3:
                for late in (behind, ahead, beyond):
                    (self.spool / late).write_text(text(late) + "\n")
        with self.during(publish):
            self.settled()
        self.assertEqual(self.left(), sorted([behind, beyond, name(5)]))
        self.assertIn(ahead, self.bodies())
        self.assertEqual(self.count("SELECT count(*) FROM messages"), 6)
        self.settled()
        self.assertEqual((self.left(), self.count("SELECT count(*) FROM messages")), ([], 9))

    def test_a_producer_ahead_of_the_cursor_cannot_keep_one_call_running(self):
        """control. Before every read the producer publishes a name ahead of the cursor and before the last name
        listed at the start (each right after the previous one), 40 in all: the call takes as many files as it listed
        (5) and returns; later calls drain the rest, each file stored once."""
        for serial in range(5):
            self.put(serial, text(f"Text {serial}"))
        published = []

        def publish(reads):
            if len(published) < 40:
                late = name(3, extra="x" * (len(published) + 1))     # after name(3) and its forerunners
                (self.spool / late).write_text(text(late) + "\n")
                published.append(late)
        with self.during(publish):
            self.settled()
        self.assertEqual(self.count("SELECT count(*) FROM messages"), 5)
        self.assertGreater(len(published), 5)                        # the producer was ahead during the call
        for _ in range(50):
            if not self.left():
                break
            self.settled()
        self.assertEqual(self.left(), [])
        self.assertEqual(self.count("SELECT count(*) FROM messages"), 5 + len(published))
        self.assertEqual(len(set(self.bodies())), 5 + len(published))

    def test_a_concurrent_producer_never_stops_a_call_from_returning(self):
        """control. A thread keeps publishing files (names among and after the first listing's) while one
        entry per batch is ingested; the call returns while the producer is still running; once it stops, every file
        it wrote is stored once and the spool is empty."""
        self.open(1)
        for serial in range(0, 400, 4):
            self.put(serial, text(f"Text {serial}"))
        written, stop = [], threading.Event()

        def produce():
            serial, deadline = 1, time.monotonic() + 30
            while not stop.is_set() and time.monotonic() < deadline:
                for late in (name(serial % 400, extra=f"p{serial}"), name(serial, second=SECOND + 1)):
                    temporary = self.spool / (".incoming-" + late)
                    temporary.write_text(text(late) + "\n")
                    temporary.rename(self.spool / late)               # published whole, as the adapter does
                    written.append(late)
                serial += 1
                time.sleep(0.001)
        thread = threading.Thread(target=produce, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 30)
        self.addCleanup(stop.set)
        started = time.monotonic()
        self.settled()
        self.assertTrue(thread.is_alive(), "the producer stopped first: the call did not return under load")
        self.assertLess(time.monotonic() - started, 60)
        stop.set()
        thread.join(30)
        self.open(64)
        for _ in range(1000):
            if not self.left():
                break
            self.settled()
        self.assertEqual(self.left(), [])
        self.assertEqual(self.count("SELECT count(*) FROM messages"), 100 + len(written))


class Summary(Spool):
    def test_the_return_is_counts_that_do_not_grow_with_the_backlog(self):
        """new API. messages: complete ones stored; consumed: removals confirmed (a part and a known file included);
        unread: entries left unread (a FIFO under a spool name). A frozen value without a length."""
        for serial in range(3):
            self.put(serial, text(f"Text {serial}"))
        self.put(3, segment("Only the first ", 43, 2, 1))
        os.mkfifo(self.spool / name(4))
        self.put(5, text("Came back"))
        self.settled()
        self.put(5, text("Came back"))
        result = self.settled()
        self.assertEqual(result, message_store.IngestSummary(messages=0, consumed=1, unread=1))
        for serial in range(6, 9):
            self.put(serial, text(f"Text {serial}"))
        self.assertEqual(self.settled(), message_store.IngestSummary(messages=3, consumed=3, unread=1))
        with self.assertRaises(TypeError):
            len(result)
        with self.assertRaises(AttributeError):
            result.messages = 1

    def test_flip_sms_ingest_prints_the_counts(self):
        """new API. `flip-sms ingest` prints one line of counts, never message ids."""
        self.put(0, text("Hello"))
        self.store.close()
        self.store = None
        done = subprocess.run([sys.executable, "-B", str(SBIN / "flip-sms"), "ingest"], capture_output=True, text=True,
                              env=dict(os.environ, FLIP_SMS_STORE=str(self.root)), timeout=120)
        self.assertEqual((done.returncode, done.stdout), (0, "messages 1 consumed 1 unread 0\n"), done.stderr)
        self.open()


if __name__ == "__main__":
    unittest.main()

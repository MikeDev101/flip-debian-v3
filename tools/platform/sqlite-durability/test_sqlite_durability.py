"""Commit durability of the SMS, call and MMS stores (sqlite_durable), with real SQLite and OS-level faults.

usage: python3 -I tools/platform/sqlite-durability/test_sqlite_durability.py
       FLIP_DURABLE_LIB=DIR ... : the helper from DIR instead
       FLIP_FAULT_SHIM=fault.so ... : a prebuilt native-review/fault.c instead of compiling it here
Faults: os.fsync of the store's own directory fails with EIO on the calls a test plans (the helper's barriers;
SQLite's own syncs are C and untouched); a read-only directory makes SQLite's journal deletion fail inside COMMIT;
a reader holding the database makes COMMIT busy. Synthetic data only.
"""
import contextlib
import errno
import functools
import importlib.machinery
import io
import json
import os
from pathlib import Path
import runpy
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
LIB = ROOT / "build/rootfs-overlay/usr/local/lib/flip"
SBIN = ROOT / "build/rootfs-overlay/usr/local/sbin"
MMS = ROOT / "tools/telephony/mms"
DURABLE = Path(os.environ.get("FLIP_DURABLE_LIB") or LIB)
ATOMIC = ROOT / "tools/platform/atomic-file"
sys.path[:0] = [str(DURABLE), str(LIB), str(MMS), str(ATOMIC)]
import flip_atomic
from native_test_support import component_environment
import sqlite_durable                                                   # noqa: E402
from sqlite_durable import CommitUncertain                              # noqa: E402
import call_store                                                       # noqa: E402
import message_store                                                    # noqa: E402
import mms_net                                                          # noqa: E402
import mms_pdu                                                          # noqa: E402
import mms_store                                                        # noqa: E402

def setUpModule():
    component = component_environment(flip_atomic, ATOMIC)
    component.__enter__()
    unittest.addModuleCleanup(component.__exit__, None, None, None)


HELLO = "00040A9121436587090000621151320300000AE8329BFD4697D9EC37"       # tests/test_message_store.py fixtures
UNICODE = "00040A912143658709000862115132030000080048006900202713"
REAL_FSYNC = os.fsync
REAL_UNLINK = os.unlink


def spool_message(store, name):
    """The message the spool file NAME was recorded as (ingest returns counts: message_store.IngestSummary)."""
    return store.db.execute("SELECT message FROM raw_pdus WHERE id=?",
                            (message_store.spool_identity(name),)).fetchone()[0]


def load(path, name):
    return importlib.machinery.SourceFileLoader(name, str(path)).load_module()


class Faults:
    """os.fsync on ROOT's directory: counted in .calls, logged in .events, and failed (EIO) on the planned calls."""

    def __init__(self, root, events=None):
        self.root, self.calls, self.failing, self.events = os.stat(root), 0, set(), events if events is not None else []

    def fail(self, *after):
        """Fail these calls, counted from now (1 = the next directory sync)."""
        self.failing = {self.calls + n for n in after}

    def fail_from(self, n):
        self.failing = set(range(self.calls + n, self.calls + n + 10000))

    def __call__(self, descriptor):
        info = os.fstat(descriptor)
        if stat.S_ISDIR(info.st_mode) and os.path.samestat(info, self.root):
            self.calls += 1
            self.events.append("barrier")
            if self.calls in self.failing:
                self.events.append("barrier failed")
                raise OSError(errno.EIO, "injected directory sync failure")
        return REAL_FSYNC(descriptor)


class Base(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="flip-durable-")
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root = self.work / "store"
        self.root.mkdir(mode=0o700)
        self.events = []
        self.faults = Faults(self.root, self.events)
        patcher = mock.patch("os.fsync", self.faults)
        patcher.start()
        self.addCleanup(patcher.stop)

    def connect(self, **options):
        db = sqlite_durable.connect(self.root / "t.sqlite", **options)
        self.addCleanup(db.close)
        return db

    def reopen_count(self, table="t", name="t.sqlite"):
        """Rows as a fresh connection sees them (a hot journal is rolled back first)."""
        with contextlib.closing(sqlite3.connect(self.root / name)) as db:
            return db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]

    def counted(self, action):
        before = self.faults.calls
        action()
        return self.faults.calls - before


class Routes(Base):
    """(a) Every route that ends a write transaction syncs the directory before and after COMMIT."""

    def test_each_route_runs_both_barriers(self):
        db = self.connect()
        self.assertEqual(self.counted(lambda: db.executescript("CREATE TABLE t(x PRIMARY KEY, y)")), 2)
        self.assertEqual(self.counted(lambda: db.executescript("CREATE TABLE IF NOT EXISTS t(x)")), 0)  # changed nothing

        def with_block():
            with db:
                db.execute("INSERT INTO t VALUES(1, 'a')")
        self.assertEqual(self.counted(with_block), 2)

        def manual():
            db.execute("INSERT INTO t VALUES(2, 'b')")
            db.commit()
        self.assertEqual(self.counted(manual), 2)

        def begin_immediate():
            with db:
                db.execute("BEGIN IMMEDIATE")
                db.executemany("INSERT INTO t VALUES(?, ?)", [(3, "c"), (4, "d")])
        self.assertEqual(self.counted(begin_immediate), 2)
        # statements that would commit by themselves: one transaction each, through the same commit
        self.assertEqual(self.counted(lambda: db.execute("ALTER TABLE t ADD COLUMN z")), 2)
        self.assertEqual(self.counted(lambda: db.execute("PRAGMA user_version=7")), 2)
        self.assertEqual(self.counted(lambda: db.execute("CREATE INDEX ty ON t(y)")), 2)
        self.assertEqual(self.counted(lambda: db.cursor().execute("DROP INDEX ty")), 2)
        self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 7)
        self.assertEqual(self.reopen_count(), 4)

    def test_reads_and_empty_transactions_cost_no_sync(self):
        db = self.connect()
        db.executescript("CREATE TABLE t(x PRIMARY KEY)")
        with db:
            db.execute("INSERT INTO t VALUES(1)")

        def reads():
            db.execute("SELECT * FROM t").fetchall()
            db.execute("WITH r AS (SELECT x FROM t) SELECT count(*) FROM r").fetchone()
            db.execute("PRAGMA table_info(t)").fetchall()
            with db:
                db.execute("BEGIN IMMEDIATE")                      # a write lock, nothing written
            with db:
                db.execute("INSERT OR IGNORE INTO t VALUES(1)")    # a transaction, no page changed
        self.assertEqual(self.counted(reads), 0)

    def test_the_stores_open_through_the_helper(self):
        """(f) Each store: synchronous EXTRA (3), journal DELETE, no spilling mid-transaction; its schema durable."""
        for name, make in (("messages", lambda: message_store.MessageStore(self.root)),
                           ("calls", lambda: call_store.CallStore(self.root, boot="boot")),
                           ("mms", lambda: mms_store.MmsStore(self.root))):
            with self.subTest(store=name):
                syncs = self.faults.calls
                store = make()
                self.addCleanup(store.db.close)
                self.assertIsInstance(store.db, sqlite_durable.Connection)
                self.assertEqual(store.db.execute("PRAGMA synchronous").fetchone()[0], 3)
                self.assertEqual(store.db.execute("PRAGMA journal_mode").fetchone()[0], "delete")
                self.assertEqual(store.db.execute("PRAGMA cache_spill").fetchone()[0], 0)
                self.assertGreater(self.faults.calls, syncs)                   # its schema was created durably


class SpillOff(Base):
    def test_an_open_where_spilling_is_not_off_is_refused_and_closed(self):
        """cache_spill OFF is what keeps every database page unwritten until COMMIT; it is read back, not assumed."""
        with mock.patch.object(sqlite_durable, "SPILL_OFF", "PRAGMA cache_spill=ON"):
            with self.assertRaises(sqlite3.NotSupportedError) as refused:
                sqlite_durable.connect(self.root / "spill.sqlite")
        self.assertIn("spill", str(refused.exception))
        connection = sqlite_durable.connect(self.root / "spill.sqlite")       # the real statement: accepted
        self.addCleanup(connection.close)
        self.assertEqual(connection.execute("PRAGMA cache_spill").fetchone()[0], 0)


class FailedOpen(Base):
    """A store whose open fails (its schema's sync before COMMIT fails) closes its connection at once: no descriptor
    is left for the garbage collector (counted in /proc/self/fd with the collector off)."""

    def test_failed_constructors_leave_no_descriptor(self):
        import gc
        stores = {"messages": lambda: message_store.MessageStore(self.root),
                  "calls": lambda: call_store.CallStore(self.root, boot="boot"),
                  "mms": lambda: mms_store.MmsStore(self.root)}
        gc.disable()
        self.addCleanup(gc.enable)
        for name, make in stores.items():
            with self.subTest(store=name):
                before = len(os.listdir("/proc/self/fd"))
                for _ in range(12):
                    self.faults.fail_from(1)
                    with self.assertRaises(sqlite3.OperationalError):
                        make()
                self.assertEqual(len(os.listdir("/proc/self/fd")), before)
        self.faults.failing = set()
        message_store.MessageStore(self.root).close()                     # and then it opens


class Outcomes(Base):
    """(b), (c) An unconfirmed commit is CommitUncertain and the data is there; a failure before COMMIT is plain."""

    def setUp(self):
        super().setUp()
        self.db = self.connect()
        self.db.executescript("CREATE TABLE t(x PRIMARY KEY)")
        with self.db:
            self.db.execute("INSERT INTO t VALUES(1)")

    def routes(self):
        db = self.db

        def with_block(value):
            with db:
                db.execute("INSERT INTO t VALUES(?)", (value,))

        def manual(value):
            db.execute("INSERT INTO t VALUES(?)", (value,))
            db.commit()

        def script(value):
            db.executescript(f"INSERT INTO t VALUES({value})")

        def autocommit(value):
            db.execute(f"CREATE TABLE t{value}(x)")
        return dict(with_block=with_block, manual=manual, script=script, autocommit=autocommit)

    def test_failed_sync_after_commit_is_uncertain_and_the_data_is_kept(self):
        for value, (name, route) in enumerate(self.routes().items(), 10):
            with self.subTest(route=name):
                self.faults.fail(2)                                         # the sync after COMMIT
                with self.assertRaises(CommitUncertain):
                    route(value)
                self.assertFalse(self.db.in_transaction)
                table = f"t{value}" if name == "autocommit" else "t"
                with contextlib.closing(sqlite3.connect(self.root / "t.sqlite")) as fresh:    # committed
                    found = fresh.execute(f"SELECT count(*) FROM {table}" +
                                          ("" if name == "autocommit" else f" WHERE x={value}")).fetchone()[0]
                    self.assertEqual(found, 0 if name == "autocommit" else 1)
                    self.assertTrue(fresh.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone())

    def test_failed_sync_before_commit_rolls_back(self):
        for value, (name, route) in enumerate(self.routes().items(), 20):
            with self.subTest(route=name):
                self.faults.fail(1)                                         # the sync before COMMIT
                with self.assertRaises(sqlite3.OperationalError) as caught:
                    route(value)
                self.assertNotIsInstance(caught.exception, CommitUncertain)
                self.assertFalse(self.db.in_transaction)
                self.assertEqual(self.reopen_count(), 1)                    # only the original row
                self.assertFalse(self.db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (f"t{value}",)).fetchone())

    def test_error_inside_a_transaction_keeps_the_old_records(self):
        syncs = self.faults.calls
        with self.assertRaises(sqlite3.IntegrityError):
            with self.db:
                self.db.execute("INSERT INTO t VALUES(2)")
                self.db.execute("INSERT INTO t VALUES(1)")                  # constraint
        with self.assertRaises(KeyError):
            with self.db:
                self.db.execute("INSERT INTO t VALUES(3)")
                raise KeyError("forced")
        with self.assertRaises(sqlite3.OperationalError):
            self.db.executescript("INSERT INTO t VALUES(4); INSERT INTO missing VALUES(5)")   # all of it or none
        self.assertEqual(self.reopen_count(), 1)
        self.assertEqual(self.faults.calls, syncs)                          # nothing was committed

    def test_busy_commit_is_a_plain_failure_and_changes_nothing(self):
        db = self.connect(timeout=0.2)
        reader = sqlite3.connect(self.root / "t.sqlite")
        self.addCleanup(reader.close)
        reader.execute("BEGIN")
        reader.execute("SELECT * FROM t").fetchall()                        # SHARED: COMMIT cannot write
        with self.assertRaises(sqlite3.OperationalError) as caught:
            with db:
                db.execute("INSERT INTO t VALUES(5)")
        self.assertNotIsInstance(caught.exception, CommitUncertain)
        self.assertFalse(db.in_transaction)                                 # `with` rolled it back
        reader.rollback()
        self.assertEqual(self.reopen_count(), 1)

    def test_journal_deletion_failing_inside_commit_is_uncertain(self):
        """A real I/O error inside COMMIT (SQLite cannot delete its journal: the commit point): CommitUncertain; here
        the journal stays hot and the next reader rolls the change back, which is why it was never called done."""
        self.db.execute("INSERT INTO t VALUES(6)")
        self.root.chmod(0o500)
        try:
            with self.assertRaises(CommitUncertain) as caught:
                self.db.commit()
        finally:
            self.root.chmod(0o700)
        self.assertIn("disk I/O", str(caught.exception))
        self.assertEqual(self.reopen_count(), 1)

    def test_commit_failure_without_an_error_code_is_uncertain(self):
        class Refusing(sqlite3.Connection):
            def commit(self):
                raise sqlite3.OperationalError("injected")                  # no sqlite_errorcode

        class Injected(sqlite_durable.Connection, Refusing):                # the helper's super().commit() is this
            pass
        db = sqlite3.connect(self.root / "t.sqlite", factory=Injected)
        self.addCleanup(db.close)
        db.execute("INSERT INTO t VALUES(7)")
        with self.assertRaises(sqlite3.Error) as caught:
            db.commit()
        self.assertIsInstance(caught.exception, CommitUncertain)
        self.assertFalse(db.in_transaction)
        self.assertTrue(db.poisoned)

    def test_a_later_barrier_confirms_an_uncertain_commit(self):
        self.faults.fail(2)
        with self.assertRaises(CommitUncertain):
            with self.db:
                self.db.execute("INSERT INTO t VALUES(8)")
        self.assertFalse(self.db.poisoned)                                  # directory only: COMMIT succeeded
        before = self.faults.calls
        self.db.barrier()                                                   # settles it, on the same connection
        self.assertEqual(self.faults.calls, before + 1)
        self.faults.fail(1)
        with self.assertRaises(CommitUncertain):
            self.db.barrier()


class Contract(Base):
    """The supported surface is narrow and enforced: what could commit past the barriers is refused."""

    def test_unsupported_transaction_modes_are_refused_at_open(self):
        options = [dict(isolation_level=None)]
        if hasattr(sqlite3, "LEGACY_TRANSACTION_CONTROL"):
            options += [dict(autocommit=True), dict(autocommit=False)]
        for option in options:
            with self.subTest(option=option), self.assertRaises(sqlite3.NotSupportedError):
                sqlite_durable.connect(self.root / "t.sqlite", **option)
        db = self.connect()
        db.isolation_level = None                                           # switched later: refused at first use
        with self.assertRaises(sqlite3.NotSupportedError):
            db.execute("CREATE TABLE t(x)")

    def test_scripts_with_transaction_control_are_refused_before_anything_runs(self):
        db = self.connect()
        for script in ("CREATE TABLE example(value); COMMIT;", "BEGIN; CREATE TABLE example(value);",
                       "CREATE TABLE example(value); END", "SAVEPOINT a; CREATE TABLE example(value); RELEASE a",
                       "CREATE TABLE example(value); ROLLBACK", "ATTACH 'x.db' AS x", "VACUUM",
                       "PRAGMA journal_mode=WAL", "CREATE TABLE example(value); /* c */ commit"):
            with self.subTest(script=script):
                with self.assertRaises(sqlite3.ProgrammingError):
                    db.executescript(script)
                self.assertFalse(db.in_transaction)
                self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='example'").fetchone())
        self.assertEqual(self.faults.calls, 0)
        self.assertFalse(os.path.exists(str(self.root / "t.sqlite") + "-journal"))
        # literals and comments never count as statements
        db.executescript("CREATE TABLE note(t); INSERT INTO note VALUES('a; COMMIT; b'); -- COMMIT;\n"
                         "INSERT INTO note VALUES(\"x\")")
        self.assertEqual(db.execute("SELECT count(*) FROM note").fetchone()[0], 2)

    def test_commits_and_mode_changes_outside_the_helper_are_refused(self):
        db = self.connect()
        db.executescript("CREATE TABLE t(x)")
        db.execute("INSERT INTO t VALUES(1)")
        for statement in ("COMMIT", "END", "RELEASE x", "  -- c\n commit", "PRAGMA journal_mode=WAL",
                          "PRAGMA synchronous=FULL", "PRAGMA main.synchronous = 1", "PRAGMA cache_spill=ON",
                          "PRAGMA locking_mode=EXCLUSIVE"):
            with self.subTest(statement=statement), self.assertRaises(sqlite3.ProgrammingError):
                db.execute(statement)
        with self.assertRaises(sqlite3.ProgrammingError):
            db.cursor(sqlite3.Cursor)
        self.assertTrue(db.in_transaction)
        db.rollback()


class Ingest(Base):
    """(d) Spool files are removed only after a confirmed barrier, new and deduplicated alike."""

    def setUp(self):
        super().setUp()
        self.store = message_store.MessageStore(self.root)
        self.addCleanup(self.store.close)
        self.spool = self.root / "messages"
        self.spool.mkdir()
        self.hints = self.work / "events"
        events = self.events

        def logged_unlink(path, *args, **kwargs):
            name = os.path.basename(os.fsdecode(path))         # the ingest unlinks by name in the spool (dir_fd)
            if name.endswith(".pdu"):
                events.append("unlink " + name)
            return REAL_UNLINK(path, *args, **kwargs)
        unlinks = mock.patch("os.unlink", logged_unlink)
        unlinks.start()
        self.addCleanup(unlinks.stop)

    def pdu(self, name, hexadecimal=HELLO):
        path = self.spool / (name + ".pdu")
        path.write_text(hexadecimal + "\n")
        return path

    def messages(self):
        return self.reopen_count("messages", "messages.sqlite")

    def notify(self):
        return self.store.notify_pending(str(self.hints))

    def hint_count(self):
        try:
            return self.hints.read_text().count("+FLIPSMS: received")
        except FileNotFoundError:
            return 0

    def test_files_go_only_after_the_barrier(self):
        paths = [self.pdu("a"), self.pdu("b", UNICODE)]
        self.events.clear()
        self.assertEqual(self.store.ingest(), message_store.IngestSummary(messages=2, consumed=2, unread=0))
        self.assertFalse(any(path.exists() for path in paths))
        first_unlink = min(i for i, event in enumerate(self.events) if event.startswith("unlink"))
        self.assertIn("barrier", self.events[:first_unlink])
        self.assertEqual(self.events[first_unlink - 1], "barrier")          # the confirmation right before cleanup

    def test_uncertain_ingest_keeps_every_file_and_a_retry_gives_one_message_and_one_notice(self):
        path = self.pdu("a")
        self.faults.fail(2)                                                 # the sync after the ingest's COMMIT
        with self.assertRaises(CommitUncertain):
            self.store.ingest()
        self.assertTrue(path.exists())
        self.assertNotIn("unlink a.pdu", self.events)
        self.assertEqual(self.messages(), 1)                                # committed, not yet confirmed
        self.assertEqual(self.store.ingest(), message_store.IngestSummary(0, 1, 0))   # deduplicated: nothing new
        self.assertFalse(path.exists())
        self.assertEqual(self.messages(), 1)
        self.assertTrue(self.notify())
        self.assertFalse(self.notify())
        self.assertEqual(self.hint_count(), 1)

    def test_deduplicated_file_waits_for_a_barrier_of_its_own(self):
        """The earlier commit was uncertain and the next ingest inserts nothing; its own barrier
        confirms the earlier commit before the file goes, and a failure of that barrier keeps the file."""
        path = self.pdu("a")
        self.faults.fail(2)
        with self.assertRaises(CommitUncertain):
            self.store.ingest()
        self.faults.fail(1)                                                 # the dedup ingest's own barrier
        with self.assertRaises(CommitUncertain):
            self.store.ingest()
        self.assertTrue(path.exists())
        syncs = self.faults.calls
        self.events.clear()
        self.assertEqual(self.store.ingest(), message_store.IngestSummary(0, 1, 0))
        # nothing new written: the barrier, the removal, then the removal ledger's clear (one commit, two syncs)
        self.assertEqual(self.faults.calls, syncs + 3)
        self.assertEqual(self.events, ["barrier", "unlink a.pdu", "barrier", "barrier"])
        self.assertEqual(self.messages(), 1)
        self.notify()
        self.assertEqual(self.hint_count(), 1)

    def test_rolled_back_uncertain_ingest_is_ingested_again_exactly_once(self):
        """The power cut case: the uncertain commit did not survive. The files were kept, so the next ingest records
        the message again, once, with one notice."""
        snapshot = sqlite3.connect(self.work / "before.sqlite")
        with contextlib.closing(sqlite3.connect(self.root / "messages.sqlite")) as source:
            source.backup(snapshot)
        path = self.pdu("a")
        self.faults.fail(2)
        with self.assertRaises(CommitUncertain):
            self.store.ingest()
        self.store.close()
        with contextlib.closing(sqlite3.connect(self.root / "messages.sqlite")) as target:
            snapshot.backup(target)                                         # as a power cut would leave it
        snapshot.close()
        self.store = message_store.MessageStore(self.root)
        self.addCleanup(self.store.close)
        self.assertEqual(self.messages(), 0)
        self.assertEqual(self.store.ingest().messages, 1)
        self.assertFalse(path.exists())
        self.assertEqual(self.store.ingest(), message_store.IngestSummary(0, 0, 0))
        self.assertEqual(self.messages(), 1)
        self.notify(); self.notify()
        self.assertEqual(self.hint_count(), 1)

    def test_failure_before_commit_keeps_the_files_and_no_rows(self):
        path = self.pdu("a")
        self.faults.fail(1)                                                 # the sync before COMMIT
        with self.assertRaises(sqlite3.OperationalError) as caught:
            self.store.ingest()
        self.assertNotIsInstance(caught.exception, CommitUncertain)
        self.assertTrue(path.exists())
        self.assertEqual(self.messages(), 0)
        self.assertEqual(self.store.ingest().messages, 1)
        self.assertEqual(self.messages(), 1)

    def test_uncertain_notice_drain_never_loses_the_notice(self):
        """The hint is appended before the outbox row's deletion commits: an unconfirmed deletion can at worst bring
        one more hint (harmless to the UI's message-ID guard), never none."""
        self.pdu("a")
        self.store.ingest()
        self.faults.fail(2)
        with self.assertRaises(CommitUncertain):
            self.notify()
        self.assertEqual(self.hint_count(), 1)

    def test_attachment_files_wait_for_a_confirmed_delete(self):
        self.pdu("a")
        self.assertEqual(self.store.ingest().messages, 1)
        identifier = spool_message(self.store, "a.pdu")
        attachments = self.root / "mms" / identifier
        attachments.mkdir(parents=True)
        (attachments / "part-00.jpg").write_bytes(b"x")
        self.faults.fail(2)
        with self.assertRaises(CommitUncertain):
            self.store.delete(identifier)
        self.assertTrue(attachments.exists())                               # the delete may still roll back
        self.faults.fail(1)
        self.store.sweep()                                                  # its barrier fails: still kept
        self.assertTrue(attachments.exists())
        self.store.sweep()
        self.assertFalse(attachments.exists())
        self.assertEqual(self.messages(), 0)


NATIVE = """
import json, os, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[2]]
import sqlite3, sqlite_durable, message_store
root, scenario = Path(sys.argv[3]).resolve(), sys.argv[4]
log = {}

def fault(mode, name):
    # native-review/fault.c: SQLite's syncs of root/NAME (a database, or its -journal) fail: all, or once
    if mode == "off":
        os.environ["SQLITE_AUDIT_FAULT"] = "off"
        return
    journal = name.endswith("-journal")
    os.environ["SQLITE_AUDIT_DB"] = str((root / name[:len(name) - 8 * journal]).resolve())
    os.environ["SQLITE_AUDIT_FAULT"] = ("journal-" if journal else "db-") + mode

def attempt(key, action):
    try:
        log[key] = ["ok", action()]
    except sqlite_durable.CommitUncertain as error:
        log[key] = ["uncertain", str(error)]
    except sqlite3.Error as error:
        log[key] = ["error", str(error)]

def rows():
    with sqlite3.connect(root / "t.sqlite") as fresh:
        return [r[0] for r in fresh.execute("SELECT x FROM t ORDER BY x")]

if scenario == "barrier":
    db = sqlite_durable.connect(root / "t.sqlite")
    db.executescript("CREATE TABLE t(x)")
    with db:
        db.execute("INSERT INTO t VALUES(0)")
    fault("all", "t.sqlite")                                    # what COMMIT wrote cannot be confirmed now
    attempt("barrier", db.barrier)
    log["poisoned"] = bool(db.poisoned)
    fault("off", "")
    attempt("barrier after", db.barrier)
elif scenario == "ingest":
    store = message_store.MessageStore(root)
    (root / "messages").mkdir()
    pdu = root / "messages" / "a.pdu"
    pdu.write_text(sys.argv[5])
    fault("all", "messages.sqlite")
    attempt("ingest", lambda: store.ingest().messages)
    log["poisoned"] = bool(store.db.poisoned)
    attempt("again", lambda: store.ingest().messages)
    attempt("barrier", store.db.barrier)
    log["kept"] = pdu.exists()
    fault("off", "")
    attempt("same connection", lambda: store.ingest().messages)
    log["kept after"] = pdu.exists()
    store.db.close()
    store = message_store.MessageStore(root)                    # the next run
    attempt("reopened", lambda: store.ingest().messages)
    log["gone"] = not pdu.exists()
    log["messages"] = store.db.execute("SELECT count(*) FROM messages").fetchone()[0]
else:
    db = sqlite_durable.connect(root / "t.sqlite")
    db.executescript("CREATE TABLE t(x)")
    with db:
        db.execute("INSERT INTO t VALUES(0)")
    mode, name = scenario.split(":") if ":" in scenario else ("off", "")
    fault(mode, name)
    def write():
        with db:
            db.execute("INSERT INTO t VALUES(1)")
    attempt("commit", write)
    log["poisoned"] = bool(db.poisoned)
    attempt("barrier", db.barrier)
    attempt("select", lambda: db.execute("SELECT count(*) FROM t").fetchone()[0])
    fault("off", "")
    attempt("barrier after", db.barrier)
    db.close()
    reopened = sqlite_durable.connect(root / "t.sqlite")         # SQLite's hot-journal recovery, then the probe read
    attempt("reopened barrier", reopened.barrier)
    log["rows"] = rows()
print(json.dumps(log))
"""


class NativeFaults(Base):
    """SQLite's own syncs of the database and its journal fail (LD_PRELOAD: native-review/fault.c, the reviewer's
    canonical interposer, built here from source): a failed COMMIT is uncertain and poisons the connection; its
    barrier never settles it; a fresh open recovers and is trusted."""

    @classmethod
    def setUpClass(cls):
        import platform
        cls.build = tempfile.TemporaryDirectory(prefix="flip-fault-sync-")
        if os.environ.get("FLIP_FAULT_SHIM"):              # built elsewhere (the phone has no compiler)
            cls.shim = Path(os.environ["FLIP_FAULT_SHIM"]).resolve()
            return
        compiler = "arm-linux-gnueabihf-gcc" if platform.machine().startswith("arm") else "cc"
        cls.shim = Path(cls.build.name) / "fault.so"
        # without its write trace (not used here; on armhf, time64 headers rename pwrite to pwrite64: a clash)
        subprocess.run([compiler, "-shared", "-fPIC", "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-DSQLITE_AUDIT_NO_WRITE_TRACE", str(Path(__file__).parent / "native-review/fault.c"), "-ldl",
                        "-o", str(cls.shim)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def scenario(self, name, *extra):
        script = self.work / "native.py"
        script.write_text(NATIVE)
        root = self.work / name.replace(":", "-").replace(".", "-")
        root.mkdir()
        result = subprocess.run([sys.executable, "-I", str(script), str(DURABLE), str(LIB), str(root), name, *extra],
                                env=dict(os.environ, LD_PRELOAD=str(self.shim)), capture_output=True, text=True,
                                timeout=300)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout.splitlines()[-1])

    def test_healthy_control(self):
        log = self.scenario("off")
        self.assertEqual([log[k][0] for k in ("commit", "barrier", "select", "barrier after", "reopened barrier")],
                         ["ok"] * 5)
        self.assertFalse(log["poisoned"])
        self.assertEqual(log["rows"], [0, 1])

    def test_failed_database_or_journal_sync_poisons_and_a_fresh_open_recovers(self):
        for case in ("all:t.sqlite", "once:t.sqlite", "all:t.sqlite-journal", "once:t.sqlite-journal"):
            with self.subTest(fault=case):
                log = self.scenario(case)
                self.assertEqual(log["commit"][0], "uncertain")
                self.assertTrue(log["poisoned"])
                for key in ("barrier", "select", "barrier after"):               # never settles on this connection
                    self.assertEqual(log[key][0], "uncertain", key)
                self.assertEqual(log["reopened barrier"][0], "ok")
                self.assertEqual(log["rows"], [0])                                # the old rows, recovered

    def test_barrier_syncs_the_database_file_too(self):
        log = self.scenario("barrier")
        self.assertEqual(log["barrier"][0], "uncertain")
        self.assertFalse(log["poisoned"])                                         # COMMIT itself had succeeded
        self.assertEqual(log["barrier after"][0], "ok")

    def test_a_command_after_a_poisoned_catch_up_does_not_run(self):
        """flip-sms delete: its ingest's COMMIT fails inside SQLite, so the store must be opened again; the delete is
        not attempted on that connection (a plain failure, exit 1, not "unconfirmed"), and the spool stays."""
        store = message_store.MessageStore(self.root)
        spool = self.root / "messages"
        spool.mkdir()
        (spool / "a.pdu").write_text(HELLO)
        self.assertEqual(store.ingest().messages, 1)
        identifier = spool_message(store, "a.pdu")
        store.close()
        (spool / "b.pdu").write_text(UNICODE)
        result = subprocess.run([sys.executable, "-B", str(SBIN / "flip-sms"), "delete", identifier],
                                env=dict(os.environ, LD_PRELOAD=str(self.shim), SQLITE_AUDIT_FAULT="db-all",
                                         SQLITE_AUDIT_DB=str((self.root / "messages.sqlite").resolve()),
                                         FLIP_SMS_STORE=str(self.root)),
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue((spool / "b.pdu").exists())
        with contextlib.closing(sqlite3.connect(self.root / "messages.sqlite")) as fresh:
            self.assertEqual(fresh.execute("SELECT count(*) FROM messages WHERE id=?", (identifier,)).fetchone()[0], 1)

    def test_ingest_keeps_the_spool_until_a_fresh_store_records_it(self):
        log = self.scenario("ingest", HELLO)
        self.assertEqual(log["ingest"][0], "uncertain")
        self.assertTrue(log["poisoned"])
        for key in ("again", "barrier", "same connection"):
            self.assertEqual(log[key][0], "uncertain", key)
        self.assertTrue(log["kept"] and log["kept after"])
        self.assertEqual(log["reopened"], ["ok", 1])
        self.assertTrue(log["gone"])
        self.assertEqual(log["messages"], 1)


WRITER = """
import os, stat, sys, errno, time
sys.path.insert(0, sys.argv[1])
import sqlite_durable
root, count, fail = os.stat(sys.argv[2]), int(sys.argv[3]), sys.argv[4] == "fail"
real, syncs = os.fsync, [0]
def fsync(fd):
    if os.path.samestat(os.fstat(fd), root):
        syncs[0] += 1
        if fail and syncs[0] % 2 == 0:
            raise OSError(errno.EIO, "injected")
    return real(fd)
os.fsync = fsync
db = sqlite_durable.connect(os.path.join(sys.argv[2], "t.sqlite"), timeout=30)
outcomes = {"ok": 0, "uncertain": 0}
for n in range(count):
    try:
        with db:
            db.execute("INSERT INTO t VALUES(?, ?)", (sys.argv[5], n))
        outcomes["ok"] += 1
    except sqlite_durable.CommitUncertain:
        outcomes["uncertain"] += 1
print(outcomes["ok"], outcomes["uncertain"], syncs[0])
"""


class Concurrency(Base):
    """(e) Two processes writing the same store: each commit lands, each with its own two barriers."""

    def test_two_writers(self):
        db = self.connect()
        db.executescript("CREATE TABLE t(writer, n)")
        script = self.work / "writer.py"
        script.write_text(WRITER)
        count = 40
        runs = [subprocess.Popen([sys.executable, "-I", str(script), str(DURABLE), str(self.root), str(count), mode,
                                  name], stdout=subprocess.PIPE, text=True)
                for name, mode in (("a", "ok"), ("b", "fail"))]
        results = [run.communicate(timeout=300)[0].split() for run in runs]
        self.assertEqual([run.returncode for run in runs], [0, 0])
        (ok_a, uncertain_a, syncs_a), (ok_b, uncertain_b, syncs_b) = [[int(x) for x in r] for r in results]
        self.assertEqual((ok_a, uncertain_a, syncs_a), (count, 0, 2 * count))
        self.assertEqual((ok_b, uncertain_b, syncs_b), (0, count, 2 * count))   # every commit uncertain, never lost
        with contextlib.closing(sqlite3.connect(self.root / "t.sqlite")) as fresh:
            rows = dict(fresh.execute("SELECT writer, count(*) FROM t GROUP BY writer").fetchall())
        self.assertEqual(rows, {"a": count, "b": count})


class SiteFaults:
    """A sitecustomize for child processes: once FLIP_TEST_ARM exists, directory syncs of FLIP_TEST_ROOT fail as
    FLIP_TEST_FAULT says ("pre": the first one, a failure before COMMIT; "post": every one after the first)."""
    SOURCE = """
import errno, os, stat
_root, _mode, _arm = (os.environ.get(k) for k in ("FLIP_TEST_ROOT", "FLIP_TEST_FAULT", "FLIP_TEST_ARM"))
if _root and _mode:
    _real, _seen = os.fsync, [0]
    def _fsync(fd):
        info = os.fstat(fd)
        if stat.S_ISDIR(info.st_mode) and os.path.samestat(info, os.stat(_root)) and os.path.exists(_arm):
            _seen[0] += 1
            if (_mode == "pre" and _seen[0] == 1) or (_mode == "post" and _seen[0] >= 2):
                raise OSError(errno.EIO, "injected directory sync failure")
        return _real(fd)
    os.fsync = _fsync
"""

    @staticmethod
    def environment(work, root, mode):
        site = work / "site"
        site.mkdir(exist_ok=True)
        (site / "sitecustomize.py").write_text(SiteFaults.SOURCE)
        return dict(os.environ, PYTHONPATH=str(site), FLIP_TEST_ROOT=str(root), FLIP_TEST_FAULT=mode,
                    FLIP_TEST_ARM=str(work / "armed"), FLIP_SMS_STORE=str(root), FLIP_REGION="US")


class MessageCli(Base):
    """flip-message: storage outcomes after a send, and uncertain mutations (exit 3), through the real CLI."""

    def setUp(self):
        super().setUp()
        message_store.MessageStore(self.root).close()
        self.stubs = self.work / "bin"
        self.stubs.mkdir()

    def stub(self, name, code=0):
        """A child sender that 'sends', then arms the storage fault, then exits CODE."""
        path = self.stubs / name
        path.write_text("#!/usr/bin/python3\nimport os,pathlib,sys\n"
                        "pathlib.Path(os.environ['FLIP_TEST_ARM']).touch()\n"
                        "open(os.environ['FLIP_TEST_SENT'],'a').write(' '.join(sys.argv[1:])+'\\n')\n"
                        f"sys.exit({code})\n")
        path.chmod(0o755)

    def run_cli(self, mode, *args, arm=False):
        env = SiteFaults.environment(self.work, self.root, mode)
        env["PATH"] = f"{self.stubs}:{env['PATH']}"
        env["FLIP_TEST_SENT"] = str(self.work / "sent")
        if arm:
            (self.work / "armed").touch()
        else:
            (self.work / "armed").unlink(missing_ok=True)
        result = subprocess.run([sys.executable, "-B", str(SBIN / "flip-message"), *args], env=env,
                                capture_output=True, text=True, timeout=120)
        return result.returncode, result.stdout

    def draft(self):
        with contextlib.closing(sqlite3.connect(self.root / "messages.sqlite")) as db:
            return db.execute("SELECT body FROM message_drafts WHERE key='new'").fetchone()

    def test_a_send_the_network_took_is_sent_whatever_the_draft_cleanup_does(self):
        self.stub("flip-sms")
        for mode in ("pre", "post"):
            with self.subTest(fault=mode):
                (self.work / "sent").unlink(missing_ok=True)
                code, out = self.run_cli(mode, "send", "new", "+12125550100", "Hello")
                self.assertEqual((code, out), (0, "SENT\n"))
                self.assertEqual(len((self.work / "sent").read_text().splitlines()), 1)     # once
        self.assertEqual(self.run_cli("", "send", "new", "+12125550100", "Hello")[0], 0)
        self.assertIsNone(self.draft())                                       # unfaulted: the draft goes

    def test_uncertain_mutations_exit_3_and_plain_failures_exit_1(self):
        cases = [("draft-save", "new", "+12125550100", "Draft"), ("draft-clear", "new"), ("read-all",)]
        for args in cases:
            for mode, expected in (("post", 3), ("pre", 1)):
                with self.subTest(command=args[0], fault=mode):
                    if args[0] != "draft-save":
                        self.run_cli("", "draft-save", "new", "+12125550100", "Draft")
                        self.add_unread()
                    self.assertEqual(self.run_cli(mode, *args, arm=True)[0], expected)

    def add_unread(self):
        store = message_store.MessageStore(self.root)
        try:
            with store.db:
                store.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                                 (os.urandom(16).hex(), "incoming", "+12125550100", time.time(), "hi", "Unread",
                                  "message"))
        finally:
            store.close()

    def test_uncertain_thread_delete_is_unconfirmed(self):
        self.add_unread()
        lines = self.run_cli("", "threads-ui")[1].splitlines()
        thread, arrived = lines[0].split("\t")[:2]
        code, out = self.run_cli("post", "delete-thread", "--revision", "1", thread, arrived, arm=True)
        self.assertEqual((code, out), (3, "UNCONFIRMED\n"))
        code, out = self.run_cli("", "delete-thread", "--revision", "2", thread, arrived)
        self.assertEqual(code, 0)                                         # deleted (or already, confirmed now)


class SmsSend(Base):
    """flip-sms send: the modem's answer decides; a storage failure after an acknowledged part never makes it
    Failed (Resend-eligible) or "not sent", and nothing goes twice."""

    def setUp(self):
        super().setUp()
        self.sms = load(SBIN / "flip-sms", "flip_sms_durable")
        env = mock.patch.dict(os.environ, FLIP_SMS_STORE=str(self.root), FLIP_MODEM_SOCK=str(self.work / "modem"))
        env.start()
        self.addCleanup(env.stop)
        self.commands, self.replies, self.arm_on_submit = [], {}, None
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(str(self.work / "modem"))
        self.server.listen(8)
        self.addCleanup(self.server.close)
        threading.Thread(target=self.modem, daemon=True).start()

    def modem(self):
        while True:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return
            with connection:
                data = b""
                while chunk := connection.recv(65536):
                    data += chunk
                command = data.decode().strip()
                self.commands.append(command)
                kind = "submit" if command.startswith("AT+CMGS=") else "mode"
                reply = self.replies.get(kind, "OK\n")
                if callable(reply):
                    reply = reply()
                if kind == "submit" and self.arm_on_submit:
                    self.arm_on_submit()
                connection.sendall(reply.encode() if isinstance(reply, str) else reply)

    def run_main(self, *args):
        stderr = io.StringIO()
        with mock.patch.object(sys, "argv", ["flip-sms", *args]), contextlib.redirect_stderr(stderr), \
                contextlib.redirect_stdout(io.StringIO()):
            try:
                runpy.run_path(str(SBIN / "flip-sms"), run_name="__main__")
                return 0
            except SystemExit as done:
                return done.code

    def rows(self):
        with contextlib.closing(sqlite3.connect(self.root / "messages.sqlite")) as db:
            return db.execute("SELECT id, status FROM messages WHERE direction='outgoing'").fetchall()

    def submits(self):
        return sum(command.startswith("AT+CMGS=") for command in self.commands)

    def resend_refused(self, identifier):
        before = len(self.commands)
        self.assertEqual(self.run_main("resend", identifier), 1)
        self.assertEqual(len(self.commands), before)                       # never reached the modem

    def test_storage_failure_after_the_acknowledgement(self):
        for mode, fail in (("plain", lambda: self.faults.fail(1)), ("uncertain", lambda: self.faults.fail(2))):
            with self.subTest(storage=mode):
                self.commands.clear()
                self.replies = {"submit": "+CMGS: 41\nOK\n"}
                self.arm_on_submit = fail
                self.assertEqual(self.run_main("send", "+12125550100", "Hello " + mode), 3)
                self.arm_on_submit = None
                self.assertEqual(self.submits(), 1)
                identifier, status = self.rows()[-1]
                self.assertNotEqual(status, "Failed")
                self.resend_refused(identifier)

    def test_multipart_storage_failure_keeps_sending_once_each(self):
        self.replies = {"submit": "+CMGS: 7\nOK\n"}
        self.arm_on_submit = lambda: (self.faults.fail(2), setattr(self, "arm_on_submit", None))
        self.assertEqual(self.run_main("send", "+12125550100", "A" * 161), 3)
        self.assertEqual(self.submits(), 2)
        identifier, status = self.rows()[-1]
        self.assertNotIn(status, ("Failed",))
        self.resend_refused(identifier)

    def test_modem_answers(self):
        uncertain = {"empty": "", "no final OK": "+CMGS: 5\n", "bare ERROR after the submit": "ERROR\n",
                     "oversize": lambda: "x" * (1024 * 1024 + 10)}
        for name, reply in uncertain.items():
            with self.subTest(reply=name):
                self.replies = {"submit": reply}
                self.assertEqual(self.run_main("send", "+12125550100", name), 3)
                identifier, status = self.rows()[-1]
                self.assertEqual(status, "Unconfirmed")
                self.resend_refused(identifier)
        certain = {"+CMS ERROR 500": {"submit": "+CMS ERROR: 500\n"}, "ERROR before the submit": {"mode": "ERROR\n"}}
        for name, replies in certain.items():
            with self.subTest(reply=name):
                self.replies = replies
                self.assertEqual(self.run_main("send", "+12125550100", name), 1)
                identifier, status = self.rows()[-1]
                self.assertEqual(status, "Failed")
        self.server.close()
        os.unlink(self.work / "modem")                                    # nobody listening: never reached it
        self.assertEqual(self.run_main("send", "+12125550100", "unreachable"), 1)
        self.assertEqual(self.rows()[-1][1], "Failed")

    def test_record_before_the_modem_uncertain_is_not_sent(self):
        message_store.MessageStore(self.root).close()
        self.faults.fail(2)
        self.assertEqual(self.run_main("send", "+12125550100", "never"), 1)
        self.assertEqual(self.submits(), 0)

    def test_uncertain_delete_is_unconfirmed(self):
        store = message_store.MessageStore(self.root)
        self.spool = self.root / "messages"
        self.spool.mkdir()
        (self.spool / "a.pdu").write_text(HELLO)
        (self.spool / "b.pdu").write_text(UNICODE)
        self.assertEqual(store.ingest().messages, 2)
        first, second = spool_message(store, "a.pdu"), spool_message(store, "b.pdu")
        store.close()
        self.faults.fail(2)
        self.assertEqual(self.run_main("delete", first), 3)
        self.faults.fail(1)
        self.assertEqual(self.run_main("delete", second), 1)            # plain failure: nothing changed
        self.assertEqual([row[0] for row in sqlite3.connect(self.root / "messages.sqlite").execute(
            "SELECT id FROM messages")], [second])


class CallHistory(Base):
    def setUp(self):
        super().setUp()
        self.journal = self.work / "events"
        self.journal.write_text(f"{int(time.time())} +FLIPCALL: 4,1,1,\"+12125550100\"\n"
                                f"{int(time.time())} +FLIPCALL: idle\n")
        journal = str(self.journal)
        base = call_store.CallStore
        base(self.root, boot="boot").close()                               # the schema exists, as on the phone

        class Store(base):
            def __init__(store, root=None, boot=None, wait=15):
                base.__init__(store, self.root, boot="boot", wait=wait)

            def sync(store, path=journal):
                return base.sync(store, path)
        patcher = mock.patch.object(call_store, "CallStore", Store)
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_log(self, *args):
        with mock.patch.object(sys, "argv", ["flip-call-log", *args]), contextlib.redirect_stderr(io.StringIO()), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                runpy.run_path(str(SBIN / "flip-call-log"), run_name="__main__")
                return 0, out.getvalue()
            except SystemExit as done:
                return done.code, out.getvalue()

    def test_call_log_outcomes(self):
        self.faults.fail(2)                                                # the first sync's record: uncertain
        code, out = self.run_log("list-ui")
        self.assertEqual(code, 0)                                          # listed anyway
        self.assertEqual(len(out.splitlines()), 1)
        identifier = out.split("\t")[0]
        self.faults.fail(4)                     # every command first syncs the journal (its 2 syncs); then the delete
        self.assertEqual(self.run_log("delete", identifier)[0], 3)
        self.assertEqual(self.run_log("delete", identifier)[0], 1)         # gone: it was committed
        self.faults.fail(1)
        self.assertEqual(self.run_log("seen")[0], 1)                       # the sync failed before COMMIT: not run

    def test_call_audio_survives_history_failures(self):
        """flip-call-event: routing first; a failed, uncertain or broken history write never raises through."""
        with mock.patch.object(sys, "path", [str(LIB), *sys.path]):
            main = runpy.run_path(str(SBIN / "flip-call-event"))["main"]
        trace = []
        main.__globals__.update(apply_audio=lambda: trace.append("audio"))
        for name, fault in (("plain", lambda: self.faults.fail(1)), ("uncertain", lambda: self.faults.fail(2)),
                            ("broken", None)):
            with self.subTest(history=name):
                trace.clear()
                self.journal.write_text(f"{int(time.time())} +FLIPCALL: 4,1,1,\"+1212555{len(name):04d}\"\n")
                (self.root / "calls.sqlite").unlink(missing_ok=True)
                if fault:
                    fault()
                    main.__globals__["CallStore"] = call_store.CallStore
                else:
                    main.__globals__["CallStore"] = mock.Mock(side_effect=ValueError("broken store"))
                stderr = io.StringIO()
                with mock.patch.object(sys, "argv", ["flip-call-event"]), contextlib.redirect_stderr(stderr):
                    try:
                        main()
                    except Exception as error:                                 # noqa: BLE001
                        self.fail(f"the history failure raised through: {error!r}")
                self.assertEqual(trace, ["audio"])
                self.assertIn("call history event", stderr.getvalue())


def send_conf(status=128):
    out = mms_pdu.header("message_type", bytes([0x80 | mms_pdu.SEND_CONF]))
    out += mms_pdu.header("transaction_id", mms_pdu.text("T1")) + mms_pdu.header("mms_version", mms_pdu.version("1.2"))
    out += mms_pdu.header("response_status", bytes([status])) + mms_pdu.header("message_id", mms_pdu.text("m-1"))
    return out


class Mms(Base):
    """The MMS store through the same helper; downloads and submissions keep their outcome when storage fails."""

    def setUp(self):
        super().setUp()
        test_mms = load(MMS / "test_mms.py", "test_mms_durable")
        test_mms.make_db(self.root)
        self.fixtures = test_mms
        self.store = mms_store.MmsStore(self.root)
        self.addCleanup(self.store.db.close)
        self.cfg = dict(maxMessageSize="300000", mmsc="http://mmsc.example.test/mms")
        self.network = []

    def http(self, ctx, cfg, method, url, body=None, max_bytes=None):
        self.network.append(method)
        return self.fixtures.retrieve_conf() if method == "GET" else send_conf()

    def count(self, sql):
        with contextlib.closing(sqlite3.connect(self.root / "messages.sqlite")) as db:
            return db.execute(sql).fetchone()[0]

    def test_store_routes_run_the_barriers(self):
        self.assertEqual(self.counted(lambda: self.store.set_state("m1", "notified")), 0)   # no mms row: no change
        mid = self.counted(lambda: mms_store.send(self.store, ["+12125550100"], "hi", [], {}, self.cfg, self.http))
        self.assertEqual(mid, 4)                                            # create, then finish: two commits

    def test_uncertain_download_keeps_the_pdu_tells_nobody_and_is_stored_once(self):
        self.faults.fail(2)                                                 # store_retrieved's sync after COMMIT
        with self.assertRaises(CommitUncertain):
            mms_store.download(self.store, "m1", {}, self.cfg, self.http)
        self.assertEqual(self.network, ["GET"])                             # the MMSC was not told
        self.assertTrue((self.root / "mms" / "m1" / "retrieve.pdu").exists())
        self.store.db.execute("DELETE FROM mms WHERE message='m1'")         # as a power cut rolling it back
        self.store.db.execute("UPDATE messages SET status='New' WHERE id='m1'")
        self.store.db.commit()
        body = mms_store.download(self.store, "m1", {}, self.cfg, self.http)
        self.assertIn("héllo", body)
        self.assertEqual(self.network, ["GET", "POST"])                     # never fetched twice; told once
        self.assertEqual(self.count("SELECT count(*) FROM messages"), 1)
        self.assertEqual(self.count("SELECT count(*) FROM mms"), 1)
        self.assertEqual(self.count("SELECT state FROM mms"), "acknowledged")

    def flip_mms(self, *args, http=None):
        cli = load(MMS / "flip-mms", "flip_mms_durable")
        cli.carrier_config = lambda: self.cfg
        cli.with_bearer = lambda run: run({})
        with mock.patch.object(cli.mms_store, "MmsStore", functools.partial(mms_store.MmsStore, self.root)), \
                mock.patch.object(cli.mms_net, "exchange", http or self.http), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            code = cli.main(list(args))
        return code, json.loads(out.getvalue())

    def test_accepted_submission_is_never_failed_or_resent(self):
        for mode, fail in (("plain", 1), ("uncertain", 2)):
            with self.subTest(storage=mode):
                self.network.clear()

                def http(ctx, cfg, method, url, body=None, max_bytes=None):
                    self.network.append(method)
                    self.faults.fail(fail)                                  # right after the MMSC's answer
                    return send_conf()
                code, out = self.flip_mms("send", "+12125550100", "--text", "hi " + mode, http=http)
                self.assertEqual((code, out.get("status")), (3, "Unknown"))
                self.assertEqual(self.network, ["POST"])
                mid = self.count(f"SELECT id FROM messages WHERE body='hi {mode}'")
                self.assertNotEqual(self.count(f"SELECT status FROM messages WHERE id='{mid}'"), "Failed")
                code, out = self.flip_mms("resend", mid)
                self.assertEqual(code, 1)
                self.assertEqual(self.network, ["POST"])                    # never twice

    def test_download_exit_status(self):
        self.faults.fail(2)
        self.assertEqual(self.flip_mms("download", "m1")[0], 3)
        self.assertEqual(self.network, ["GET"])

    def open_failing(self, error, *args):
        """flip-mms with its store's open raising ERROR: the exit status and its JSON (never a traceback)."""
        def opening(*_args, **_kwargs):
            raise error
        cli = load(MMS / "flip-mms", "flip_mms_open")
        cli.carrier_config = lambda: self.cfg
        cli.with_bearer = lambda run: run({})
        with mock.patch.object(cli.mms_store, "MmsStore", opening), \
                mock.patch.object(cli.mms_net, "exchange", self.http), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            code = cli.main(list(args))
        self.assertEqual(err.getvalue(), "")                                  # no traceback
        return code, json.loads(out.getvalue())

    def test_a_store_that_cannot_open_is_a_plain_failure_without_its_path(self):
        private = str(self.root / "messages.sqlite")
        for error in (sqlite3.OperationalError("disk I/O error"),
                      PermissionError(errno.EACCES, "Permission denied", private)):
            with self.subTest(error=type(error).__name__):
                code, out = self.open_failing(error, "describe", "m1")
                self.assertEqual(code, 1)
                self.assertNotIn("status", out)
                self.assertNotIn(private, out["error"])                       # what failed, not where
        self.assertEqual(self.network, [])

    def test_an_unconfirmed_open_is_unconfirmed_on_a_read_and_not_sent_on_a_send(self):
        error = CommitUncertain("store not confirmed: directory sync failed (Input/output error)")
        self.assertEqual(self.open_failing(error, "describe", "m1"), (3, {"error": str(error), "status": "Unconfirmed"}))
        code, out = self.open_failing(error, "send", "+12125550100", "--text", "hi")
        self.assertEqual(code, 1)
        self.assertTrue(out["error"].startswith("not sent"))
        self.assertEqual(self.network, [])                                    # before any transport


if __name__ == "__main__":
    unittest.main()

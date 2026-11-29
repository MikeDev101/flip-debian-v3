"""Rows a dead sender left "Sending" (proposal: PROPOSAL.md here). Runs against a tree:
    FLIP_TREE=/path/to/tree python3 -I -B test_stale_sending.py      (default: this checkout)
Real store, real SQLite; a sender is simulated by holding its lock (flock on another open file description). The SMS
lock's path is injected by patching MessageStore.MODEM_LOCK (tests only: production reads the literal path the senders
hold). The deployed lock is root's 0644, which the interface's user may open only read-only: modelled by a lock file
of mode 0444 (its owner may not open it for writing either)."""
import contextlib
import fcntl
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

TREE = Path(os.environ.get("FLIP_TREE") or Path(__file__).resolve().parents[4])
LIB = TREE / "build/rootfs-overlay/usr/local/lib/flip"
MMS = TREE / "tools/telephony/mms"
ATOMIC = TREE / "tools/platform/atomic-file"
sys.path[:0] = [str(LIB), str(MMS), str(ATOMIC)]
import flip_atomic
from native_test_support import component_environment
import message_store                                                    # noqa: E402
import mms_store                                                        # noqa: E402
import sqlite_durable                                                   # noqa: E402


def setUpModule():
    component = component_environment(flip_atomic, ATOMIC)
    component.__enter__()
    unittest.addModuleCleanup(component.__exit__, None, None, None)


class Stale(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix="flip-stale-")
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.modem_lock = self.root / "flip-modem.lock"
        self.modem_lock.touch(); os.chmod(self.modem_lock, 0o444)        # as root's 0644 is to the interface's user
        for patcher in (mock.patch.dict(os.environ, {"FLIP_SMS_STORE": str(self.root)}),
                        mock.patch.object(message_store.MessageStore, "MODEM_LOCK", str(self.modem_lock))):
            patcher.start(); self.addCleanup(patcher.stop)
        self.store = message_store.MessageStore(self.root)
        self.addCleanup(self.store.close)

    def row(self, ident, status, kind="message", direction="outgoing"):
        with self.store.db:
            self.store.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                                  (ident, direction, "+15550100123", 1.0, "body", status, kind))

    def status(self, ident):
        return self.store.db.execute("SELECT status FROM messages WHERE id=?", (ident,)).fetchone()[0]

    @contextlib.contextmanager
    def holding(self, path):
        with open(path, "r") as lock:                                       # a sender's flock (any open mode)
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def test_a_dead_senders_rows_become_unconfirmed(self):
        self.row("a" * 32, "Sending 0/2"); self.row("b" * 32, "Sending 1/2"); self.row("c" * 32, "Sending", kind="mms")
        (self.root / "mms-operation.lock").touch()
        self.assertEqual(self.store.settle_stale_sending(), 2)       # the flat MMS row has no mms half: left alone
        for ident in ("a" * 32, "b" * 32):
            self.assertEqual(self.status(ident), "Unconfirmed")
        self.assertEqual(self.status("c" * 32), "Sending")

    def test_a_live_sender_keeps_its_rows(self):
        self.row("a" * 32, "Sending 1/3"); self.row("c" * 32, "Sending", kind="mms")
        (self.root / "mms-operation.lock").touch()
        with self.holding(self.modem_lock), self.holding(self.root / "mms-operation.lock"):
            self.assertEqual(self.store.settle_stale_sending(), 0)
        self.assertEqual(self.status("a" * 32), "Sending 1/3")
        self.assertEqual(self.status("c" * 32), "Sending")

    def test_each_kind_follows_its_own_senders_lock(self):
        self.row("a" * 32, "Sending 0/1"); self.row("c" * 32, "Sending", kind="mms")
        (self.root / "mms-operation.lock").touch()
        with self.holding(self.root / "mms-operation.lock"):                  # an MMS transfer under way
            self.assertEqual(self.store.settle_stale_sending(), 1)
        self.assertEqual((self.status("a" * 32), self.status("c" * 32)), ("Unconfirmed", "Sending"))
        mms = self.mms_sending()
        self.assertEqual(self.store.settle_stale_sending(), 1)              # the real MMS row, lock free
        self.assertEqual(self.mms_pair(mms), ("Unknown", "ambiguous"))

    def test_the_sender_itself_settles_under_the_lock_it_holds(self):
        self.row("a" * 32, "Sending 0/1")
        with self.holding(self.modem_lock):
            self.assertEqual(self.store.settle_stale_sending(held=("message",)), 1)
        self.assertEqual(self.status("a" * 32), "Unconfirmed")

    def test_other_rows_are_untouched_and_settled_rows_are_never_resendable(self):
        for ident, status, direction in (("1" * 32, "Sent", "outgoing"), ("2" * 32, "Failed", "outgoing"),
                                         ("3" * 32, "Partially sent (1/2)", "outgoing"), ("4" * 32, "Unread", "incoming"),
                                         ("5" * 32, "Sending 0/1", "incoming")):
            self.row(ident, status, direction=direction)
        self.row("a" * 32, "Sending 0/1")
        self.assertEqual(self.store.settle_stale_sending(), 1)
        self.assertEqual([self.status(i * 32) for i in "12345"],
                         ["Sent", "Failed", "Partially sent (1/2)", "Unread", "Sending 0/1"])
        with self.assertRaises(ValueError):
            self.store.retry("a" * 32, 1)                                    # Unconfirmed: never resent
        self.assertEqual(self.store.settle_stale_sending(), 0)                # idempotent

    def test_an_unconfirmed_settle_says_so_and_the_command_goes_on(self):
        self.row("a" * 32, "Sending 0/1")
        real = sqlite_durable.sync_directory
        calls = []

        def failing(path):
            calls.append(path)
            if len(calls) == 2:                                               # the sync after COMMIT
                raise OSError(5, "Input/output error")
            return real(path)
        with mock.patch.object(sqlite_durable, "sync_directory", failing):
            self.assertIsNone(sqlite_durable.catch_up(self.store.db, self.store.settle_stale_sending, "Settling"))
        self.assertEqual(self.status("a" * 32), "Unconfirmed")               # committed, durability unconfirmed

    def test_a_missing_lock_settles_nothing(self):
        self.modem_lock.unlink()                                             # no sender has created it: none can be held
        self.row("a" * 32, "Sending 0/1")
        self.assertEqual(self.store.settle_stale_sending(), 0)
        self.assertEqual(self.status("a" * 32), "Sending 0/1")

    def test_a_linked_lock_is_not_followed(self):
        target = self.root / "elsewhere.lock"; target.touch()
        self.modem_lock.unlink(); self.modem_lock.symlink_to(target)
        self.row("a" * 32, "Sending 0/1")
        self.assertEqual(self.store.settle_stale_sending(), 0)
        self.assertEqual(self.status("a" * 32), "Sending 0/1")

    def test_flip_message_settles_a_dead_senders_row(self):
        self.row("a" * 32, "Sending 0/1")
        self.store.close()
        env = dict(os.environ, FLIP_SMS_STORE=str(self.root), PYTHONPATH=str(LIB))
        # the test injection: the lock path through the class attribute, as the unit tests patch it
        wrapper = ("import runpy, sys, message_store; message_store.MessageStore.MODEM_LOCK = sys.argv[1]; "
                   "sys.argv = [sys.argv[2], 'threads-ui']; runpy.run_path(sys.argv[0], run_name='__main__')")
        done = subprocess.run([sys.executable, "-B", "-c", wrapper, str(self.modem_lock),
                               str(TREE / "build/rootfs-overlay/usr/local/sbin/flip-message")],
                              env=env, capture_output=True, text=True, timeout=60)
        self.assertNotIn("Traceback", done.stderr, done.stderr)
        self.store = message_store.MessageStore(self.root)
        self.assertEqual(self.status("a" * 32), "Unconfirmed")


class StaleMms(Stale):
    """MMS rows as MmsStore itself creates them (create_outgoing: messages "Sending" + mms "sending"), settled into the
    pair mms_store.submit writes for an ambiguous submission (finish_outgoing "Unknown"/"ambiguous"), both or neither."""
    def setUp(self):
        super().setUp()
        (self.root / "mms-operation.lock").touch()

    def test_an_mms_left_sending_becomes_unknown_and_ambiguous_together(self):
        mms = self.mms_sending()
        self.assertEqual(self.store.settle_stale_sending(), 1)
        self.assertEqual(self.mms_pair(mms), ("Unknown", "ambiguous"))
        described = mms_store.MmsStore(self.root).describe(mms)
        self.assertEqual((described["status"], described["state"]), ("Unknown", "ambiguous"))
        with self.assertRaises(ValueError):
            mms_store.MmsStore(self.root).retry_outgoing(mms)               # never resent
        self.assertEqual(self.store.settle_stale_sending(), 0)

    def test_rows_whose_halves_disagree_are_left_as_they_are(self):
        sent = self.mms_sending()
        with self.store.db:
            self.store.db.execute("UPDATE mms SET state='sent' WHERE message=?", (sent,))
        orphan = self.mms_sending()
        with self.store.db:
            self.store.db.execute("DELETE FROM mms WHERE message=?", (orphan,))
        self.assertEqual(self.store.settle_stale_sending(), 0)
        self.assertEqual(self.status(sent), "Sending")
        self.assertEqual(self.status(orphan), "Sending")

    def test_no_mms_table_settles_no_mms(self):
        self.row("c" * 32, "Sending", kind="mms")                           # a flat row, MmsStore never ran
        self.assertEqual(self.store.settle_stale_sending(), 0)
        self.assertEqual(self.status("c" * 32), "Sending")

    def test_a_failure_between_the_two_halves_changes_neither(self):
        mms = self.mms_sending()
        real = self.store._settle_mms

        def half(*args):
            self.store.db.execute("UPDATE mms SET state='ambiguous' WHERE message=?", (mms,))
            raise sqlite3.OperationalError("disk I/O error")
        with mock.patch.object(self.store, "_settle_mms", half):
            with self.assertRaises(sqlite3.OperationalError):
                self.store.settle_stale_sending()
        self.assertEqual(self.mms_pair(mms), ("Sending", "sending"))       # rolled back: both as before
        self.assertIsNotNone(real)

    def test_a_poisoned_commit_leaves_both_halves_agreeing(self):
        mms = self.mms_sending()
        real = self.store._settle_mms

        def then_read_only(*args):
            settled = real(*args)                                           # both halves written, the journal exists
            os.chmod(self.root, 0o500)                                      # COMMIT cannot delete its journal
            self.addCleanup(os.chmod, self.root, 0o700)
            return settled
        with mock.patch.object(self.store, "_settle_mms", then_read_only):
            with self.assertRaises(sqlite_durable.CommitUncertain):
                self.store.settle_stale_sending()
        os.chmod(self.root, 0o700)
        self.assertTrue(self.store.db.poisoned)
        with self.assertRaises(sqlite_durable.CommitUncertain):
            self.store.settle_stale_sending()                               # a poisoned connection is never reused
        fresh = message_store.MessageStore(self.root)
        self.addCleanup(fresh.close)
        pair = tuple(fresh.db.execute("SELECT m.status, x.state FROM messages m JOIN mms x ON x.message=m.id WHERE m.id=?",
                                      (mms,)).fetchone())
        self.assertIn(pair, (("Sending", "sending"), ("Unknown", "ambiguous")))


class StaleMmsBatches(unittest.TestCase):
    """r3: the MMS settle walks its targets in keyset batches of at most MMS_BATCH ids, never a list of all of them.
    The Stale fixture without its tests (they already run in Stale and StaleMms)."""
    def setUp(self):
        Stale.setUp(self)
        (self.root / "mms-operation.lock").touch()
        mms = mms_store.MmsStore(self.root)
        self.targets, self.untouched = set(), {}
        for i in range(300):                                    # 300 stale MMS, every seventh one with disagreeing halves
            message = mms.create_outgoing(["+15550100123"], "m%d" % i, [])
            if i % 7 == 3:
                with self.store.db:
                    self.store.db.execute("UPDATE mms SET state='sent' WHERE message=?", (message,))
                self.untouched[message] = ("Sending", "sent")
            elif i % 7 == 5:
                with self.store.db:
                    self.store.db.execute("UPDATE messages SET status='Unknown' WHERE id=?", (message,))
                self.untouched[message] = ("Unknown", "sending")
            else:
                self.targets.add(message)

    def pairs(self):
        return {row[0]: (row[1], row[2]) for row in self.store.db.execute(
            "SELECT m.id, m.status, x.state FROM messages m JOIN mms x ON x.message=m.id")}

    def test_exactly_the_targets_settle_in_bounded_ascending_batches(self):
        seen, real = [], self.store._stale_mms_batch

        def spy(after):
            batch = real(after)
            seen.append(batch)
            return batch
        with mock.patch.object(self.store, "_stale_mms_batch", spy):
            self.assertEqual(self.store.settle_stale_sending(), len(self.targets))
        flat = [message for batch in seen for message in batch]
        self.assertTrue(all(len(batch) <= self.store.MMS_BATCH for batch in seen))
        self.assertEqual(self.store.MMS_BATCH, 64)
        self.assertGreater(len(seen), 3)                                    # the walk really paged
        self.assertEqual(flat, sorted(flat))                                # ascending
        self.assertEqual(len(flat), len(set(flat)))                         # none repeated
        self.assertEqual(set(flat), self.targets)                           # none skipped, nothing else
        pairs = self.pairs()
        for message in self.targets:
            self.assertEqual(pairs[message], ("Unknown", "ambiguous"))
        for message, pair in self.untouched.items():
            self.assertEqual(pairs[message], pair)

    def test_a_fault_in_a_later_batch_leaves_every_pair_pending(self):
        before, real, calls = self.pairs(), self.store._stale_mms_batch, []

        def fail_third(after):
            calls.append(after)
            if len(calls) == 3:
                raise sqlite3.OperationalError("disk I/O error")
            return real(after)
        with mock.patch.object(self.store, "_stale_mms_batch", fail_third):
            with self.assertRaises(sqlite3.OperationalError):
                self.store.settle_stale_sending()
        self.assertEqual(self.pairs(), before)                              # two written batches rolled back

    def test_a_row_changed_before_its_batch_rolls_everything_back(self):
        before, real, calls = self.pairs(), self.store._stale_mms_batch, []
        victim = sorted(self.targets)[-1]

        def stale_read(after):
            batch = real(after)
            calls.append(after)
            if victim in batch:                                             # its halves disagree after the read
                self.store.db.execute("UPDATE mms SET state='sent' WHERE message=?", (victim,))
                before[victim] = ("Sending", "sent")
            return batch
        with mock.patch.object(self.store, "_stale_mms_batch", stale_read):
            with self.assertRaises(sqlite3.IntegrityError):
                self.store.settle_stale_sending()
        after = self.pairs()
        before[victim] = ("Sending", "sending")                             # the change rolled back with the rest
        self.assertEqual(after, before)

    def test_a_native_commit_failure_after_many_batches_leaves_pairs_agreeing(self):
        real = self.store._settle_mms

        def then_read_only(*args):
            settled = real(*args)
            os.chmod(self.root, 0o500)
            self.addCleanup(os.chmod, self.root, 0o700)
            return settled
        with mock.patch.object(self.store, "_settle_mms", then_read_only):
            with self.assertRaises(sqlite_durable.CommitUncertain):
                self.store.settle_stale_sending()
        os.chmod(self.root, 0o700)
        fresh = message_store.MessageStore(self.root)
        self.addCleanup(fresh.close)
        pairs = {row[0]: (row[1], row[2]) for row in fresh.db.execute(
            "SELECT m.id, m.status, x.state FROM messages m JOIN mms x ON x.message=m.id")}
        outcomes = {pairs[message] for message in self.targets}
        self.assertEqual(len(outcomes), 1)                                  # all or none, never a mix
        self.assertIn(outcomes.pop(), (("Sending", "sending"), ("Unknown", "ambiguous")))
        for message, pair in self.untouched.items():
            self.assertEqual(pairs[message], pair)


def _mms_sending(self):
    return mms_store.MmsStore(self.root).create_outgoing(["+15550100123"], "hi", [])


def _mms_pair(self, message):
    row = self.store.db.execute("SELECT m.status, x.state FROM messages m JOIN mms x ON x.message=m.id WHERE m.id=?",
                                (message,)).fetchone()
    return tuple(row)


Stale.mms_sending = _mms_sending
Stale.mms_pair = _mms_pair


if __name__ == "__main__":
    unittest.main()

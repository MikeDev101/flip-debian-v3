"""Receipt-bound recovery admission against private SQLite; never constructs a real Phone."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from journeys import unread_reconcile as subject


class ReadRecovery(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="phone-journey-")
        self.addCleanup(self.directory.cleanup)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE messages(id,direction,peer,created,body,status,kind)")
        self.old, self.identity = "a" * 32, "b" * 32
        self.body = "journey amber birch cedar"
        self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                        (self.old, "incoming", "synthetic", 1, "older", "Read", "message"))
        self.phone = types.SimpleNamespace(folder=Path(self.directory.name), steps=[],
                                           silent=contextlib.nullcontext, lid=lambda *args: None)
        self.phone.ssh = self.ssh
        self.notifications = ""
        rows = patch.object(subject.owned, "rows", side_effect=lambda _, sql, *args: self.db.execute(sql, args).fetchall())
        rows.start(); self.addCleanup(rows.stop)
        far_end = patch.object(subject.j, "far_end", side_effect=AssertionError("recovery must never send"))
        self.far_end = far_end.start(); self.addCleanup(far_end.stop)
        baseline = subject.record(self.phone, "baseline", fingerprints=subject.full_rows(self.phone))
        subject.record(self.phone, "send-intent", body=self.body)
        owned = subject.record(self.phone, "owned", identity=self.identity, body=self.body)
        self.resume = subject.read_resume(self.phone.folder, self.digest(baseline), self.digest(owned))
        self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                        (self.identity, "incoming", "synthetic", 2, self.body, "Read", "message"))

    @staticmethod
    def digest(path):
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def ssh(self, command, **kwargs):
        if command == "cat /run/flip-root": return "main\n"
        if command == "flip-message unread-count":
            return str(self.db.execute("SELECT count(*) FROM messages WHERE status='Unread'").fetchone()[0]) + "\n"
        if command == "flip-message notifications-ui": return self.notifications
        if command == "python3 -" and kwargs.get("stdin", "").startswith(subject.owned.CALLS): return "IDLE\n"
        raise AssertionError("unexpected transport in private recovery test")

    def admit(self):
        return subject.resume_admit(self.phone, self.resume, already_read=True)

    def refused(self):
        with self.assertRaises(subject.j.JourneyError): self.admit()
        self.assertFalse(list(self.phone.folder.glob("unread-resume-admitted-*.json")))
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 2)

    def test_exact_read_item_admitted_and_new_receipt_sealed(self):
        owner = self.admit()
        self.assertEqual(owner.mine, {self.identity: self.body})
        receipts = list(self.phone.folder.glob("unread-resume-admitted-*.json"))
        self.assertEqual(len(receipts), 1)
        self.assertEqual(json.loads(receipts[0].read_text())["receipt_hashes"], self.resume["hashes"])

    def test_ordinary_resume_does_not_accept_already_read_item(self):
        with self.assertRaises(subject.j.JourneyError): subject.resume_admit(self.phone, self.resume)

    def test_unread_item_is_not_read_recovery(self):
        self.db.execute("UPDATE messages SET status='Unread' WHERE id=?", (self.identity,))
        self.refused()

    def test_other_nonunread_status_is_refused(self):
        self.db.execute("UPDATE messages SET status='Failed' WHERE id=?", (self.identity,))
        self.refused()

    def test_current_body_mismatch_refused(self):
        self.db.execute("UPDATE messages SET body='different' WHERE id=?", (self.identity,))
        self.refused()

    def test_changed_baseline_refused(self):
        self.db.execute("UPDATE messages SET created=99 WHERE id=?", (self.old,))
        self.refused()

    def test_new_unrelated_row_refused(self):
        self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                        ("c" * 32, "incoming", "other", 3, "other", "Read", "message"))
        with self.assertRaises(subject.j.JourneyError): self.admit()

    def test_failed_host_seal_refuses_before_ui_action(self):
        with patch.object(subject, "record", side_effect=OSError("sync failed")), self.assertRaises(OSError): self.admit()
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 2)

    def test_recovery_removes_only_owned_id_and_never_sends(self):
        before = self.db.execute("SELECT * FROM messages WHERE id=?", (self.old,)).fetchone()
        def delete(phone, owner, identity):
            owner.exact(identity)
            self.db.execute("DELETE FROM messages WHERE id=?", (identity,))
            owner.deleted(identity)
        with patch.object(subject, "ui_delete", side_effect=delete), patch.object(subject, "open_notices"), \
             patch.object(subject, "check_cover") as cover:
            subject.recover_read(self.phone, self.resume)
        self.assertEqual(self.db.execute("SELECT * FROM messages").fetchall(), [before])
        self.assertEqual(cover.call_args.args[2], 0)
        completed = json.loads(next(self.phone.folder.glob("unread-completed-read-recovery-*.json")).read_text())
        self.assertEqual(completed["new_send_intents"], 0)

    def intent_checkpoint(self):
        """New original baseline+intent only, separate output, same SQLite/Phone fixture; never historical ownership."""
        original = tempfile.TemporaryDirectory(prefix="phone-journey-")
        output = tempfile.TemporaryDirectory(prefix="phone-journey-")
        self.addCleanup(original.cleanup); self.addCleanup(output.cleanup)
        self.intent_source = Path(original.name)
        source_phone = types.SimpleNamespace(folder=self.intent_source)
        self.db.execute("DELETE FROM messages WHERE id=?", (self.identity,))
        baseline = subject.record(source_phone, "baseline", fingerprints=subject.full_rows(self.phone))
        intent = subject.record(source_phone, "send-intent", body=self.body)
        self.intent_baseline_sha, self.intent_sha = self.digest(baseline), self.digest(intent)
        self.intent_original = {path.name: path.read_bytes() for path in self.intent_source.iterdir()}
        self.intent_resume = subject.read_resume(self.intent_source, self.intent_baseline_sha,
                                                intent_sha=self.intent_sha)
        self.assertNotIn("identity", self.intent_resume)
        self.phone.folder = Path(output.name)
        self.db.executescript("CREATE TABLE raw_pdus(message,received);"
                              "CREATE TABLE message_conversations(message,thread);")
        self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                        (self.identity, "incoming", "+15550100002", 2, self.body, "Unread", "message"))
        self.thread = "c" * 64
        self.db.execute("INSERT INTO message_conversations VALUES(?,?)", (self.identity, self.thread))
        self.db.execute("INSERT INTO raw_pdus VALUES(?,?)", (self.identity, 3.5))
        # Actual tracked CLI grammar: thread,id,unread,display-time,peer,preview,int(received).
        self.notice = [self.thread, self.identity, "1", "1:00 PM", "+15550100002", self.body, "3"]
        self.notifications = "\t".join(self.notice) + "\n"

    def intent_refused(self):
        with patch.object(subject.j, "far_end_ready", return_value=True), \
             patch.object(self.phone, "ssh", wraps=self.ssh) as transport:
            with self.assertRaises(subject.j.JourneyError): subject.run(self.phone, self.intent_resume)
        self.assertFalse(any(call.args[0].startswith("flip-message notifications-dismiss ")
                             for call in transport.call_args_list))
        self.assertFalse(list(self.phone.folder.glob("unread-owned-*.json")))
        self.far_end.assert_not_called()
        self.assertEqual({path.name: path.read_bytes() for path in self.intent_source.iterdir()},
                         self.intent_original)

    def test_intent_current_ownership_is_new_and_original_receipts_unchanged(self):
        self.intent_checkpoint()
        owner = subject.intent_admit(self.phone, self.intent_resume)
        self.assertEqual(owner.mine, {self.identity: self.body})
        self.assertEqual({path.name: path.read_bytes() for path in self.intent_source.iterdir()},
                         self.intent_original)
        owned = list(self.phone.folder.glob("unread-owned-*.json"))
        admitted = list(self.phone.folder.glob("unread-intent-recovery-admitted-*.json"))
        self.assertEqual((len(owned), len(admitted)), (1, 1))
        self.assertEqual(json.loads(owned[0].read_text()),
                         dict(event="owned", identity=self.identity, body=self.body))
        proof = json.loads(admitted[0].read_text())
        self.assertEqual(proof["receipt_hashes"], self.intent_resume["hashes"])
        self.assertEqual(proof["current_identity"], self.identity)
        self.assertEqual(proof["current_owned_fingerprint"], subject.full_rows(self.phone)[self.identity])
        self.assertFalse(list(self.phone.folder.glob("unread-send-intent-*.json")))
        self.far_end.assert_not_called()

    def test_intent_wrong_notification_never_dismisses_or_claims(self):
        self.intent_checkpoint()
        for column, value in ((0, "d" * 64), (1, "d" * 32), (2, "2"), (4, "+15550100003"),
                              (5, "different"), (6, "99")):
            notice = self.notice.copy(); notice[column] = value
            self.notifications = "\t".join(notice) + "\n"
            with self.subTest(column=column): self.intent_refused()
        self.notifications = ""
        self.intent_refused()

    def test_intent_changed_body_direction_or_kind_never_claims(self):
        self.intent_checkpoint()
        for field, changed, original in (("body", "different", self.body),
                                         ("direction", "outgoing", "incoming"),
                                         ("kind", "mms", "message")):
            self.db.execute(f"UPDATE messages SET {field}=? WHERE id=?", (changed, self.identity))
            with self.subTest(field=field): self.intent_refused()
            self.db.execute(f"UPDATE messages SET {field}=? WHERE id=?", (original, self.identity))

    def test_intent_extra_row_and_baseline_change_are_retained(self):
        self.intent_checkpoint()
        extra = ("d" * 32, "incoming", "synthetic", 4, "unrelated", "Read", "message")
        self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)", extra)
        self.intent_refused()
        self.assertEqual(self.db.execute("SELECT * FROM messages WHERE id=?", (extra[0],)).fetchone(), extra)
        self.db.execute("DELETE FROM messages WHERE id=?", (extra[0],))
        self.db.execute("UPDATE messages SET created=99 WHERE id=?", (self.old,))
        self.intent_refused()

    def test_intent_failed_host_seal_stops_before_recognition_or_dismissal(self):
        self.intent_checkpoint()
        with patch.object(subject.j, "far_end_ready", return_value=True), \
             patch.object(subject.os, "fsync", side_effect=OSError("host seal not confirmed")), \
             patch.object(subject.Owner, "recognize", side_effect=AssertionError("not yet owned")), \
             patch.object(self.phone, "ssh", wraps=self.ssh) as transport:
            with self.assertRaises(subject.j.JourneyError): subject.run(self.phone, self.intent_resume)
        self.assertFalse(any(call.args[0].startswith("flip-message notifications-dismiss ")
                             for call in transport.call_args_list))
        self.assertFalse(list(self.phone.folder.glob("unread-owned-*.json")))
        self.far_end.assert_not_called()
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 2)

    def test_intent_exact_hash_and_two_receipt_shape_required(self):
        self.intent_checkpoint()
        with self.assertRaises(subject.j.JourneyError):
            subject.read_resume(self.intent_source, self.intent_baseline_sha, intent_sha="0" * 64)
        subject.record(types.SimpleNamespace(folder=self.intent_source), "owned",
                       identity=self.identity, body=self.body)
        with self.assertRaises(subject.j.JourneyError):
            subject.read_resume(self.intent_source, self.intent_baseline_sha, intent_sha=self.intent_sha)
        self.far_end.assert_not_called()

    def test_intent_cli_modes_fail_before_phone_construction(self):
        self.intent_checkpoint()
        arguments = ["unread_reconcile", "--run", "--recover-received-intent", "--resume-from",
                     str(self.intent_source), "--resume-baseline-sha", self.intent_baseline_sha,
                     "--resume-intent-sha", self.intent_sha]
        invalid = [arguments + extra for extra in (["--publish"], ["--finish-read-owned"],
                                                    ["--resume-owned-sha", "0" * 64])]
        invalid += [arguments[:-1] + ["0" * 64], ["unread_reconcile", "--recover-received-intent"]]
        for args in invalid:
            with self.subTest(arguments=args[1:]), patch.object(sys, "argv", args), \
                 patch.object(subject.j, "Phone", side_effect=AssertionError("must not construct")), \
                 contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit): subject.main()
        self.far_end.assert_not_called()
        with patch.object(sys, "argv", ["unread_reconcile"]), \
             patch.object(subject.j, "Phone", side_effect=AssertionError("must not construct")), \
             contextlib.redirect_stdout(io.StringIO()): self.assertEqual(subject.main(), 0)

    def arrival(self, unrelated=False):
        """Commit the arrival at the old body-query/all-rows-query boundary using actual SQLite."""
        self.db.execute("DELETE FROM messages WHERE id=?", (self.identity,))
        owner = subject.Owner(self.phone)
        sends = []
        inserted = False
        def send(operation, text): sends.append((operation, text))
        def rows(phone, sql, *args):
            nonlocal inserted
            if sends and not inserted and sql == "SELECT * FROM messages ORDER BY id":
                self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                                (self.identity, "incoming", "synthetic", 2,
                                 "unrelated" if unrelated else sends[0][1], "Unread", "message"))
                inserted = True
            return self.db.execute(sql, args).fetchall()
        with patch.object(subject.j, "far_end", side_effect=send), patch.object(subject.owned, "rows", side_effect=rows):
            if unrelated:
                with self.assertRaises(subject.j.JourneyError): subject.receive(self.phone, owner)
            else:
                self.assertEqual(subject.receive(self.phone, owner), self.identity)
        self.assertEqual(len(sends), 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM messages").fetchone()[0], 2)
        return owner

    def test_arrival_is_judged_from_one_snapshot(self):
        self.assertEqual(set(self.arrival().mine), {self.identity})

    def test_genuinely_unrelated_arrival_is_retained_and_refused(self):
        self.assertEqual(self.arrival(unrelated=True).mine, {})


if __name__ == "__main__": unittest.main()

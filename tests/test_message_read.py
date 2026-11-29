"""flip-message-read (C) answers threads-ui and thread-ui exactly as flip-message (Python) does, and hands the command
to flip-message whenever anything is pending (the spool, a recorded removal, a send under way, an index not current or
made from other inputs). The ARM program runs under qemu-arm; flip-message is the reference on the same store."""
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-message"
SOURCE = ROOT / "tools/ux/message-read/flip-message-read.c"
MMS_SCHEMA = """
CREATE TABLE IF NOT EXISTS mms (message TEXT PRIMARY KEY, direction TEXT, transaction_id TEXT, mms_message_id TEXT,
    sender TEXT, recipients TEXT, subject TEXT, message_class TEXT, size INTEGER, expiry REAL, state TEXT, response TEXT,
    updated REAL);
CREATE TABLE IF NOT EXISTS mms_parts (message TEXT, sequence INTEGER, content_type TEXT, name TEXT, content_id TEXT,
    charset INTEGER, path TEXT, size INTEGER, sha256 TEXT, PRIMARY KEY(message, sequence));
CREATE TABLE IF NOT EXISTS mms_part_roles (message TEXT, sequence INTEGER, role TEXT, PRIMARY KEY(message,sequence));
"""


def build():
    """The ARM program, built as build-native.sh builds it (the SQLite inputs fetched by build/fetch-sqlite.sh)."""
    if not shutil.which("arm-linux-gnueabihf-gcc") or not shutil.which("qemu-arm"):
        raise unittest.SkipTest("no ARM cross compiler or qemu-arm")
    if not (ROOT / "build/dl/sqlite/libsqlite3.a").is_file():
        raise unittest.SkipTest("build/dl/sqlite is missing: build/fetch-sqlite.sh (tools/test-inputs.sh sqlite)")
    out = Path(tempfile.mkdtemp(prefix="message-read-")) / "flip-message-read"
    subprocess.run(["arm-linux-gnueabihf-gcc", "-static", "-O2", "-Wall", "-Wextra", "-Werror", "-I",
                    str(ROOT / "build/dl/sqlite"), "-o", str(out), str(SOURCE), str(ROOT / "build/dl/sqlite/libsqlite3.a"),
                    "-lm", "-lpthread", "-ldl"], check=True, capture_output=True)
    return out


class MessageRead(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.binary = build()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.binary.parent, ignore_errors=True)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "store"
        self.marker = Path(self.tmp.name) / "handed-over"
        wrapper = Path(self.tmp.name) / "flip-message"
        wrapper.write_text(f'#!/bin/sh\necho "$@" >> {self.marker}\nexec {CLI} "$@"\n'); wrapper.chmod(0o755)
        self.env = dict(os.environ, FLIP_SMS_STORE=str(self.root), FLIP_REGION="US", TZ="America/New_York",
                        FLIP_PHONE_REGIONS=str(ROOT / "build/rootfs-overlay/usr/share/flip/phone-regions.json"),
                        FLIP_CARRIER_JSON=str(Path(self.tmp.name) / "carrier.json"), FLIP_MESSAGE_PYTHON=str(wrapper))
        self.python("threads-ui")                                   # the store and its tables
        self.db = sqlite3.connect(self.root / "messages.sqlite"); self.addCleanup(self.db.close)
        self.db.executescript(MMS_SCHEMA)
        self.n = 0

    def python(self, *args):
        p = subprocess.run([str(CLI), *args], env=self.env, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout

    def c(self, *args):
        self.marker.unlink(missing_ok=True)
        p = subprocess.run(["qemu-arm", str(self.binary), *args], env=self.env, capture_output=True, timeout=30)
        self.assertEqual(p.returncode, 0, p.stderr)
        return p.stdout, self.marker.exists()

    def message(self, peer, body, direction="incoming", status="Unread", kind="message", age=0.0):
        self.n += 1
        mid = "%032x" % self.n
        self.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)", (mid, direction, peer, time.time() - age, body, status, kind))
        self.db.commit()
        return mid

    def same(self, *args, handed=False):
        """C's answer is Python's; it read itself unless HANDED."""
        expected = self.python(*args)                               # first: Python brings everything up to date
        got, over = self.c(*args)
        self.assertEqual(got.decode(), expected.decode())
        self.assertEqual(over, handed, "handed over" if over else "read itself")
        return got.decode()

    def threads(self):
        return [line.split("\t")[0] for line in self.python("threads-ui").decode().splitlines()]

    def test_lists_and_conversations_are_the_same_bytes(self):
        year = 366 * 86400
        self.message("+12125550100", "Hello\tthere\n✓ \\ next line", age=60)
        self.message("+12125550100", "x" * 150, direction="outgoing", status="Sent", age=30)
        self.message("+12125550101", "  spaced   out text　 ", age=40 * 86400)
        self.message("+12125550102", "an older one", status="Read", age=2 * year)
        self.message("+12125550103,+12125550104", "to a \"group\" ü", age=3600)
        listing = self.same("threads-ui")
        self.assertIn("You: " + "x" * 85, listing)
        self.assertIn("spaced out text", listing)                   # every kind of space, collapsed as str.split
        for thread in self.threads():
            self.same("thread-ui", thread, "--parts")
            self.same("thread-ui", thread)

    def test_a_long_conversation_pages_with_before(self):
        for i in range(70):
            self.message("+12125550100", "message %d" % i, age=1000 - i)
        thread = self.threads()[0]
        first = self.same("thread-ui", thread, "--parts").splitlines()
        self.assertEqual(len(first), 50)
        self.same("thread-ui", thread, first[0].split("\t")[0], "--parts")
        for i in range(60):
            self.message("+1212555%04d" % (2000 + i), "thread %d" % i, age=500 - i)
        self.same("threads-ui", "50")

    def test_picture_messages_list_their_parts(self):
        received = self.message("+12125550100", "[MMS]", kind="mms", age=50)
        sent = self.message("+12125550100", "[2 attachments]", direction="outgoing", status="Sent", kind="mms", age=40)
        captioned = self.message("+12125550100", "A caption", kind="mms", age=30)
        empty = self.message("+12125550100", "", kind="mms", age=20)
        parts = [(received, 0, "application/smil", "s.smil", None), (received, 1, "image/jpeg", "photo.jpg", "/p/1.jpg"),
                 (received, 2, "text/plain", "t.txt", "/p/2.txt"),
                 (sent, 0, "image/png", None, "/p/3.png"), (sent, 1, "text/plain", "note.txt", "/p/4.txt"),
                 (captioned, 0, "video/mp4", "clip.mp4", "/p/5.mp4"), (captioned, 1, "text/plain", "c.txt", "/p/6.txt")]
        self.db.executemany("INSERT INTO mms_parts(message,sequence,content_type,name,path) VALUES(?,?,?,?,?)", parts)
        self.db.execute("INSERT INTO mms_part_roles VALUES(?,?,?)", (captioned, 1, "attachment"))
        self.db.commit()
        listing = self.same("threads-ui")
        self.assertIn("Picture message", self.python("threads-ui").decode() + listing)
        thread = self.threads()[0]
        out = self.same("thread-ui", thread, "--parts")
        self.assertIn("\tpart\timage/jpeg\tphoto.jpg\t/p/1.jpg\t", out)
        self.assertNotIn("smil", out)
        del empty

    def test_drafts_show_as_stock_shows_them(self):
        thread = None
        self.message("+12125550100", "hi", age=10)
        thread = self.threads()[0]
        self.python("draft-save", thread, "+12125550100", "half written")
        self.python("draft-save", "new", "+12125550199", "only a draft\nof two lines")
        listing = self.same("threads-ui")
        self.assertIn("Unread Draft", listing)

    def test_it_hands_over_whenever_something_is_pending(self):
        self.message("+12125550100", "first", age=10)
        self.same("threads-ui")
        self.message("+12125550100", "not indexed yet")             # a message the index does not have
        got, over = self.c("threads-ui")
        self.assertTrue(over)
        self.assertIn("not indexed yet", got.decode())
        self.assertFalse(self.c("threads-ui")[1])                   # flip-message indexed it: read itself again
        going = self.message("+12125550100", "going", direction="outgoing", status="Sent")
        self.python("threads-ui")                                   # indexed
        self.db.execute("UPDATE messages SET status='Sending 1/2' WHERE id=?", (going,)); self.db.commit()
        self.assertTrue(self.c("threads-ui")[1])                    # a send under way: flip-message decides
        self.db.execute("UPDATE messages SET status='Sent' WHERE status LIKE 'Sending%'"); self.db.commit()
        self.python("threads-ui")
        self.assertFalse(self.c("threads-ui")[1])
        (self.root / "line1").write_text("+12125550123\n")           # the phone's own number became known
        self.assertTrue(self.c("threads-ui")[1])
        self.assertFalse(self.c("threads-ui")[1])
        Path(self.env["FLIP_CARRIER_JSON"]).write_text('{"operator": "311480"}')   # another region
        self.assertTrue(self.c("threads-ui")[1])
        self.db.execute("CREATE TABLE IF NOT EXISTS message_file_cleanup (message TEXT PRIMARY KEY)")
        self.db.execute("INSERT INTO message_file_cleanup VALUES('x')"); self.db.commit()
        self.assertTrue(self.c("threads-ui")[1])                    # a recorded removal to retry
        self.db.execute("DELETE FROM message_file_cleanup"); self.db.commit()
        self.python("threads-ui")
        spool = self.root / "messages"; spool.mkdir(exist_ok=True)
        (spool / "abc.pdu").write_text("")
        self.assertTrue(self.c("threads-ui")[1])                    # the spool holds an entry
        (spool / "abc.pdu").unlink(missing_ok=True)             # flip-message took it in
        self.python("threads-ui")
        self.assertFalse(self.c("threads-ui")[1])
        self.db.execute("DELETE FROM message_sync_inputs"); self.db.commit()
        self.assertTrue(self.c("threads-ui")[1])                    # no record of the inputs: never assumed

    def test_anything_else_is_flip_messages(self):
        self.message("+12125550100", "x")
        self.python("threads-ui")
        for args in (("unread-count",), ("thread-ui", "not-an-id"), ("threads-ui", "-1"),
                     ("thread-ui", "%064x" % 1, "%032x" % 999)):
            p = subprocess.run(["qemu-arm", str(self.binary), *args], env=self.env, capture_output=True, timeout=30)
            q = subprocess.run([str(CLI), *args], env=self.env, capture_output=True, timeout=30)
            self.assertEqual((p.returncode, p.stdout), (q.returncode, q.stdout), args)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/python3 -B
"""Stock's duplicate rule for incoming SMS in MessageStore (STOCK-RULE.md): a PDU whose originator, concatenation,
service-centre timestamp and user data match a raw PDU kept within the hour (by that timestamp) is recorded against
the first copy's message and stored no further; the service centre's address and the spool name play no part. Found on
the phone on 2026-11-24 (sms_power_cut: a text redelivered through another centre after a reset stored twice).

    python3 -B tools/platform/sqlite-durability/inbound-dedup/test_stock_duplicates.py

Host only (a temporary store, synthetic PDUs from pdus.py: fictional sender, made-up words). The clock is the
store's time.time(), patched per test.
"""
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / "build/rootfs-overlay/usr/local/lib/flip"))
sys.path.insert(0, str(HERE))
import message_store                                                     # noqa: E402
import pdus                                                              # noqa: E402

NOW = 1795500000.0                                                       # a fixed "now" for every test
OTHER = "+15550109"                                                      # a second fictional sender


def via_centre(pdu, digits):
    """PDU (no service-centre address, "00...") as a network delivers it through the centre DIGITS."""
    padded = digits + ("F" if len(digits) % 2 else "")
    swapped = "".join(padded[i + 1] + padded[i] for i in range(0, len(padded), 2))
    return f"{len(swapped) // 2 + 1:02X}91{swapped}" + pdu[2:]


class Duplicates(unittest.TestCase):
    def setUp(self):
        self.clock = mock.patch("message_store.time.time", return_value=NOW)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        directory = tempfile.TemporaryDirectory(prefix="flip-duplicates-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        (self.root / "messages").mkdir(mode=0o700)
        self.store = message_store.MessageStore(self.root)
        self.addCleanup(self.store.close)
        self.serial = 0

    def arrive(self, pdu):
        """One PDU spooled under a fresh name (the adapter never reuses one) and ingested."""
        self.serial += 1
        path = self.root / "messages" / f"1795499999-{self.serial}-n{self.serial}.r1111111111111111.pdu"
        path.write_text(pdu + "\n")
        now = message_store.time.time()                     # the test's clock: the receipt time is the file's mtime
        os.utime(path, (now, now))
        return self.store.ingest()

    def rows(self, sql, *arguments):
        return [tuple(row) for row in self.store.db.execute(sql, arguments)]

    def messages(self):
        return self.rows("SELECT body, status FROM messages ORDER BY created, id")

    def notices(self):
        return self.rows("SELECT count(*) FROM message_notification_outbox")[0][0]

    def test_a_redelivery_through_another_centre_within_the_hour_is_one_message(self):
        """the phone case: the same text again, its centre's address different; one message, one notice, both raw
        PDUs pointing at it."""
        pdu = pdus.deliver(text="Said once", when=NOW - 120)
        self.assertEqual(self.arrive(via_centre(pdu, "15550100")).messages, 1)
        self.assertEqual(self.arrive(via_centre(pdu, "15550142")).messages, 0)
        self.assertEqual(self.messages(), [("Said once", "Unread")])
        self.assertEqual(self.notices(), 1)
        linked = self.rows("SELECT DISTINCT message FROM raw_pdus")
        self.assertEqual((len(linked), self.rows("SELECT count(*) FROM raw_pdus")[0][0]), (1, 2))
        self.assertEqual(linked[0][0], self.rows("SELECT id FROM messages")[0][0])

    def test_an_older_text_than_the_hour_is_stored_again(self):
        """stock purges a delivered raw row an hour after its timestamp: a copy of an older text is new to it."""
        pdu = pdus.deliver(text="Old news", when=NOW - 3601)
        self.arrive(pdu)
        self.arrive(pdu)
        self.assertEqual(self.messages(), [("Old news", "Unread")] * 2)
        self.assertEqual(self.notices(), 2)

    def test_what_differs_is_a_new_message(self):
        """another text, another second, another sender: each is its own message."""
        base = dict(text="Same words", when=NOW - 60)
        for pdu in (pdus.deliver(**base), pdus.deliver(text="Other words", when=NOW - 60),
                    pdus.deliver(text="Same words", when=NOW - 59), pdus.deliver(sender=OTHER, **base)):
            self.assertEqual(self.arrive(pdu).messages, 1)
        self.assertEqual(len(self.messages()), 4)

    def test_a_redelivery_after_the_person_deleted_the_first_is_not_stored(self):
        """stock keeps the delivered raw row for the hour whatever the inbox does; here only its key stays, and an
        ingest after the window purges it."""
        pdu = pdus.deliver(text="Deleted quickly", when=NOW - 30)
        self.arrive(pdu)
        self.store.delete(self.rows("SELECT id FROM messages")[0][0])
        self.assertEqual(self.rows("SELECT hex, message, kind FROM raw_pdus"), [(None, None, "removed")])
        self.assertEqual(self.arrive(via_centre(pdu, "15550142")).messages, 0)
        self.assertEqual((self.messages(), self.notices()), ([], 0))
        self.assertEqual(self.rows("SELECT hex, message, kind FROM raw_pdus"), [(None, None, "removed")] * 2)  # no text kept
        self.clock.stop()
        later = mock.patch("message_store.time.time", return_value=NOW + 3 * 3600)
        later.start()
        self.addCleanup(later.stop)
        self.arrive(pdus.deliver(text="Much later", when=NOW + 3 * 3600 - 10))
        self.assertEqual(self.rows("SELECT count(*) FROM raw_pdus WHERE kind='removed'"), [(0,)])

    def test_a_deleted_old_text_leaves_no_key(self):
        """a text whose timestamp is already outside the hour cannot meet a redelivery: delete removes it all."""
        self.arrive(pdus.deliver(text="Long ago", when=NOW - 7200))
        self.store.delete(self.rows("SELECT id FROM messages")[0][0])
        self.assertEqual(self.rows("SELECT count(*) FROM raw_pdus"), [(0,)])

    def test_a_segment_again_after_its_message_is_complete_opens_nothing(self):
        """without the rule a late copy of one segment opened a "Receiving" message that never completes."""
        parts = [pdus.deliver(text=word, when=NOW - 90, concat=(7, 2, n)) for n, word in ((1, "Two "), (2, "parts"))]
        for pdu in parts:
            self.arrive(pdu)
        self.assertEqual(self.messages(), [("Two parts", "Unread")])
        self.assertEqual(self.arrive(via_centre(parts[0], "15550142")).messages, 0)
        self.assertEqual((self.messages(), self.notices()), ([("Two parts", "Unread")], 1))

    def test_a_segment_again_while_receiving_joins_as_before(self):
        """a copy of a segment of a message still being received takes the old path (stock replaces a pending row):
        the message completes once."""
        first = pdus.deliver(text="Two ", when=NOW - 90, concat=(9, 2, 1))
        self.arrive(first)
        self.arrive(via_centre(first, "15550142"))
        self.assertEqual(self.rows("SELECT count(*) FROM messages"), [(1,)])
        self.arrive(pdus.deliver(text="halves", when=NOW - 89, concat=(9, 2, 2)))
        self.assertEqual((self.messages(), self.notices()), ([("Two halves", "Unread")], 1))

    def test_off_when_the_window_is_zero(self):
        self.store.DUPLICATE_WINDOW = 0
        pdu = pdus.deliver(text="Twice", when=NOW - 10)
        self.arrive(pdu)
        self.arrive(pdu)
        self.assertEqual(len(self.messages()), 2)
        self.assertEqual(self.rows("SELECT count(*) FROM raw_pdus WHERE duplicate_key IS NOT NULL"), [(0,)])

    def test_an_older_store_gains_the_column_and_its_index(self):
        """additive migration: a store from before the rule opens, keeps its rows, and has duplicate_key (NULL on them)."""
        self.store.close()
        old = self.root / "old"
        old.mkdir()
        with sqlite3.connect(old / "messages.sqlite") as db:
            db.executescript("""CREATE TABLE raw_pdus (id TEXT PRIMARY KEY, hex TEXT, received REAL, kind TEXT,
                message TEXT, spool TEXT, spool_digest TEXT, removal_pending INTEGER);
                INSERT INTO raw_pdus(id, hex, received, kind) VALUES('a', '00', 1, 'message');""")
        store = message_store.MessageStore(old)
        self.addCleanup(store.close)
        self.assertEqual([tuple(r) for r in store.db.execute("SELECT id, duplicate_key FROM raw_pdus")], [("a", None)])
        self.assertTrue(store.db.execute("SELECT 1 FROM sqlite_master WHERE name='raw_duplicate'").fetchone())


if __name__ == "__main__":
    unittest.main()

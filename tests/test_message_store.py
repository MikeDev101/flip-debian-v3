"""Independent DELIVER fixtures, durable ingest and delivery-report semantics."""
import importlib.machinery
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "build/rootfs-overlay/usr/local/lib/flip"))
sys.path.insert(0, str(ROOT / "tools/telephony"))
import sms_pdu
from message_store import IngestSummary, MessageStore

sms = importlib.machinery.SourceFileLoader(
    "flip_sms_store_test", str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-sms")
).load_module()
ADDRESS = bytes.fromhex("0A912143658709")
STAMP = bytes.fromhex("62115132030000")
HELLO = "00040A9121436587090000621151320300000AE8329BFD4697D9EC37"


def deliver_from_submit(pdu):
    raw = bytes.fromhex(pdu)
    end = 5 + (raw[3] + 1) // 2
    return (bytes([0, 4 | (raw[1] & 64)]) + raw[3:end + 2] + STAMP + raw[end + 2:]).hex()


def report(reference, status=0):
    return (bytes([0, 2, reference]) + ADDRESS + STAMP + STAMP + bytes([status])).hex()


class PduDecoder(unittest.TestCase):
    def test_known_gsm_deliver(self):
        message = sms_pdu.decode_pdu(HELLO)
        self.assertEqual(message["peer"], "+1234567890")
        self.assertEqual(message["text"], "hellohello")
        self.assertEqual(message["alphabet"], "gsm7")
        self.assertIsNotNone(message["timestamp"])

    def test_independent_unicode_fixture(self):
        pdu = "00040A912143658709000862115132030000080048006900202713"
        self.assertEqual(sms_pdu.decode_pdu(pdu)["text"], "Hi ✓")

    def test_truncated_deliver_is_rejected(self):
        for length in range(0, len(HELLO), 2):
            with self.subTest(length=length), self.assertRaises(ValueError):
                sms_pdu.decode_pdu(HELLO[:length])

    def test_status_report_is_not_an_incoming_text(self):
        result = sms_pdu.decode_pdu(report(69))
        self.assertEqual((result["kind"], result["reference"], result["status"]), ("report", 69, 0))

    def test_wap_push_port_does_not_imply_mms(self):
        header = bytes.fromhex("0605040B8423F0")
        data = header + b"\x01\x06"
        pdu = bytes([0, 0x44]) + ADDRESS + b"\x00\x04" + STAMP + bytes([len(data)]) + data
        result = sms_pdu.decode_pdu(pdu.hex())
        self.assertEqual(result["kind"], "wap")
        self.assertEqual(result["ports"], [2948, 9200])

    def test_wsp_mms_and_carrier_service_content_types(self):
        self.assertTrue(sms_pdu.is_mms_push(bytes.fromhex("000603BEAF848C82")))
        self.assertEqual(sms_pdu.wap_content_type(bytes.fromhex("010603C4AF8778B9")), 0x44)
        self.assertFalse(sms_pdu.is_mms_push(bytes.fromhex("010603C4AF8778B9")))


class MessageHistory(unittest.TestCase):
    def setUp(self):
        # Outbound acceptance and the independent report fixture must use the
        # same day; production intentionally rejects reference reuse after24h.
        clock=patch("message_store.time.time",return_value=sms_pdu.decode_pdu(HELLO)["timestamp"])
        clock.start();self.addCleanup(clock.stop)
        self.directory = tempfile.TemporaryDirectory(prefix="flip-messages-")
        self.addCleanup(self.directory.cleanup)
        self.store = MessageStore(self.directory.name)
        self.addCleanup(self.store.close)
        self.spool = Path(self.directory.name) / "messages"
        self.spool.mkdir()

    def incoming(self, name, pdu):
        path = self.spool / (name + ".pdu")
        path.write_text(pdu + "\n")
        return path

    def mms_fixture(self):
        from mms import mms_pdu as p
        address = b"\x80" + p.encoded_string("+15550001111/TYPE=PLMN")
        return p.wap_push(p.header("message_type", bytes([0x80 | p.NOTIFICATION_IND])) +
                          p.header("from_", p.value_length(len(address)) + address))

    def test_mms_uses_protocol_sender_instead_of_wap_transport_address(self):
        payload = self.mms_fixture()
        with self.store.db:
            mid, ready = self.store._incoming("a"*64, dict(concat=None, kind="wap", payload=list(payload),
                peer="+15550009999", timestamp=1000), 1000)
        self.assertTrue(ready)
        self.assertEqual(self.store.get(mid)["peer"], "+15550001111")
        self.assertEqual(self.store.get(mid)["body"], "Multimedia message")

    def wap_sms(self, payload):
        """One SMS-DELIVER to the WAP push port (2948) carrying PAYLOAD (a WSP push)."""
        data = bytes.fromhex("0605040B8423F0") + payload
        return (bytes([0, 0x44]) + ADDRESS + b"\x00\x04" + STAMP + bytes([len(data)]) + data).hex()

    def report_push(self, kind):
        from mms import mms_pdu as p
        out = p.header("message_type", bytes([0x80 | (p.DELIVERY_IND if kind == "delivery" else p.READ_ORIG_IND)]))
        out += p.header("mms_version", p.version("1.2")) + p.header("message_id", p.text("sent-elsewhere-1"))
        out += p.header("to", p.address("+15550001111")) + p.header("date", p.long_integer(1763300000))
        if kind == "delivery":
            out += p.header("status", bytes([0x81]))
        else:
            sender = b"\x80" + p.address("+15550001111")
            out += p.header("from_", p.value_length(len(sender)) + sender) + p.header("read_status", bytes([0x80]))
        return p.wap_push(out)

    def test_mms_delivery_and_read_reports_are_never_messages(self):
        # stock PushReceiver: a report is matched to the message it was sent with, or dropped; never a new
        # conversation from "Unknown sender" (and, with automatic retrieval, never a download or a heads-up)
        for kind in ("delivery", "read"):
            with self.subTest(kind=kind):
                self.incoming(kind, self.wap_sms(self.report_push(kind)))
                self.assertEqual(self.store.ingest().messages, 0)
                self.assertEqual(self.store.list(), [])
        self.assertEqual({r[0] for r in self.store.db.execute("SELECT kind FROM raw_pdus")}, {"service"})

    def test_an_mms_notification_through_the_wap_port_is_still_a_message(self):
        self.incoming("note", self.wap_sms(self.mms_fixture()))
        self.assertEqual(self.store.ingest().messages, 1)
        self.assertEqual([(m["kind"], m["body"]) for m in self.store.list()], [("mms", "Multimedia message")])

    def test_mms_sender_migration_preserves_read_state_and_raw_payload(self):
        mid = "b"*64; payload = self.mms_fixture()
        with self.store.db:
            self.store.db.execute("INSERT INTO messages VALUES(?,?,?,?,?,?,?)",
                (mid,"incoming","+15550009999",1000,"[MMS notification]","Read","mms"))
            self.store.db.execute("INSERT INTO parts VALUES(?,?,?,?,?,?,?)",(mid,1,1,0,"8bit",payload,1000))
            self.store.db.execute("PRAGMA user_version=1")
        self.store.update_mms_senders()
        self.assertEqual(self.store.get(mid)["peer"], "+15550001111")
        self.assertEqual(self.store.get(mid)["status"], "Read")
        self.assertEqual(bytes(self.store.db.execute("SELECT payload FROM parts WHERE message=?",(mid,)).fetchone()[0]),payload)

    def test_durable_ingest_retry_read_and_delete(self):
        path = self.incoming("one", HELLO)
        self.assertEqual(self.store.ingest(), IngestSummary(messages=1, consumed=1, unread=0))
        self.assertFalse(path.exists())
        self.assertEqual(self.store.ingest(), IngestSummary(0, 0, 0))
        row = self.store.list()[0]
        self.assertEqual(row["body"], "hellohello")
        self.assertEqual(row["status"], "Unread")
        self.store.mark_read(row["id"])
        self.assertEqual(self.store.get(row["id"])["status"], "Read")
        self.store.delete(row["id"])
        self.assertEqual(self.store.list(), [])
        # The clock is the text's own time: inside stock's duplicate hour, so only its duplicate key stays (no PDU, no
        # message) for a redelivery to meet; test_stock_duplicates.py covers the rule and the purge.
        self.assertEqual([tuple(r) for r in self.store.db.execute(
            "SELECT hex, message, kind, duplicate_key IS NOT NULL FROM raw_pdus")], [(None, None, "removed", 1)])

    def test_database_failure_keeps_unacknowledged_index_work(self):
        path = self.incoming("one", HELLO)
        with patch.object(self.store, "_incoming", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(sqlite3.OperationalError):
                self.store.ingest()
        self.assertTrue(path.exists())
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM raw_pdus").fetchone()[0], 0)
        self.assertEqual(self.store.ingest().messages, 1)

    def test_unpublished_spool_file_cannot_be_ingested_partly(self):
        staged = self.spool / ".incoming-staged"
        staged.write_text(HELLO[:10])
        self.assertEqual(self.store.ingest().messages, 0)
        self.assertEqual(self.store.list(), [])
        self.assertTrue(staged.exists())
        staged.write_text(HELLO)
        staged.rename(self.spool / "published.pdu")
        self.assertEqual(self.store.ingest().messages, 1)
        self.assertEqual(self.store.list()[0]["body"], "hellohello")

    def test_multipart_gsm_reassembles_out_of_order_with_one_notification(self):
        text = "A" * 152 + "€" + "B" * 100
        parts = [deliver_from_submit(p) for _, p in sms.submit_pdus("+1234567890", text, reference=77)]
        self.incoming("second", parts[1])
        self.assertEqual(self.store.ingest().messages, 0)
        self.assertEqual(self.store.list()[0]["status"], "Receiving")
        self.incoming("first", parts[0])
        self.assertEqual(self.store.ingest().messages, 1)
        self.assertEqual(len(self.store.list()), 1)
        self.assertEqual(self.store.list()[0]["body"], text)

    def test_foreign_utf16_surrogate_split_is_joined_before_decode(self):
        for sequence, payload in ((1, "0041D83D"), (2, "DE420042")):
            data = bytes([5, 0, 3, 7, 2, sequence]) + bytes.fromhex(payload)
            pdu = bytes([0, 0x44]) + ADDRESS + b"\x00\x08" + STAMP + bytes([len(data)]) + data
            self.incoming(str(sequence), pdu.hex())
        self.assertEqual(self.store.ingest().messages, 1)
        self.assertEqual(self.store.list()[0]["body"], "A🙂B")

    def test_no_delivered_claim_without_success_report(self):
        identifier = self.store.outgoing("+1234567890", "hello", 1)
        self.store.accepted(identifier, 1, 1, 69)
        self.assertEqual(self.store.get(identifier)["status"], "Sent")
        self.incoming("report", report(69))
        self.assertEqual(self.store.ingest().messages, 0)
        self.assertEqual(self.store.get(identifier)["status"], "Delivered")

    def test_report_for_a_different_submission_day_is_not_matched(self):
        identifier=self.store.outgoing("+1234567890","hello",1)
        self.store.accepted(identifier,1,1,69)
        with self.store.db:
            self.store.db.execute("UPDATE outbound SET created=created+172800 WHERE message=?",(identifier,))
        self.incoming("old-report",report(69));self.store.ingest()
        self.assertEqual(self.store.get(identifier)["status"],"Sent")

    def test_forwarded_unconfirmed_is_not_delivered(self):
        identifier = self.store.outgoing("+1234567890", "hello", 1)
        self.store.accepted(identifier, 1, 1, 69)
        self.incoming("report", report(69, 1))
        self.store.ingest()
        self.assertEqual(self.store.get(identifier)["status"], "Completed (delivery unconfirmed)")

    def test_multipart_delivery_waits_for_every_part(self):
        identifier = self.store.outgoing("+1234567890", "hello", 2)
        self.store.accepted(identifier, 1, 2, 69)
        self.incoming("report1", report(69))
        self.store.ingest()
        self.assertTrue(self.store.get(identifier)["status"].startswith("Sending"))
        self.store.accepted(identifier, 2, 2, 70)
        self.assertNotEqual(self.store.get(identifier)["status"], "Delivered")
        self.incoming("report2", report(70))
        self.store.ingest()
        self.assertEqual(self.store.get(identifier)["status"], "Delivered")

    def test_deletion_during_submission_keeps_sending_remaining_parts(self):
        submissions = []

        def mock_modem(command, **options):
            if command == "AT+CMGF=0":
                return "OK\n"
            self.assertTrue(command.startswith("AT+CMGS="))
            submissions.append(command)
            if len(submissions) == 1:
                pending = self.store.db.execute(
                    "SELECT id FROM messages WHERE direction='outgoing'"
                ).fetchone()
                self.assertIsNotNone(pending)
                self.store.delete(pending["id"])
            return f"+CMGS: {len(submissions)}\nOK\n"

        with patch.object(sms, "MessageStore", lambda: MessageStore(self.directory.name)):
            with patch.object(sms, "at", mock_modem):
                self.assertEqual(sms.send("+15550100100", "A" * 161), "+CMGS: 1\n+CMGS: 2\nOK\n")
        self.assertEqual(len(submissions), 2)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM messages").fetchone()[0], 0)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM outbound").fetchone()[0], 0)

    def test_acceptance_serializes_with_a_concurrent_delete(self):
        from message_store import phone_key
        identifier = self.store.outgoing("+15550100100", "Accepted text", 1)
        sibling = MessageStore(self.directory.name)
        self.addCleanup(sibling.close)
        sibling.db.execute("PRAGMA busy_timeout=0")

        def concurrent_delete(peer):
            with self.assertRaisesRegex(sqlite3.OperationalError, "locked"):
                sibling.delete(identifier)
            return phone_key(peer)

        with patch("message_store.phone_key", concurrent_delete):
            self.store.accepted(identifier, 1, 1, 12)
        self.assertEqual(self.store.get(identifier)["status"], "Sent")
        sibling.delete(identifier)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM outbound").fetchone()[0], 0)

    def test_unknown_pdu_is_preserved_without_losing_other_messages(self):
        self.incoming("bad", "0001")
        self.incoming("good", HELLO)
        self.assertEqual(self.store.ingest().messages, 2)
        self.assertEqual(len(self.store.list()), 2)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM raw_pdus").fetchone()[0], 2)

    def test_ui_wire_format_cannot_inject_rows(self):
        row = dict(id="a" * 32, direction="incoming", status="Unread", created=0,
                   peer="Name\tSpoof", body="Hi\n+CMGL:\t\\")
        wire = sms.ui_row(row, full=True)
        self.assertEqual(wire.count("\n"), 1)
        self.assertEqual(wire.count("\t"), 5)
        self.assertIn("\\n+CMGL:\\t\\\\", wire)

    def test_carrier_service_push_is_retained_without_inbox_noise(self):
        header = bytes.fromhex("0605040B8423F0")
        data = header + bytes.fromhex("010603C4AF8778B9")
        pdu = bytes([0, 0x44]) + ADDRESS + b"\x00\x04" + STAMP + bytes([len(data)]) + data
        self.incoming("service", pdu.hex())
        self.assertEqual(self.store.ingest().messages, 0)
        self.assertEqual(self.store.list(), [])
        self.assertEqual(self.store.db.execute("SELECT kind FROM raw_pdus").fetchone()[0], "service")


if __name__ == "__main__":
    unittest.main()

"""usage: python3 -I tools/telephony/mms/test_reports.py   (synthetic numbers/IDs only)"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mms_pdu as P  # noqa: E402
import reports as R  # noqa: E402

A1, A2, A3 = "+15550100001", "5550100002", "+447700900003"


def delivery(mid, to, status):
    out = P.header("message_type", bytes([0x80 | P.DELIVERY_IND]))
    out += P.header("mms_version", P.version("1.2"))
    out += P.header("message_id", P.text(mid))
    out += P.header("to", P.address(to))
    out += P.header("date", P.long_integer(1763300000))
    out += P.header("status", bytes([status]))
    return P.wap_push(out)


def read_orig(mid, frm, rs=128):
    enc = b"\x80" + P.address(frm)
    out = P.header("message_type", bytes([0x80 | P.READ_ORIG_IND]))
    out += P.header("mms_version", P.version("1.2"))
    out += P.header("message_id", P.text(mid))
    out += P.header("to", P.address(A1))
    out += P.header("from_", P.value_length(len(enc)) + enc)
    out += P.header("date", P.long_integer(1763300100))
    out += P.header("read_status", bytes([rs]))
    return P.wap_push(out)


OUT = [dict(id=7, message_id="MID-1", recipients=[A2, A3]),
       dict(id=8, message_id="MID-2", recipients=["user@example.test"])]


class Classify(unittest.TestCase):
    def test_delivery(self):
        ev = R.classify(delivery("MID-1", A2, 129))
        self.assertEqual((ev["kind"], ev["message_id"], ev["status"]), ("delivery", "MID-1", "retrieved"))
        self.assertTrue(R.same_address(ev["recipient"], A2))

    def test_read(self):
        ev = R.classify(read_orig("MID-1", A3, 129))
        self.assertEqual((ev["kind"], ev["read"]), ("read", "deleted-unread"))
        self.assertTrue(R.same_address(ev["reader"], A3))

    def test_unrecognised_and_garbage_are_ignored(self):
        ack = P.wap_push(P.acknowledge_ind("T1"))
        self.assertEqual(R.classify(ack)["kind"], "ignore")
        for junk in (b"", b"\x01", b"\x01\x06\x7f", bytes(range(256))):
            self.assertEqual(R.classify(junk)["kind"], "ignore")


class Match(unittest.TestCase):
    def test_group_recipient_outcomes(self):
        m = R.match(R.classify(delivery("MID-1", "+1" + A2, 129)), OUT)   # international form of national
        self.assertEqual((m["message"], m["recipient"], m["state"]), (7, A2, "retrieved"))
        m = R.match(R.classify(delivery("MID-1", A3, 130)), OUT)
        self.assertEqual((m["recipient"], m["state"]), (A3, "rejected"))

    def test_unknown_message_or_recipient_dropped_like_stock(self):
        self.assertIsNone(R.match(R.classify(delivery("MID-X", A2, 129)), OUT))
        self.assertIsNone(R.match(R.classify(delivery("MID-1", "+15550199999", 129)), OUT))

    def test_email_recipient(self):
        m = R.match(R.classify(delivery("MID-2", "User@Example.test", 129)), OUT)
        self.assertEqual(m["message"], 8)

    def test_monotonic(self):
        s = None
        for st in ("deferred", "retrieved", "deferred", "read", "retrieved"):
            s = R.recipient_state(s, st)
        self.assertEqual(s, "read")

    def test_loose_compare(self):
        self.assertTrue(R.same_address("+1 (555) 010-0002", "5550100002"))
        self.assertTrue(R.same_address("12345", "12345"))
        self.assertFalse(R.same_address("12345", "912345"))
        self.assertFalse(R.same_address("", ""))


class Reassembly(unittest.TestCase):
    def test_concat_8_and_16_bit_out_of_order_with_duplicates(self):
        whole = delivery("MID-1", A2, 129)
        a, b, c = whole[:20], whole[20:40], whole[40:]
        for mk in (lambda s: bytes([0, 3, 0x42, 3, s]), lambda s: bytes([8, 4, 0x01, 0x42, 3, s])):
            asm = R.Reassembler()
            port = bytes([5, 4, 0x0B, 0x84, 0x23, 0xF0])
            self.assertIsNone(asm.add(A2, port + mk(3), c, 0))
            self.assertIsNone(asm.add(A2, port + mk(1), a, 1))
            self.assertIsNone(asm.add(A2, port + mk(1), b"dup", 2))
            self.assertEqual(asm.add(A2, port + mk(2), b, 3), whole)
            self.assertEqual(asm.pending, {})

    def test_senders_isolated_expiry_and_bounds(self):
        asm = R.Reassembler(ttl=10, max_pending=2)
        self.assertIsNone(asm.add(A2, bytes([0, 3, 1, 2, 1]), b"x", 0))
        self.assertIsNone(asm.add(A3, bytes([0, 3, 1, 2, 2]), b"y", 0))      # other sender, same ref
        self.assertIsNone(asm.add(A1, bytes([0, 3, 9, 2, 1]), b"z", 1))      # evicts oldest
        self.assertEqual(len(asm.pending), 2)
        self.assertIsNone(asm.add(A1, bytes([0, 3, 9, 2, 2]), b"w", 50))    # first part expired
        self.assertIsNone(asm.add(A2, bytes([0, 3, 1, 9, 10]), b"bad", 50))  # seq > total
        self.assertEqual(asm.add(A2, b"", b"single", 51), b"single")


if __name__ == "__main__":
    unittest.main(verbosity=1)

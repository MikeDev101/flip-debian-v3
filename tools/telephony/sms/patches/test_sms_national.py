"""National language shift tables (TS 23.038) in received SMS.
Run from a tree with patches 0001 and 0002 applied."""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "build/rootfs-overlay/usr/local/lib/flip"))
sys.path.insert(0, str(ROOT / "tools/telephony"))
import sms_pdu
from message_store import MessageStore

ADDRESS = bytes.fromhex("0A912143658709")
STAMP = bytes.fromhex("62115132030000")


def pack(units, skip_bits=0):
    bits = 0
    for i, unit in enumerate(units):
        bits |= unit << (skip_bits + 7 * i)
    return bits.to_bytes((skip_bits + 7 * len(units) + 7) // 8, "little")


def deliver(units, header=b""):
    """GSM 7-bit SMS-DELIVER; the header (if any) is followed by fill bits to a septet boundary."""
    block = bytes([len(header)]) + header if header else b""
    skip = -(-len(block) * 8 // 7)
    data = bytearray(pack(units, skip * 7))
    data[:len(block)] = block
    first = 0x44 if header else 0x04
    return (bytes([0, first]) + ADDRESS + bytes([0, 0]) + STAMP + bytes([skip + len(units)]) + bytes(data)).hex()


def setUpModule():
    if getattr(sms_pdu, "gsm_national", None) is None:
        raise unittest.SkipTest("patch 0002-sms-national-language is not applied to this tree")


class National(unittest.TestCase):
    def test_default_alphabet_is_untouched(self):
        d = sms_pdu.decode_pdu(deliver([0x48, 0x69, 27, 101]))
        self.assertEqual((d["alphabet"], d["text"]), ("gsm7", "Hi€"))

    def test_turkish_single_shift(self):
        # ESC+0x53 = Ş, ESC+0x67 = ğ, ESC+0x69 = ı in the Turkish single shift table
        d = sms_pdu.decode_pdu(deliver([27, 0x53, 0x61, 27, 0x67, 27, 0x69], header=bytes([0x24, 1, 1])))
        self.assertEqual((d["alphabet"], d["text"]), ("gsm7:0:1", "Şağı"))

    def test_turkish_locking_shift(self):
        # 0x07 = ı, 0x0B = Ğ, 0x0C = ğ in the Turkish locking table; unlisted escapes fall back to it
        d = sms_pdu.decode_pdu(deliver([0x07, 0x0B, 0x0C, 0x41, 27, 0x41], header=bytes([0x25, 1, 1])))
        self.assertEqual((d["alphabet"], d["text"]), ("gsm7:1:0", "ıĞğAA"))

    def test_spanish_and_portuguese(self):
        d = sms_pdu.decode_pdu(deliver([27, 0x41, 27, 0x09], header=bytes([0x24, 1, 2])))
        self.assertEqual(d["text"], "Áç")
        d = sms_pdu.decode_pdu(deliver([0x04, 27, 0x05], header=bytes([0x25, 1, 3, 0x24, 1, 3])))
        self.assertEqual((d["alphabet"], d["text"]), ("gsm7:3:3", "êê"))
        d = sms_pdu.decode_pdu(deliver([0x48], header=bytes([0x25, 1, 2])))   # Spanish has no locking table
        self.assertEqual(d["text"], "H")

    def test_hindi_locking(self):
        d = sms_pdu.decode_pdu(deliver([0x00, 0x01, 0x03], header=bytes([0x25, 1, 6])))
        self.assertEqual(d["text"], "ँंअ")

    def test_unknown_language_and_double_escape(self):
        d = sms_pdu.decode_pdu(deliver([0x48, 0x69], header=bytes([0x24, 1, 99])))
        self.assertEqual((d["alphabet"], d["text"]), ("gsm7", "Hi"))
        d = sms_pdu.decode_pdu(deliver([0x41, 27, 27, 0x42], header=bytes([0x24, 1, 1])))
        self.assertEqual(d["text"], "A B")
        self.assertEqual(sms_pdu.text("gsm7:1:1", [27]), "")                 # dangling escape

    def test_ucs2_ignores_language_headers(self):
        pdu = (bytes([0, 0x44]) + ADDRESS + bytes([0, 8]) + STAMP + bytes([6, 3, 0x24, 1, 1, 0x01, 0x5E])).hex()
        d = sms_pdu.decode_pdu(pdu)
        self.assertEqual((d["alphabet"], d["text"]), ("ucs2", "Ş"))

    def test_multipart_keeps_the_table(self):
        with tempfile.TemporaryDirectory(prefix="flip-sms-nat-") as directory:
            root = Path(directory)
            (root / "messages").mkdir()
            store = MessageStore(root)
            parts = [deliver([27, 0x53, 0x61], header=bytes([0, 3, 9, 2, 1, 0x24, 1, 1])),
                     deliver([27, 0x67, 0x69], header=bytes([0, 3, 9, 2, 2, 0x24, 1, 1]))]
            (root / "messages" / "0002.pdu").write_text(parts[1] + "\n")
            self.assertEqual(store.ingest().messages, 0)
            (root / "messages" / "0001.pdu").write_text(parts[0] + "\n")
            self.assertEqual(store.ingest().messages, 1)
            self.assertEqual(store.list()[0]["body"], "Şaği")

    def test_multipart_may_change_language_table_between_segments(self):
        for second,expected in (
            (deliver([4],header=bytes([0,3,9,2,2,0x25,1,3])), 'Şaê'),
            (deliver([72,105],header=bytes([0,3,9,2,2])), 'ŞaHi'),
        ):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as directory:
                root=Path(directory);(root/'messages').mkdir();store=MessageStore(root)
                first=deliver([27,0x53,0x61],header=bytes([0,3,9,2,1,0x24,1,1]))
                (root/'messages/2.pdu').write_text(second+'\n');self.assertEqual(store.ingest().messages,0)
                (root/'messages/1.pdu').write_text(first+'\n');self.assertEqual(store.ingest().messages,1)
                self.assertEqual(len(store.list()),1)
                self.assertEqual(store.list()[0]['body'],expected)
                store.close()


if __name__ == "__main__":
    unittest.main()

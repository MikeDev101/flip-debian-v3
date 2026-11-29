"""Voicemail indications, type-0 and port-addressed SMS: what stock keeps out of the inbox.
Run from a tree with patch 0001 applied:  python3 -I tools/telephony/sms/patches/test_sms_indications.py"""
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "build/rootfs-overlay/usr/local/lib/flip"))
sys.path.insert(0, str(ROOT / "tools/telephony"))
import sms_pdu
from message_store import MessageStore

ADDRESS = bytes.fromhex("0A912143658709")      # synthetic +1234567890
STAMP = bytes.fromhex("62115132030000")


def deliver(pid=0, dcs=4, header=b"", body=b"hi", first=4):
    """SMS-DELIVER with 8-bit/UCS2 user data (length in octets), or a ready GSM7 body when dcs is 7-bit."""
    data = (bytes([len(header)]) + header if header else b"") + body
    if header:
        first |= 0x40
    seven_bit = dcs & 0xC0 == 0 and (dcs >> 2) & 3 == 0 or dcs & 0xF0 in (0xC0, 0xD0) or dcs & 0xF4 == 0xF0
    if seven_bit:
        data += bytes(-len(data) % 7)             # whole groups of 8 septets; padding decodes as '@'
    length = len(data) * 8 // 7 if seven_bit else len(data)
    return (bytes([0, first]) + ADDRESS + bytes([pid, dcs]) + STAMP + bytes([length]) + data).hex()


def setUpModule():
    if "mwi" not in sms_pdu.decode_pdu(deliver()):
        raise unittest.SkipTest("patch 0001-sms-indications is not applied to this tree")


class Decoder(unittest.TestCase):
    def test_plain_message_unchanged(self):
        d = sms_pdu.decode_pdu(deliver())
        self.assertEqual((d["kind"], d["mwi"], d["flash"], d["pid"]), ("message", None, False, 0))

    def test_dcs_discard_group_sets_and_clears(self):
        on = sms_pdu.decode_pdu(deliver(dcs=0xC8, body=b""))
        self.assertEqual((on["kind"], on["mwi"]), ("indicator", dict(waiting=True, count=-1, store=False)))
        off = sms_pdu.decode_pdu(deliver(dcs=0xC0, body=b""))
        self.assertEqual((off["kind"], off["mwi"]), ("indicator", dict(waiting=False, count=0, store=False)))

    def test_dcs_store_groups_keep_the_text(self):
        for dcs in (0xD8, 0xE8):
            d = sms_pdu.decode_pdu(deliver(dcs=dcs, body=b"\x00A" if dcs == 0xE8 else b"\xC8\x34"))
            self.assertEqual((d["kind"], d["mwi"]["waiting"], d["mwi"]["store"]), ("message", True, True))

    def test_other_indication_types_are_not_voicemail(self):
        for kind in (1, 2, 3):                      # fax, e-mail, other
            self.assertIsNone(sms_pdu.decode_pdu(deliver(dcs=0xC8 | kind, body=b""))["mwi"])

    def test_udh_indication_carries_the_count_and_overrides_dcs(self):
        d = sms_pdu.decode_pdu(deliver(header=bytes([1, 2, 0x00, 3])))
        self.assertEqual((d["kind"], d["mwi"]), ("indicator", dict(waiting=True, count=3, store=False)))
        d = sms_pdu.decode_pdu(deliver(header=bytes([1, 2, 0x80, 0])))
        self.assertEqual((d["kind"], d["mwi"]), ("message", dict(waiting=False, count=0, store=True)))
        d = sms_pdu.decode_pdu(deliver(dcs=0xC8, header=bytes([1, 2, 0x00, 5]), body=b""))
        self.assertEqual(d["mwi"]["count"], 5)
        self.assertIsNone(sms_pdu.decode_pdu(deliver(header=bytes([1, 2, 0x02, 4])))["mwi"])   # e-mail

    def test_type0_and_ports_and_flash(self):
        self.assertEqual(sms_pdu.decode_pdu(deliver(pid=0x40))["kind"], "type0")
        self.assertEqual(sms_pdu.decode_pdu(deliver(header=bytes([5, 4, 0x3F, 0x4E, 0, 0])))["kind"], "data")
        self.assertEqual(sms_pdu.decode_pdu(deliver(header=bytes([5, 4, 0x0B, 0x84, 0x23, 0xF0])))["kind"], "wap")
        self.assertTrue(sms_pdu.decode_pdu(deliver(dcs=0x14))["flash"])
        self.assertTrue(sms_pdu.decode_pdu(deliver(dcs=0xF4))["flash"])
        self.assertFalse(sms_pdu.decode_pdu(deliver(dcs=0x15))["flash"])
        self.assertFalse(sms_pdu.decode_pdu(deliver(dcs=0x04))["flash"])

    def test_type0_wins_over_wap_voicemail_and_unsupported_alphabet(self):
        for pdu in (deliver(pid=0x40,header=bytes([5,4,0x0B,0x84,0x23,0xF0])),
                    deliver(pid=0x40,dcs=0xC8,body=b""),
                    deliver(pid=0x40,dcs=0x80)):
            decoded=sms_pdu.decode_pdu(pdu)
            self.assertEqual(decoded['kind'],'type0')
            self.assertIsNone(decoded['mwi'])


class Store(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-sms-ind-")
        self.root = Path(self.directory.name)
        (self.root / "messages").mkdir()
        self.store = MessageStore(self.root)
        self.number = 0

    def tearDown(self):
        self.directory.cleanup()

    def receive(self, pdu):
        self.number += 1
        (self.root / "messages" / f"{self.number:04d}.pdu").write_text(pdu + "\n")
        return self.store.ingest().messages             # complete messages stored

    def test_indicator_updates_state_without_inbox_rows(self):
        self.assertEqual(self.store.voicemail(), 0)
        self.assertEqual(self.receive(deliver(header=bytes([1, 2, 0x00, 2]))), 0)
        self.assertEqual((self.store.voicemail(), self.store.list()), (2, []))
        self.assertEqual(self.receive(deliver(dcs=0xC8, body=b"")), 0)
        self.assertEqual(self.store.voicemail(), -1)
        self.assertEqual(MessageStore(self.root).voicemail(), -1)            # persisted
        self.assertEqual(self.receive(deliver(dcs=0xC0, body=b"")), 0)
        self.assertEqual((self.store.voicemail(), self.store.list()), (0, []))
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM raw_pdus WHERE kind='indicator'").fetchone()[0], 3)

    def test_store_type_indication_is_also_a_text(self):
        done = self.receive(deliver(dcs=0xE8, body="1 new".encode("utf-16-be")))
        self.assertEqual((done, self.store.voicemail(), self.store.list()[0]["body"]), (1, -1, "1 new"))

    def test_type0_and_data_never_reach_the_inbox_or_notify(self):
        self.assertEqual(self.receive(deliver(pid=0x40)), 0)
        self.assertEqual(self.receive(deliver(header=bytes([5, 4, 0x3F, 0x4E, 0, 0]))), 0)
        self.assertEqual(self.receive(deliver(header=bytes([0, 3, 7, 2, 1, 5, 4, 0x3F, 0x4E, 0, 0]))), 0)  # multipart data
        self.assertEqual(self.store.list(), [])
        self.assertEqual(not list((self.root / "messages").glob("*.pdu")), True)   # spool consumed (acked already)
        self.assertEqual(self.receive(deliver()), 1)                                # normal traffic unaffected

    def test_silent_ping_cannot_set_voicemail_or_create_wap_message(self):
        self.receive(deliver(header=bytes([1,2,0,2])))
        self.assertEqual(self.store.voicemail(),2)
        self.assertEqual(self.receive(deliver(pid=0x40,dcs=0xC0,body=b"")),0)
        self.assertEqual(self.receive(deliver(pid=0x40,header=bytes([5,4,0x0B,0x84,0x23,0xF0]))),0)
        self.assertEqual(self.store.voicemail(),2)
        self.assertEqual(self.store.list(),[])

    def test_voicemail_file_is_private_and_leaves_no_temporary_files(self):
        import stat
        self.receive(deliver(header=bytes([1,2,0,3])))
        # the radio user's file (radio/voicemail; the RIL's bridge writes it too: docs/platform/privileges.md)
        self.assertEqual(stat.S_IMODE((self.root/'radio'/'voicemail').stat().st_mode),0o640)   # radio's; the GUI (group radio) reads it
        self.assertEqual(stat.S_IMODE((self.root/'radio').stat().st_mode),0o750)
        self.assertEqual(list(self.root.glob('**/.voicemail-*')),[])

    def test_damaged_state_file_reads_as_none(self):
        (self.root / "radio").mkdir(exist_ok=True); (self.root / "radio" / "voicemail").write_text("junk\n")
        self.assertEqual(self.store.voicemail(), 0)


if __name__ == "__main__":
    unittest.main()

"""usage: python3 -I tools/telephony/cellbroadcast/test_cb_pdu.py   (synthetic broadcasts only)"""
import random
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cb_pdu as P  # noqa: E402
import cell_broadcast as C  # noqa: E402


def pack7(text):
    codes = []
    for ch in text:
        if ch in P.GSM7:
            codes.append(P.GSM7.index(ch))
        else:
            codes += [0x1B, {v: k for k, v in P.GSM7_EXT.items()}[ch]]
    out, acc, bits = bytearray(), 0, 0
    for c in codes:
        acc |= c << bits
        bits += 7
        while bits >= 8:
            out.append(acc & 0xFF)
            acc >>= 8
            bits -= 8
    if bits:
        out.append(acc & 0xFF)
    return bytes(out)


def fill7(text):
    return pack7(text + "\r" * 93)[:82]       # networks pad 7-bit pages with CR septets


def fill16(prefix, text):
    return (prefix + text.encode("utf-16-be") + "\r".encode("utf-16-be") * 41)[:82]


def gsm_page(serial, msg_id, dcs, page, pages, body):
    return bytes([serial >> 8, serial & 0xFF, msg_id >> 8, msg_id & 0xFF, dcs, page << 4 | pages]) + body[:82]


def serial_of(scope, code, update):
    return scope << 14 | code << 4 | update


class Parse(unittest.TestCase):
    def test_gsm7_single_page_language_and_ext(self):
        m = P.Assembler().add(gsm_page(serial_of(1, 5, 0), 0x1112, 0x01, 1, 1, fill7("Presidential test [ok] €5")))
        self.assertEqual((m["msg_id"], m["language"], m["text"], m["geo_scope"]), (0x1112, "en", "Presidential test [ok] €5", 1))

    def test_ucs2_with_language_prefix(self):
        m = P.Assembler().add(gsm_page(serial_of(3, 9, 1), 0x0397, 0x11, 1, 1, fill16(pack7("he")[:2], "בדיקה")))
        self.assertEqual((m["text"], m["language"]), ("בדיקה", "he"))

    def test_multipage_out_of_order_and_location_key(self):
        asm = P.Assembler()
        a, b = "A" * 93, "second page"
        s = serial_of(1, 7, 0)
        p2 = gsm_page(s, 0x1113, 0x0F, 2, 2, fill7(b))
        self.assertIsNone(asm.add(p2, "311480", 1, 1, 0))
        self.assertIsNone(asm.add(gsm_page(s, 0x1113, 0x0F, 1, 2, fill7(a)), "310260", 1, 1, 1))  # other PLMN: separate
        m = asm.add(gsm_page(s, 0x1113, 0x0F, 1, 2, fill7(a)), "311480", 2, 2, 2)              # PLMN scope: lac ignored
        self.assertEqual(m["text"], a + b)

    def test_umts_format(self):
        pages = [pack7("UMTS page one "), pack7("and two\r")]   # 7 spare bits -> CR fill (23.038)
        pdu = bytes([1, 0x11, 0x15, 0x40, 0x10, 0x0F, 2])
        for p in pages:
            pdu += p + b"\x00" * (82 - len(p)) + bytes([len(p)])
        m = P.Assembler().add(pdu)
        self.assertEqual((m["format"], m["msg_id"], m["text"]), ("umts", 0x1115, "UMTS page one and two"))

    def test_etws_primary(self):
        pdu = bytes([0x30, 0x00, 0x11, 0x02, (2 << 1) | 1, 0x80]) + bytes(50)
        m = P.Assembler().add(pdu)
        self.assertTrue(m["etws_primary"])
        self.assertEqual((m["warning_type"], m["emergency_user_alert"], m["popup"]), ("earthquake-tsunami", True, True))

    def test_malformed_never_raises(self):
        rnd = random.Random(1)
        asm = P.Assembler()
        for _ in range(5000):
            n = rnd.choice([0, 3, 6, 40, 56, 57, 88, 89, 90, 200, 1300])
            asm.add(bytes(rnd.getrandbits(8) for _ in range(n)), "001", 1, 1, 0)
        self.assertLessEqual(len(asm.pending), P.MAX_PENDING)


class Duplicates(unittest.TestCase):
    def msg(self, scope, update=0, mid=0x1113):
        return P.Assembler().add(gsm_page(serial_of(scope, 3, update), mid, 0x01, 1, 1, fill7("x")))

    def test_rules(self):
        d = P.Dedup()
        self.assertFalse(d.seen(self.msg(1), "311480", 1, 1, 0))
        self.assertTrue(d.seen(self.msg(1), "311480", 9, 9, 10))       # PLMN-wide: other cell same PLMN = dup
        self.assertFalse(d.seen(self.msg(1, update=1), "311480", 1, 1, 20))  # update number changed = new
        self.assertFalse(d.seen(self.msg(1), "310260", 1, 1, 30))      # other PLMN = new
        self.assertFalse(d.seen(self.msg(3), "311480", 1, 1, 0))
        self.assertFalse(d.seen(self.msg(3), "311480", 1, 2, 5))       # cell-wide: other cell = new
        self.assertFalse(d.seen(self.msg(2), "311480", 1, 1, 0))
        self.assertTrue(d.seen(self.msg(2), "311480", 1, 7, 5))        # LA-wide: same LAC = dup
        self.assertFalse(d.seen(self.msg(1), "311480", 1, 1, P.DEDUP_TTL + 1))  # expired


class Category(unittest.TestCase):
    def test_by_country(self):
        us = C.for_network(C.load(), "311", "480")
        self.assertEqual(P.category(0x1112, us), "cmas_presidential_alerts")
        self.assertEqual(P.category(0x1120, us), "cmas_alert_extreme")
        self.assertEqual(P.category(0x111C, us), "required_monthly_test")
        il = C.for_network(C.load(), "425", "01")
        self.assertEqual(P.category(0x0398, il), "cmas_alerts_severe")
        self.assertIsNone(P.category(0x0050, us))


if __name__ == "__main__":
    unittest.main(verbosity=1)

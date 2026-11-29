"""flip-rild ETWS primary notification wiring: URC 3010 becomes the stock 56-byte page.
  python3 -I tools/telephony/cellbroadcast/patches/test_rild_etws.py"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_rild_alerts as base

ROOT = base.ROOT


def setUpModule():
    if not (ROOT / "build/tools/rild-etws.h").exists():
        raise unittest.SkipTest("patch 0002-rild-etws is not applied to this tree")


class Etws(base.Alerts):
    def pages(self):
        return sorted(bytes.fromhex(f.read_text().strip()) for f in self.inbox.glob("*.cb"))

    def test_notification_becomes_the_stock_primary_page(self):
        import cb_pdu
        self.start()
        # earthquake, emergency user alert + popup; message id 0x1100; serial 0x3001; no security information
        self.request("AT+TESTETWS=%d,%d,%d" % (0x0180, 0x1100, 0x3001))
        (page,) = self.pages()
        self.assertEqual(page, bytes.fromhex("300111000180") + bytes(50))
        header = cb_pdu.parse(page)
        self.assertEqual((header["etws_primary"], header["warning_type"], header["msg_id"], header["serial"],
                          header["emergency_user_alert"], header["popup"]),
                         (True, "earthquake", 0x1100, 0x3001, True, True))
        self.assertIn("+FLIPALERT: page stored", self.events())

    def test_security_information_is_copied_and_bounded(self):
        self.start()
        self.request("AT+TESTETWS=%d,%d,%d,%s" % (0x0380, 0x1101, 0x3002, "AB" * 50))
        self.request("AT+TESTETWS=%d,%d,%d,%s" % (0x0380, 0x1101, 0x3003, "CD" * 70))   # over-long: 50 bytes kept
        self.request("AT+TESTETWS=%d,%d,%d,%s" % (0x0380, 0x1101, 0x3004, "EFzz"))        # stops at the bad digit
        pages = self.pages()
        self.assertEqual([len(p) for p in pages], [56, 56, 56])
        self.assertEqual(pages[0], bytes.fromhex("300211010380") + b"\xAB" * 50)
        self.assertEqual(pages[1], bytes.fromhex("300311010380") + b"\xCD" * 50)
        self.assertEqual(pages[2], bytes.fromhex("300411010380") + b"\xEF" + bytes(49))

    def test_values_are_truncated_to_sixteen_bits_as_on_stock(self):
        self.start()
        self.request("AT+TESTETWS=%d,%d,%d" % (0x10580, 0x21102, 0x7FFF3005))
        self.assertEqual(self.pages()[0][:6], bytes.fromhex("300511020580"))

    def test_malformed_notification_is_refused(self):
        self.start()
        self.request("AT+TESTETWS=short")
        self.assertEqual(self.pages(), [])
        self.assertIn("ERROR ETWS notification malformed", self.events())

    def test_primary_alert_reaches_history_once(self):
        import alerts
        self.start()
        for _ in range(2):                                                # network repeats the same warning
            self.request("AT+TESTETWS=%d,%d,%d" % (0x0380, 0x1101, 0x3006))
        new = alerts.process(self.inbox, Path(self.directory.name) / "absent.json")
        self.assertEqual([a["category"] for a in new], ["etws_alerts"])
        self.assertIsNotNone(new[0].get("etws"))


for name in [n for n in dir(base.Alerts) if n.startswith("test_")]:      # inherited cases run in their own file
    setattr(Etws, name, None)

if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0]])

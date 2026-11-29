"""usage: python3 -I tools/telephony/mms/test_carrier_rules.py   (synthetic URLs only)"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import carrier_rules as cr  # noqa: E402

T = cr.load()
LOC = "http://mms.example.test/get?id="


class Rules(unittest.TestCase):
    def test_verizon_family_appends_tid_and_reports_to_location(self):
        for cid, op in ((1839, "311480"), (None, "311480"), (2641, "311480"), (None, "311012"), (1952, "311580")):
            r = cr.for_carrier(T, cid, op)
            self.assertEqual(cr.retrieval_url(LOC, "T123", r), LOC + "T123", (cid, op))
            self.assertEqual(cr.report_url("http://mmsc/", LOC + "T123", r), LOC + "T123")

    def test_others_unchanged(self):
        for op in ("310260", "310410", "23415", "99999"):
            r = cr.for_carrier(T, None, op)
            self.assertEqual(cr.retrieval_url(LOC, "T1", r), LOC)
            self.assertEqual(cr.report_url("http://mmsc/", LOC, r), "http://mmsc/")

    def test_only_trailing_equals_triggers(self):
        r = cr.for_carrier(T, 1839, "311480")
        self.assertEqual(cr.retrieval_url("http://h/x?id=5", "T1", r), "http://h/x?id=5")
        self.assertEqual(cr.retrieval_url(LOC, "", r), LOC)

    def test_table_sweep_has_sane_values(self):
        self.assertGreaterEqual(len(T["by_carrier_id"]), 90)
        for key, e in list(T["by_carrier_id"].items()) + list(T["by_mccmnc"].items()):
            if "maxMessageSize" in e:
                self.assertTrue(10000 <= e["maxMessageSize"] <= 10 * 1024 * 1024, key)
        self.assertEqual(cr.for_carrier(T, None, "311480")["maxMessageSize"], 1258291)
        self.assertEqual(cr.for_carrier(T, None, "99999")["maxMessageSize"], 307200)   # AOSP default


if __name__ == "__main__":
    unittest.main(verbosity=1)

"""python3 -I tools/telephony/datafail/test_cme_cause.py"""
import importlib.util
from pathlib import Path
import subprocess
import sys
import unittest

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True   # a cached copy with the same size and second would hide an edit to the tool
spec = importlib.util.spec_from_file_location("cme_cause", HERE / "cme_cause.py")
cme = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cme)


class Classify(unittest.TestCase):
    def test_the_recorded_line_is_a_network_reject_33(self):
        ril, text = cme.classify(0x85)
        self.assertEqual(ril, 33)
        self.assertTrue(text.startswith("NETWORK"))

    def test_a_stored_block_also_gives_33_but_is_local(self):
        ril, text = cme.classify(0x1221)
        self.assertEqual(ril, 33)
        self.assertTrue(text.startswith("LOCAL"))
        self.assertIn("no request was sent", text)

    def test_verizon_table_causes_are_local_and_have_no_ril_number_in_the_pam_range(self):
        for value, word in ((0x1302, "not present"), (0x1303, "pending"), (0x130C, "class 1 and class 2"), (0x1311, "in use")):
            ril, text = cme.classify(value)
            self.assertIsNone(ril, hex(value))
            self.assertTrue(text.startswith("LOCAL") and word in text, text)

    def test_data_manager_blocks_are_local(self):
        ril, text = cme.classify(0x1703)
        self.assertIsNone(ril)
        self.assertTrue(text.startswith("LOCAL") and "no request was sent" in text and "retry" in text, text)
        for value, word in ((0x1704, "address type"), (0x1705, "initial attach"), (0x1706, "deactivated")):
            self.assertTrue(cme.classify(value)[1].startswith("LOCAL") and word in cme.classify(value)[1])

    def test_range_edges_follow_the_stock_converter(self):
        self.assertEqual(cme.classify(0xC01)[0], 1)
        self.assertEqual(cme.classify(0xC71)[0], 0x71)
        self.assertEqual(cme.classify(0xD21), (33, "network reject (LTE ESM cause #33), raw cause passed through"))
        self.assertEqual(cme.classify(0xDFE)[0], 0xFE)
        self.assertEqual(cme.classify(101)[0], 1)
        self.assertFalse(cme.classify(132)[1].startswith("NETWORK"))   # only 133 was traced to the network
        self.assertEqual(cme.classify(199)[0], 99)
        self.assertIsNone(cme.classify(100)[0])
        self.assertIsNone(cme.classify(200)[0])
        self.assertEqual(cme.classify(0x12C8)[0], 200)
        self.assertEqual(cme.classify(5752)[0], None)
        self.assertIn("data-settings", cme.classify(5752)[1])
        self.assertIn("not a data failure", cme.classify(0)[1])

    def test_command_reads_hex_from_log_lines(self):
        log = ("E/RmcDcCommon: [0][convertFailCauseToRilStandard] CME CAUSE: 85\n"
               "noise CME CAUSE : 12\n"
               "E/RmcDcCommon: [0][convertFailCauseToRilStandard] CME CAUSE: 1221\n")
        run = subprocess.run([sys.executable, "-I", str(HERE / "cme_cause.py")], input=log, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0)
        lines = run.stdout.splitlines()
        self.assertEqual(len(lines), 2)
        self.assertTrue(lines[0].startswith("CME CAUSE 85 = 133: NETWORK") and lines[0].endswith("[RIL cause 33]"), lines[0])
        self.assertTrue(lines[1].startswith("CME CAUSE 1221 = 4641: LOCAL"), lines[1])
        none = subprocess.run([sys.executable, "-I", str(HERE / "cme_cause.py")], input="nothing here\n", capture_output=True, text=True)
        self.assertEqual(none.returncode, 1)
        self.assertEqual(none.stdout, "")


if __name__ == "__main__":
    unittest.main()

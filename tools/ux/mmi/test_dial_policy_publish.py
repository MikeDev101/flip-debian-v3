"""Every shipped carrier value of the two dial-policy lists, through the real publisher
(carrier_runtime.dial_policy) and the real C reader (dial_policy.c): what stock ships is what the dialer gets.
python3 -I tools/ux/mmi/test_dial_policy_publish.py"""
import importlib.machinery
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
STOCK = ROOT / "tools/telephony/carrierconfig/stock"
runtime = importlib.machinery.SourceFileLoader(
    "carrier_runtime_for_dial_policy", str(ROOT / "build/rootfs-overlay/usr/local/lib/flip/carrier_runtime.py")).load_module()
KEYS = ("mmi_two_digit_number_pattern_string_array", "feature_access_codes_string_array")


def shipped():
    """{file name: {key: [strings]}} for every stock carrier file that sets either key."""
    found = {}
    for path in sorted(STOCK.rglob("*.xml")):
        text = path.read_text(errors="replace")
        for key in KEYS:
            for match in re.finditer(r'<string-array name="%s"[^>]*?(?:/>|>(.*?)</string-array>)' % key, text, re.S):
                found.setdefault(str(path.relative_to(STOCK)), {})[key] = re.findall(r'<item value="([^"]*)"', match.group(1) or "")
    return found


class Publish(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="dial-policy-")
        cls.reader = Path(cls.tmp.name) / "reader"
        subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(cls.reader),
                        str(HERE / "test_dial_policy.c"), str(HERE / "dial_policy.c"), str(HERE / "mmi.c")], check=True)
        cls.shipped = shipped()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def read(self, text):
        path = Path(self.tmp.name) / "dial-policy"
        path.write_text(text)
        run = subprocess.run([str(self.reader), "dump", str(path)], capture_output=True, text=True)
        if run.returncode:
            return None
        two, codes = run.stdout.split("\n")[:2]
        return two.split(), codes.split()

    def test_the_stock_data_is_there_and_has_the_values_this_was_designed_for(self):
        self.assertGreaterEqual(len(self.shipped), 30)
        two = {tuple(v[KEYS[0]]) for v in self.shipped.values() if KEYS[0] in v}
        codes = {tuple(v[KEYS[1]]) for v in self.shipped.values() if KEYS[1] in v}
        self.assertIn(("92", "93", "94", "95", "96"), two)
        self.assertIn(("23", "230"), codes)
        self.assertEqual(max(len(v) for v in two), 22)
        self.assertEqual(max(len(v) for v in codes), 3)
        def find(node, key):
            if isinstance(node, dict):
                for name, value in node.items():
                    if name == key:
                        yield value
                    else:
                        yield from find(value, key)
            elif isinstance(node, list):
                for value in node:
                    yield from find(value, key)
        defaults = json.loads((STOCK / "defaults.json").read_text())
        self.assertEqual(list(find(defaults, KEYS[0])), [[]])        # framework default: one entry, an empty list
        self.assertEqual(list(find(defaults, KEYS[1])), [None])      # and no feature codes

    def test_every_shipped_value_reaches_the_dialer_unchanged(self):
        for name, values in self.shipped.items():
            with self.subTest(carrier=name):
                text = runtime.dial_policy(values)
                self.assertLessEqual(len(text.encode()), 256)
                got = self.read(text)
                self.assertIsNotNone(got, text)
                self.assertEqual(got[0], values.get(KEYS[0], []))     # nothing dropped, nothing reordered
                self.assertEqual(got[1], values.get(KEYS[1], []))
                for entry in values.get(KEYS[0], []):
                    self.assertRegex(entry, r"^[0-9*#]{1,2}$")       # exact strings, no pattern syntax anywhere in the data
                for entry in values.get(KEYS[1], []):
                    self.assertRegex(entry, r"^[0-9]{2,3}$")

    def test_defaults_and_the_limits_agree_between_publisher_and_reader(self):
        self.assertEqual(self.read(runtime.dial_policy({})), ([], []))
        self.assertEqual(self.read(runtime.dial_policy({KEYS[0]: [], KEYS[1]: None})), ([], []))
        full = {KEYS[0]: ["%02d" % i for i in range(32)], KEYS[1]: ["%03d" % i for i in range(16)]}
        text = runtime.dial_policy(full)
        self.assertLessEqual(len(text.encode()), 256)                # the largest policy the publisher can make fits the reader
        self.assertEqual(self.read(text), (full[KEYS[0]], full[KEYS[1]]))
        self.assertEqual(runtime.DIAL_POLICY_LIMITS, (32, 16))
        header = (HERE / "dial_policy.h").read_text()
        self.assertIn("#define DIAL_POLICY_TWO_MAX 32", header); self.assertIn("#define DIAL_POLICY_FAC_MAX 16", header)
        self.assertIsNone(self.read(text + "x\n"))                   # the reader is the strict one
        self.assertIsNone(self.read(""))


if __name__ == "__main__":
    unittest.main()

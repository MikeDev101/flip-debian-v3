"""Differential test: the hand-written matcher in mmi.c against the stock regular expression itself
(GsmMmiCode.sPatternSuppService, copied from this phone's telephony-common), over every string of a small
alphabet up to a length plus random longer ones. Groups, not only match/no match.
python3 -I tools/ux/mmi/test_mmi_regex.py"""
import itertools
import random
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
STOCK = re.compile(r"((\*|#|\*#|\*\*|##)(\d{2,3})(\*([^*#]*)(\*([^*#]*)(\*([^*#]*)(\*([^*#]*))?)?)?)?#)(.*)")
KNOWN = {"30", "31", "76", "77", "300", "21", "67", "61", "62", "002", "004", "43", "33", "331", "332", "35", "351",
         "330", "333", "353", "03", "04", "042", "05", "052"}
ACTIONS = {"*": 1, "#": 2, "*#": 3, "**": 4, "##": 5}


def expected(dial):
    """What stock does with DIAL when idle with no carrier lists (newFromDialString + processCode)."""
    m = STOCK.fullmatch(dial)
    if m:
        number = m.group(12) or ""
        if number and dial.endswith("#"): return f"3|0||||||{dial}"
        code = m.group(3); fields = [m.group(n) or "" for n in (5, 7, 9, 11)]
        if any(len(f) > 48 for f in fields): return "refused"
        if code not in KNOWN: return f"3|0||||||{m.group(1)}"
        action = ACTIONS[m.group(2)]
        kind = 1 if code == "31" and number and action in (1, 2) else 2
        return f"{kind}|{action}|{code}|{'|'.join(fields)}|{number}"
    if dial.endswith("#"): return f"3|0||||||{dial}"
    if len(dial) <= 2 and not (len(dial) == 2 and dial[0] == "1"): return f"3|0||||||{dial}"
    return f"0|0||||||{dial}"


class Differential(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="flip-mmi-")
        cls.binary = Path(cls.tmp.name) / "mmi"
        subprocess.run(["cc", "-std=c11", "-O1", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", "-o", str(cls.binary),
                        str(HERE / "test_mmi.c"), str(HERE / "mmi.c")], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def compare(self, strings):
        out = subprocess.run([str(self.binary), "lines"], input="\n".join(strings) + "\n", capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertEqual(len(out), len(strings))
        wrong = [(s, got, expected(s)) for s, got in zip(strings, out) if got != expected(s)]
        self.assertEqual(wrong[:5], [], f"{len(wrong)} of {len(strings)} differ")

    def test_every_string_up_to_seven_characters(self):
        strings = ["".join(p) for n in range(1, 8) for p in itertools.product("*#12+", repeat=n)]
        self.assertGreater(len(strings), 90000); self.compare(strings)

    def test_service_shaped_strings_with_every_code_and_field_count(self):
        strings = []
        for action in list(ACTIONS) + ["***", "#*", ""]:
            for code in sorted(KNOWN) + ["1", "99", "123", "1234", "0", "00", "777"]:
                for fields in range(0, 6):
                    for tail in ("", "5550100", "5550100#", "#", "*"):
                        strings.append(action + code + "".join(f"*{'9' * k}" for k in range(fields)) + "#" + tail)
        self.compare(strings)

    def test_random_longer_strings(self):
        rng = random.Random(22030)
        strings = ["".join(rng.choice("*#0123456789+*#") for _ in range(rng.randint(8, 60))) for _ in range(40000)]
        self.compare(strings)


if __name__ == "__main__":
    unittest.main()

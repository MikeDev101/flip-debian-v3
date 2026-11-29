"""The Calculator page on the real ARM interface (qemu): opened from the Menu grid, stock's key map (digits, * point,
# plus-minus, Up minus, Down plus, Left divide, Right multiply, OK equals), Clear and Clear All on the softkeys, Back
leaves; the numbers come from tools/ux/calculator (tested there against the stock formatter)."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
OPEN = "28:900,105:400,3,28:900"                # Menu, its second page (Left wraps to it), the second place
MINUS = "−"


def run(keys, seconds="7"):
    with tempfile.TemporaryDirectory(prefix="calculator-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir()
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        lines = [i.get("text", "") for i in final["items"]               # the page's lines, under the status bar
                 if i["kind"] == "text" and not i.get("role") and i["box"][1] >= 36]
        roles = {i["role"]: i.get("text") for i in final["items"] if i.get("role")}
        return final.get("page", {}).get("title"), lines[:3], roles


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Calculator(unittest.TestCase):
    def test_opens_from_the_menu_with_stock_softkeys(self):
        title, lines, roles = run(OPEN, "5")
        self.assertEqual(title, "Calculator"); self.assertEqual(lines[0], "0")
        self.assertEqual((roles.get("soft-left"), roles.get("soft-middle"), roles.get("soft-right")), ("Clear All", "=", "Back"))
        _, _, roles = run(OPEN + ",2:600", "5")
        self.assertEqual(roles.get("soft-right"), "Erase")                # stock's Clear, in our right-key role

    def test_every_key(self):
        _, lines, _ = run(OPEN + ",2,3,108,4,11,28:600")                 # 12 Down 30 OK
        self.assertEqual(lines, ["12", "+ 30", "= 42"])
        _, lines, _ = run(OPEN + ",8,103,4,28:600")                       # 7 Up 3
        self.assertEqual(lines, ["7", MINUS + " 3", "= 4"])
        _, lines, _ = run(OPEN + ",8,105,3,28:600")                       # 7 Left 2
        self.assertEqual(lines, ["7", "÷ 2", "= 3.5"])
        _, lines, _ = run(OPEN + ",2,3,4,5,6,7,8,106,9,28:600")           # 1234567 Right 8
        self.assertEqual(lines, ["1,234,567", "× 8", "= 9,876,536"])
        _, lines, _ = run(OPEN + ",522,6,523:600")                        # * 5 #: -0.5
        self.assertEqual(lines[0], MINUS + "0.5")

    def test_clear_clear_all_and_back(self):
        _, lines, _ = run(OPEN + ",2,3,4,48:600")                         # 123 Erase
        self.assertEqual(lines[0], "12")
        _, lines, _ = run(OPEN + ",2,3,108,4,28,139:600")                 # 12 + 3 = Clear All
        self.assertEqual(lines[0], "0"); self.assertEqual(lines[1:], ["", ""])
        title, _, _ = run(OPEN + ",158:800")
        self.assertEqual(title, "Menu")
        title, _, _ = run(OPEN + ",48:800")                                # nothing to erase: the right key is Back
        self.assertEqual(title, "Menu")


if __name__ == "__main__":
    unittest.main()

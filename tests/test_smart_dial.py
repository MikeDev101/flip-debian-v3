"""Smart dial on the real ARM interface (stock Dialer's dial-pad search): under the number being typed, the
contacts whose name the digits spell on the keypad or whose number holds them; Down reaches them; OK or Call on
one puts its number in the field and calls it. The fixtures' contacts are fictional (555-01xx)."""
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
DIGIT = {str(d): str(d + 1) for d in range(1, 10)} | {"0": "11"}          # key codes of the digit keys
DOWN, UP, OK, CALL, STAR = "108", "103", "28", "231", "522"
CALL_MARK = "\uf095"                                   # LV_SYMBOL_CALL: the row calls that number


def typed(digits):
    return ",".join(DIGIT[d] + ":300" for d in digits)


def run(keys):
    with tempfile.TemporaryDirectory(prefix="smart-dial-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="8", FLIPUI_KEYSCRIPT=keys + ",0:400",
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        items = final["items"]
        at = next((n for n, i in enumerate(items) if i.get("kind") == "field"), None)       # the number being typed
        field = items[at].get("text", "") if at is not None else ""
        text = lambda i: i.get("kind") == "text" and i.get("text") and i.get("role") is None
        under = [i["text"] for i in items[at + 1:] if text(i)] if at is not None else []    # mark, name, number, ...
        marks, rows = under[0::3], [t for n, t in enumerate(under) if n % 3]
        if any(mark != CALL_MARK for mark in marks):       # e.g. a Menu-tile marker, which a row draws as its letters
            raise AssertionError(f"a match row's mark is not the call symbol: {marks!r}")
        focused = [i["text"] for i in items if i.get("focused") and (text(i) and i["text"] != CALL_MARK or i.get("kind") == "field")]
        return final["page"]["title"], field, list(zip(rows[0::2], rows[1::2])), focused


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class SmartDial(unittest.TestCase):
    def test_a_name_spelled_on_the_keypad(self):
        title, field, rows, focused = run(typed("2539"))                             # A-L-E-X
        self.assertEqual((title, field), ("Phone", "2539"))
        self.assertEqual(rows, [("Alex Rivera", "+15550100100")])
        self.assertEqual(focused, ["2539"])                                          # typing stays in the number

    def test_digits_of_a_number_and_at_most_three_rows(self):
        _, field, rows, _ = run(typed("55501"))
        self.assertEqual(field, "55501"); self.assertEqual(len(rows), 3)
        for name, number in rows:
            self.assertIn("55501", number); self.assertTrue(name and not name.startswith("+"))
        _, _, rows, _ = run(typed("0100106"))                                        # one contact's own digits
        self.assertEqual([number for _, number in rows], ["+15550100106"])

    def test_nothing_for_no_match_a_service_code_or_an_empty_field(self):
        self.assertEqual(run(typed("9999"))[2], [])
        self.assertEqual(run(STAR + ":300," + typed("21"))[2], [])                   # *21: a service code, not a search
        title, field, rows, _ = run(typed("2") + ",48:400")                          # one digit, erased again
        self.assertEqual((title, rows), ("Phone", []))

    def test_down_reaches_the_rows_and_typing_goes_on_in_the_number(self):
        _, _, rows, focused = run(typed("55501") + f",{DOWN}:400,{DOWN}:400")
        self.assertEqual(focused, list(rows[1]))                                     # the second row
        _, _, rows, focused = run(typed("55501") + f",{DOWN}:400,{DOWN}:400,{UP}:400,{UP}:400")
        self.assertEqual(focused, ["55501"])                                         # and back up into the number
        _, field, rows, focused = run(typed("25") + f",{DOWN}:400," + typed("39"))
        self.assertEqual((field, focused), ("2539", ["2539"])); self.assertEqual(rows, [("Alex Rivera", "+15550100100")])

    def test_ok_or_call_on_a_row_calls_its_number_and_on_the_field_the_digits_typed(self):
        for key in (OK, CALL):
            with self.subTest(key=key):
                _, field, _, _ = run(typed("2539") + f",{DOWN}:400,{key}:1200")
                self.assertEqual(field, "+15550100100")                              # the contact's number is what is called
                _, field, _, _ = run(typed("2539") + f",{key}:1200")
                self.assertEqual(field, "2539")                                      # not on a row: the digits as typed


if __name__ == "__main__":
    unittest.main()

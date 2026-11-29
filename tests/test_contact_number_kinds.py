"""The contact page says what kind each number is (screen review B12; stock's contact card labels them): the number
and under it Mobile, Home, Work or Other, as the editor names its fields. OK or Call on a row calls that number.
The real ARM interface; the contact is fictional (555-01xx)."""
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
CONTACTS, OK, CALL, DOWN, LEFT = "138:600", "28:900", "231:1200", "108:300", "139:900"
NUMBERS = (("m", "+15550100100", "Mobile"), ("h", "+15550100200", "Home"), ("w", "+15550100300", "Work"), ("o", "+15550100400", "Other"))
STORE = "FLIPCONTACTS 1\nN 2\nC 1\t0\tAlex Rivera\talex@example.invalid\t\t" + "|".join(f"{t}:{n}" for t, n, _ in NUMBERS) + "\n"


def run(keys):
    """(page title, the page's texts, the focused texts, the number field if the page has one)."""
    with tempfile.TemporaryDirectory(prefix="number-kinds-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        (work / "people").write_text(STORE)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="8", FLIPUI_KEYSCRIPT=keys + ",0:500",
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "people"), FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        words = lambda item: item.get("kind") == "text" and item.get("role") is None and len(item.get("text", "")) > 1
        shown = [item["text"] for item in final["items"] if words(item)]
        focused = [item["text"] for item in final["items"] if words(item) and item.get("focused")]
        field = next((item.get("text", "") for item in final["items"] if item.get("kind") == "field"), None)
        boxes = [item["box"] for item in final["items"] if words(item) and item.get("focused")]
        run.visible = all(40 <= box[1] and box[1] + box[3] <= 292 for box in boxes)      # between title and softkeys
        run.centre = next((item.get("text", "") for item in final["items"] if item.get("role") == "soft-middle"), "")
        return final["page"]["title"], shown, focused, field


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class NumberKinds(unittest.TestCase):
    def test_each_number_has_its_kind_under_it(self):
        title, shown, focused, _ = run(CONTACTS + "," + OK)
        self.assertEqual(title, "Contact")
        at = shown.index(NUMBERS[0][1])
        self.assertEqual(shown[at:at + 8], [text for _, number, kind in NUMBERS for text in (number, kind)])
        self.assertEqual(focused, [NUMBERS[0][1], "Mobile"])       # the first number is focused, with its kind
        self.assertEqual(shown[at + 8:at + 10], ["alex@example.invalid", "Email"])       # the address, as a row of the same kind

    def test_down_reaches_the_address_and_ok_does_nothing_there(self):
        """With several numbers the address lies below the page: it takes the focus so that it scrolls into view
        (it could not be reached at all, found with a six-number contact)."""
        downs = ",".join([DOWN] * 4)                               # past the fourth number
        title, _, focused, _ = run(CONTACTS + "," + OK + "," + downs)
        self.assertEqual((title, focused), ("Contact", ["alex@example.invalid", "Email"]))
        self.assertTrue(run.visible)                               # and it is on the screen, above the softkeys
        self.assertEqual(run.centre, "")                           # no action is offered on it
        run(CONTACTS + "," + OK)
        self.assertEqual(run.centre, "Call")                       # (on a number the centre key is Call: the reading works)
        title, _, focused, field = run(CONTACTS + "," + OK + "," + downs + "," + OK)
        self.assertEqual((title, focused, field), ("Contact", ["alex@example.invalid", "Email"], None))

    def test_the_editor_names_its_fields_by_the_same_words(self):
        edit = f"{LEFT},{DOWN},{DOWN},{OK}"                         # Options: Send message, Share, Edit
        title, shown, _, _ = run(CONTACTS + "," + OK + "," + edit)
        self.assertEqual(title, "Edit contact")
        for _, _, kind in NUMBERS:
            self.assertIn(kind, shown)

    def test_ok_or_call_on_a_row_calls_that_number(self):
        for key in (OK, CALL):
            with self.subTest(key=key):
                title, _, _, field = run(CONTACTS + "," + OK + f",{DOWN},{DOWN},{key}")
                self.assertEqual((title, field), ("Phone", NUMBERS[2][1]))       # the third row: the Work number


if __name__ == "__main__":
    unittest.main()

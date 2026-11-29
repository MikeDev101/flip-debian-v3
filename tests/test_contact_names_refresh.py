"""A caller saved from Call history's "Add to contacts" is named in the list at once, the focus still on that call
(found on the phone: the list kept showing the number until it was opened again); a conversation whose
sender is saved from a message's Options has the name as its title at once. The real ARM interface; the fixtures'
people are fictional (555-01xx)."""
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
DOWN, OK, CALL, LEFT, BACK = "108", "28", "231", "139", "158"
HISTORY = f"{CALL}:1200,{LEFT}:1500"                              # Call opens Phone; its left key is History
THIRD = f"{DOWN}:300,{DOWN}:300"                                  # the third call: a number that is no contact
TEST = "9:400,4:400,8:400,9:400"                                  # 8-3-7-8 on the keypad: four letters


def run(keys, nobody=False):
    """The interface driven by KEYS over the preview fixtures (NOBODY: with a contact store that does not exist yet)."""
    with tempfile.TemporaryDirectory(prefix="names-refresh-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="12", FLIPUI_KEYSCRIPT=keys + ",0:600",
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / ("nobody" if nobody else "contacts")), FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=120, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        words = lambda item: item.get("kind") == "text" and item.get("role") is None and len(item.get("text", "")) > 1
        shown = [item["text"] for item in final["items"] if words(item)]
        focused = [item["text"] for item in final["items"] if words(item) and item.get("focused")]
        return final["page"]["title"], shown, focused


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class NamedAtOnce(unittest.TestCase):
    def test_the_fixture_has_a_caller_who_is_no_contact(self):
        title, shown, focused = run(HISTORY + "," + THIRD)
        self.assertEqual(title, "Call history")
        self.assertIn("+15550100199", focused)                     # what the test below relies on
        self.assertNotIn("Test", shown)

    def test_add_to_contacts_names_the_call_and_keeps_the_focus_on_it(self):
        add = f"{LEFT}:1200,{DOWN}:300,{DOWN}:300,{OK}:1500"        # Options: Call, Send message, Add to contacts
        title, shown, focused = run(HISTORY + "," + THIRD + "," + add + "," + TEST + f",{OK}:2500")
        self.assertEqual(title, "Call history")
        self.assertNotIn("+15550100199", shown)                    # named: the number is not what the row says now
        self.assertEqual(focused[1:], ["Nov 16"])                  # and still the focused call, the third
        self.assertRegex(focused[0], r"^[A-Za-z]{4}$")             # by the four letters typed (T9 or multitap)
        self.assertIn("Alex Rivera", shown)                        # the other rows as they were

    def test_back_from_the_editor_without_saving_changes_nothing(self):
        add = f"{LEFT}:1200,{DOWN}:300,{DOWN}:300,{OK}:1500"
        title, shown, focused = run(HISTORY + "," + THIRD + "," + add + f",{BACK}:1500")
        self.assertEqual(title, "Call history")
        self.assertIn("+15550100199", focused)

    def test_a_conversation_takes_the_name_as_its_title(self):
        thread = "30:1500,28:1800"                                 # Messages, the first conversation
        title, _, _ = run(thread, nobody=True)
        self.assertEqual(title, "+15550100100")                    # its sender is no contact: the number is the title
        add = f"{LEFT}:1500,{DOWN}:300,{DOWN}:300,{OK}:1500"        # a message's Options: Reply, Call, Add to contacts
        title, _, _ = run(thread + "," + add + "," + TEST + f",{OK}:2500", nobody=True)
        self.assertRegex(title, r"^[A-Za-z]{4}$")


if __name__ == "__main__":
    unittest.main()

"""Copy and Paste in text fields (not stock: docs/ui/STANDARD.md, "Copy and paste: not in stock"). A field's Options offer
Copy (its whole text) and Paste (the clipboard at the cursor, only while it holds text); a page whose left key is
free gets "Options" with just these, the composer adds them to its own. A message's Options offer Copy text. A
number field takes the dial characters of what is pasted, or says there is no number; the composer's counter
follows a paste. The real ARM interface under qemu-arm, the shared fixtures, synthetic texts and 555-01xx numbers."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
LEFT, OK, DOWN, BACK, MARK = "139:700", "28:700", "108:300", "158:600", "0:300"   # 0: no key, a state dump
NEW_CONTACT = "138:600,139:500,28:700"                         # Contacts, Options, New
NEW_MESSAGE = "30:600,139:500,28:1200"                         # Messages, Options, New
MESSAGE_OPTIONS = "30:600,28:1500,139:1500"                    # Messages, the conversation, the message's Options
COMPOSER_OWN = ["Image", "Video", "File", "Voice note"]        # the composer's own entries, before the field's


def run(keys, draft=None, message=None, seconds="9", extra_env=None, mocks=None, later=None):
    """The screen at each MARK of KEYS (the state dump taken before that key), in order. LATER: (seconds, mocks), answers
    that change while the interface runs."""
    with tempfile.TemporaryDirectory(prefix="copy-paste-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        if draft is not None:
            (work / "mock/flip-message.draft-ui").write_text(draft)
        for name, text in (mocks or {}).items():               # a fixture command's answer, replaced
            (work / "mock" / name).write_text(text)
        if message is not None:
            mid = "1" * 32
            (work / "mock/flip-message.show-ui").write_text(
                f"{mid}\tincoming\tRead\tNov 16, 10:24 AM\t+15550100100\t{message}\n{mid}\tmeta\tsms\t0\t0\t\n")
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys + ",0:600", FLIPUI_STATE_DUMP=str(work / "dump"),
                   FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"), **(extra_env or {}))
        after, changed = later or (0, {})
        timer = threading.Timer(after, lambda: [(work / "mock" / name).write_text(text) for name, text in changed.items()])
        timer.start()
        try:
            subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=120, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL)
        finally:
            timer.cancel()
        dumps = [json.loads(line) for line in (work / "dump").read_text().splitlines()]
    codes = [key.split(":")[0] for key in keys.split(",")]
    before = [dump for dump in dumps if dump["reason"] == "before-key"]
    if len(before) < len(codes):
        raise AssertionError(f"only {len(before)} of {len(codes)} keys were pressed before the run ended")
    return [before[i] for i, code in enumerate(codes) if code == "0"]


def title(dump): return dump["page"]["title"]
def role(dump, name): return next((i.get("text", "") for i in dump["items"] if i.get("role") == name), "")
def fields(dump): return [i.get("text", "") for i in dump["items"] if i.get("kind") == "field"]
def rows(dump): return [i["text"] for i in dump["items"] if i.get("kind") == "text" and i.get("role") is None and i.get("text") and 40 <= i["box"][1] < 292]   # between the title and the softkeys
def toast(dump): return role(dump, "toast") if dump["toast"] else ""
def downs(n): return ",".join([DOWN] * n)


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class FieldOptions(unittest.TestCase):
    def test_copy_then_paste_into_another_field(self):
        # New contact: Name (empty), Number typed, Copy; Email, Paste.
        number = ",".join(["6:150", "6:150", "6:150", "11:150", "2:150", "11:150", "11:150"])   # 5550100
        dumps = run(f"{NEW_CONTACT},{MARK},{DOWN},{number},{MARK},{LEFT},{MARK},{OK},{MARK},{DOWN},{LEFT},{MARK},{OK},{MARK}")
        empty, typed, menu, copied, menu2, pasted = dumps
        self.assertEqual(title(empty), "New contact")
        self.assertEqual(role(empty, "soft-left"), "")                 # nothing to copy, nothing to paste: no Options
        self.assertEqual(role(typed, "soft-left"), "Options")
        self.assertEqual((title(menu), rows(menu)), ("Options", ["Copy"]))     # the clipboard is empty: no Paste
        self.assertEqual(toast(copied), "Copied")
        self.assertEqual(title(copied), "New contact")
        self.assertEqual((title(menu2), rows(menu2)), ("Options", ["Paste"]))  # the empty Email: nothing to copy
        self.assertEqual(fields(pasted), ["", "5550100", "5550100"])           # Name, Number, Email

    def test_composer_options_keep_their_own_entries_and_add_the_fields(self):
        draft = "new\t+15550100100\t\t\t\t\n"
        dumps = run(f"{NEW_MESSAGE},{LEFT},{MARK}", draft=draft)
        menu, = dumps
        self.assertEqual((title(menu), rows(menu)), ("Options", COMPOSER_OWN + ["Copy"]))   # To focused: its number

    def test_the_counter_follows_a_paste(self):
        draft = "new\t+15550100100\t" + "a" * 150 + "\t\t\t\n"
        copy, paste = len(COMPOSER_OWN), len(COMPOSER_OWN) + 1
        dumps = run(f"{NEW_MESSAGE},{DOWN},{MARK},{LEFT},{downs(copy)},{OK},{LEFT},{MARK},{downs(paste)},{OK},{MARK}",
                    draft=draft, seconds="11")
        before, menu, after = dumps
        self.assertEqual(fields(before)[1], "a" * 150)
        self.assertIn("10", rows(before))                              # 10 left of 160
        self.assertEqual(rows(menu), COMPOSER_OWN + ["Copy", "Paste"])
        self.assertEqual(fields(after)[1], "a" * 300)
        self.assertIn("6 / 2", rows(after))                            # two parts of 153


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class CopyText(unittest.TestCase):
    def copy_index(self, message):
        menu, = run(f"{MESSAGE_OPTIONS},{MARK}", message=message)
        self.assertEqual(title(menu), "Options")
        entries = rows(menu)
        self.assertIn("Forward", entries)
        self.assertEqual(entries[entries.index("Forward") + 1], "Copy text")    # beside Forward, before Details
        return entries.index("Copy text")

    def paste_into_recipient(self, message):
        """Copy text of a received message, then a new message: Paste into its empty To (a number field)."""
        at = self.copy_index(message)
        keys = (f"{MESSAGE_OPTIONS},{downs(at)},{OK},{MARK},{BACK},{NEW_MESSAGE},{MARK},{LEFT},{MARK},"
                f"{downs(len(COMPOSER_OWN))},{OK},{MARK}")
        dumps = run(keys, draft="", message=message, seconds="14")
        copied, composer, menu, pasted = dumps
        self.assertEqual(toast(copied), "Copied")
        self.assertEqual(title(composer), "New message")
        self.assertEqual(fields(composer)[0], "")
        self.assertEqual(rows(menu), COMPOSER_OWN + ["Paste"])         # an empty To: nothing to copy
        return fields(pasted)[0], toast(pasted)

    def test_a_received_code_pastes_into_a_number_field_as_its_digits(self):
        to, said = self.paste_into_recipient("Call me on +1 (555) 010-0199 today")
        self.assertEqual((to, said), ("+15550100199", ""))

    def test_a_text_without_a_number_is_refused_by_a_number_field(self):
        to, said = self.paste_into_recipient("See you at the park")
        self.assertEqual((to, said), ("", "No number to paste"))

    def test_the_first_number_only_never_two_run_together(self):
        self.assertEqual(self.paste_into_recipient("Your code is 123456. Valid 10 min")[0], "123456")
        self.assertEqual(self.paste_into_recipient("555-0100, or 555-0101")[0], "5550100")

    def test_a_paste_past_the_field_limit_is_refused_whole(self):
        message = "1234567890" * 4                                     # 40 digits; a contact's number takes 32
        at = self.copy_index(message)
        keys = f"{MESSAGE_OPTIONS},{downs(at)},{OK},{MARK},{NEW_CONTACT},{DOWN},{LEFT},{MARK},{OK},{MARK}"
        copied, menu, refused = run(keys, message=message, seconds="13")
        self.assertEqual(toast(copied), "Copied")
        self.assertEqual((title(menu), rows(menu)), ("Options", ["Paste"]))
        self.assertEqual((title(refused), fields(refused), toast(refused)), ("New contact", ["", "", ""], "Too long to paste"))


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Secret(unittest.TestCase):
    def test_a_password_is_never_offered_to_copy(self):
        wifi_password = "28:900,7:600,28:600,28:900,108:300,108:300,28:900,108:300,28:900"   # Network, Wi-Fi, Cafe Guest
        typed, = run(f"{wifi_password},3:300,4:900,{MARK}")
        self.assertEqual(title(typed), "Cafe Guest")
        self.assertEqual(role(typed, "soft-right"), "Erase")           # something typed (the dump never has it)
        self.assertEqual(role(typed, "soft-left"), "")                 # no Copy, and nothing to paste


if __name__ == "__main__":
    unittest.main()

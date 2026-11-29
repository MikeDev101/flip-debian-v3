"""The composer counts a text as stock's does (FPMessaging updateCounter over SmsMessage.calculateLength): the
note under the message says what is left in the part once 10 or fewer characters are left, and "left / parts" once
the text runs into a second part; nothing before that; a picture message shows its attachments instead. The real
ARM interface, the draft fixture's recipient (fictional) and synthetic texts."""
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
COMPOSE = "30:400,139:400,28:1500"                                # Messages, New


def note(body, attachment=False, keys=""):
    """The composer's note under the message for a draft holding BODY (None: the note is hidden)."""
    with tempfile.TemporaryDirectory(prefix="counter-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        draft = f"new\t+15550100100\t{body}\t\t\t\n" + (f"attachment\t{work}/sample.png\t\t\t\t\n" if attachment else "")
        (work / "mock/flip-message.draft-ui").write_text(draft)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="6", FLIPUI_KEYSCRIPT=COMPOSE + keys + ",0:600",
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        if final["page"]["title"] != "New message":
            raise AssertionError(f"not the composer: {final['page']['title']!r}")
        fields = [i for i in final["items"] if i.get("kind") == "field"]
        if len(fields) < 2 or (not keys and fields[1].get("text") != body):
            raise AssertionError("the draft's text is not in the message field")
        under = [i for i in final["items"] if i.get("kind") == "text" and i.get("role") is None and i["box"][1] > fields[1]["box"][1]
                 and i.get("text") and i["box"][1] < 290]
        return under[0]["text"] if under else None


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Counter(unittest.TestCase):
    def test_nothing_until_ten_are_left(self):
        self.assertIsNone(note("a" * 149))                         # 11 left of 160
        self.assertEqual(note("a" * 150), "10")
        self.assertEqual(note("a" * 160), "0")

    def test_parts_once_the_text_runs_over(self):
        self.assertEqual(note("a" * 161), "145 / 2")              # two parts of 153
        self.assertEqual(note("a" * 307), "152 / 3")

    def test_extension_characters_count_twice_and_unicode_uses_the_smaller_part(self):
        self.assertEqual(note("{" * 75), "10")                     # 150 septets
        self.assertEqual(note("ש" * 60), "10")                     # UCS-2: 70 a part
        self.assertEqual(note("ש" * 71), "63 / 2")                 # two parts of 67

    def test_a_picture_message_shows_its_attachments(self):
        self.assertEqual(note("a" * 161, attachment=True), "1 attachment")

    def test_it_follows_the_typing(self):
        down = ",108:500"                                          # from To (where a New composer starts) to the message
        self.assertIsNone(note("a" * 149, keys=down + ",48:400"))  # erased to 148: still nothing
        self.assertEqual(note("a" * 149, keys=down + ",2:1300"), "10")     # one letter typed: 10 left
        self.assertEqual(note("a" * 150, keys=down + ",48:600"), None)    # and one erased from 150: hidden again


if __name__ == "__main__":
    unittest.main()

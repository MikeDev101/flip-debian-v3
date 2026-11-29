#!/usr/bin/env python3
"""Forward (stock FPMessaging menu_forward) puts the message's text and every attachment it holds into a new
message; a text message forwards its text alone. Real ARM interface (build/gui/flip-ui, qemu-arm) on the preview
fixtures (the photo message has two parts); the state dump at exit is what was on screen."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BINARY = ROOT / "build/gui/flip-ui"
# Messages, the conversation, the photo message's Options, Forward, then Cancel to the saved-draft question.
PHOTO = "30:400,28:1500,139:1200,108,108,28:2500,48:1500"
TEXT_ROW = "1" * 32 + "\tincoming\tRead\t10:24 AM\t+15550100100\tSee you at the park.\n"


def composer(keys, text_only=False):
    with tempfile.TemporaryDirectory(prefix="forward-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        if text_only:
            (work / "mock/flip-message.show-ui").write_text(TEXT_ROW + "1" * 32 + "\tmeta\tmessage\t0\t0\t\n")
        (work / "settings").mkdir()
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="8",
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        return final.get("page", {}).get("title"), [i.get("text", "") for i in final["items"]
                                                    if i.get("text") and not i.get("role")]


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Forward(unittest.TestCase):
    def test_a_picture_message_forwards_its_text_and_attachments(self):
        title, texts = composer(PHOTO)
        self.assertEqual(title, "New message")
        self.assertIn("Photo from our walk", texts)
        self.assertIn("2 attachments", texts)                       # both parts of the fixture's message

    def test_a_text_message_forwards_its_text_alone(self):
        title, texts = composer(PHOTO, text_only=True)
        self.assertEqual(title, "New message")
        self.assertIn("See you at the park.", texts)
        self.assertFalse([t for t in texts if "attachment" in t])


if __name__ == "__main__":
    unittest.main()

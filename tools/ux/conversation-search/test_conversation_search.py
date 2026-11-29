#!/usr/bin/env python3
"""Search inside a conversation (stock FPMessaging menu_search): typing on the keypad keeps the messages whose text
matches, a photo or voice note stays with its message, the contact's name matches nothing (every message has it),
and erasing the query brings the conversation back. Real ARM interface (build/gui/flip-ui, qemu-arm) on the preview
fixtures; the state dump at exit is what was on screen."""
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
CONVERSATION = "30:400,28:1500"                     # Messages, the first conversation


def screen(keys):
    with tempfile.TemporaryDirectory(prefix="conversation-search-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir()
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="5",
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        texts = [i.get("text", "") for i in final["items"] if i.get("text") and not i.get("role")]
        photos = [i for i in final["items"] if i.get("kind") == "picture" and i["box"][2] >= 100]
        return final.get("page", {}).get("title"), texts, photos


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class ConversationSearch(unittest.TestCase):
    def test_full_conversation_first(self):
        title, texts, photos = screen(CONVERSATION)
        self.assertEqual(title, "Alex Rivera")
        self.assertIn("See you at the park.", texts)
        self.assertIn("Photo from our walk", texts)
        self.assertEqual(len(photos), 1)

    def test_match_keeps_its_photo(self):
        _, texts, photos = screen(CONVERSATION + ",8,5,7:1500")       # 7-4-6: "Pho"
        self.assertIn("Photo from our walk", texts)
        self.assertNotIn("See you at the park.", texts)
        self.assertEqual(len(photos), 1)                               # the photo came with its message

    def test_name_is_not_text(self):
        _, texts, photos = screen(CONVERSATION + ",3,6,4,10:1500")     # 2-5-3-9: "Alex", on every row as the peer
        self.assertIn("No matches", texts)
        self.assertEqual(photos, [])

    def test_erase_restores_the_conversation(self):
        _, texts, photos = screen(CONVERSATION + ",8,5,7,158,158,158:1500")
        self.assertIn("See you at the park.", texts)
        self.assertIn("Photo from our walk", texts)
        self.assertEqual(len(photos), 1)


if __name__ == "__main__":
    unittest.main()

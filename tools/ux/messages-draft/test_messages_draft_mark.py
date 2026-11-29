#!/usr/bin/env python3
"""The Messages list marks a conversation with unsent work as stock ConversationListItem does: "Name," then
"Draft" in the alert colour, read or unread; a conversation without work has no mark, and a row of nothing but
unsent work (which already says Draft where the time goes) is not marked twice. Real ARM interface
(build/gui/flip-ui, qemu-arm); the state dump at exit is what was on screen."""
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
ROWS = [("a" * 64, "1" * 32, "Unread Draft", "10:24 AM", "+15550100100", "Photo from our walk"),
        ("b" * 64, "2" * 32, "Read", "Nov 15", "+15550100109", "See you tomorrow"),
        ("c" * 64, "3" * 32, "Draft", "Nov 14", "+15550100110", "Running late"),
        ("d" * 64, "-", "Draft", "Draft", "+15550100111", "Unsent only")]


def screen():
    with tempfile.TemporaryDirectory(prefix="messages-draft-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "mock/flip-message.threads-ui").write_text("".join("\t".join(row) + "\n" for row in ROWS))
        (work / "settings").mkdir()
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="3",
                   FLIPUI_KEYSCRIPT="30", FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        return final.get("page", {}).get("title"), [i for i in final["items"] if i.get("kind") == "text" and not i.get("role")]


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class DraftMark(unittest.TestCase):
    def test_marks(self):
        title, items = screen()
        self.assertEqual(title, "Messages")
        texts = [i["text"] for i in items]
        def after(name):                           # the label that follows a row's name on the same line
            i = texts.index(name); return items[i + 1] if items[i + 1]["box"][1] == items[i]["box"][1] else None
        for name in ("Alex Rivera,", "+15550100110,"):
            mark = after(name)
            self.assertIsNotNone(mark, name); self.assertEqual(mark["text"], "Draft")
            self.assertGreater(mark["box"][0], items[texts.index(name)]["box"][0])
        self.assertIn("+15550100109", texts); self.assertNotIn("+15550100109,", texts)      # no work: no mark
        self.assertIn("+15550100111", texts); self.assertNotIn("+15550100111,", texts)      # unsent only: once
        self.assertEqual(texts.count("Draft"), 3)  # two marks and the unsent row's time slot


if __name__ == "__main__":
    unittest.main()

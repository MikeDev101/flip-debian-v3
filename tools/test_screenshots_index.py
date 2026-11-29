#!/usr/bin/python3 -B
"""The gallery generator (tools/screenshots-index.py) is the only writer of screenshots/README.md: a day's curated
text (curated.json) is written out whole at every regeneration, a capture that text shows gets no block of its own,
one it does not show gets one, and a day with curated text only still has its heading."""
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().with_name("screenshots-index.py")


class Gallery(unittest.TestCase):
    def generate(self, curated, captures):
        with tempfile.TemporaryDirectory(prefix="gallery-") as tmp:
            repo = Path(tmp)
            (repo / "tools").mkdir(); (repo / "screenshots").mkdir(); (repo / "docs").mkdir()
            shutil.copy(SCRIPT, repo / "tools" / SCRIPT.name)
            for name in ("README.md", "STATUS.md"):
                (repo / name).write_text("")
            for capture in captures:
                (repo / "screenshots" / capture).write_bytes(b"")
            if curated is not None:
                (repo / "screenshots/curated.json").write_text(json.dumps(curated))
            for _ in range(2):                                   # twice: a regeneration changes nothing
                subprocess.run([sys.executable, str(repo / "tools" / SCRIPT.name)], check=True)
                text = (repo / "screenshots/README.md").read_text()
            return text

    def test_curated_text_survives_and_decides_the_blocks(self):
        written = "By hand.\n\n### 19:07 · long texts\n\n| Before | ![cut](20261118-190700-cut-main.png) |\n"
        text = self.generate({"2026-11-18": written, "2026-11-20": "Only text today.\n"},
                             ["20261118-190700-cut-main.png", "20261118-105610-ringing-outer.png",
                              "20261117-120000-home-main.png", "20261117-120000-home-outer.png"])
        self.assertIn("## 2026-11-18\n\n" + written, text)                         # whole, under its day
        self.assertEqual(text.count("20261118-190700-cut-main.png"), 1)             # shown by the text: no own block
        self.assertIn("### 10:56:10 · ringing", text)                               # not shown: its own block
        self.assertIn("| — | ![outer display](20261118-105610-ringing-outer.png) |", text)
        self.assertIn("## 2026-11-20\n\nOnly text today.\n", text)                  # a day without captures
        self.assertIn("| ![main display](20261117-120000-home-main.png) | ![outer display](20261117-120000-home-outer.png) |", text)
        days = [line for line in text.splitlines() if line.startswith("## ")]
        self.assertEqual(days, ["## 2026-11-20", "## 2026-11-18", "## 2026-11-17"])  # newest first

    def test_without_curated_text_every_capture_has_its_block(self):
        text = self.generate(None, ["20261117-120000-home-main.png"])
        self.assertIn("### 12:00:00 · home", text)


if __name__ == "__main__":
    unittest.main()

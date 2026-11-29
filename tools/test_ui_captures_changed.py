#!/usr/bin/python3 -B
"""tools/ui-captures-changed.py in a scratch repository: a capture whose clock alone moved is put back, one whose
body changed stays and is listed, the outer display is compared only when asked.

    python3 -B tools/test_ui_captures_changed.py"""
import contextlib
import importlib.util
import io
from pathlib import Path
import subprocess
import tempfile
import unittest

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("captures_changed", HERE / "ui-captures-changed.py")
tool = importlib.util.module_from_spec(spec); spec.loader.exec_module(tool)


def capture(path, clock="7:13", body="Volume", outer="7:13"):
    image = Image.new("RGB", (752, 640), "white")                  # main display at 2x, a gap, the outer display
    draw = ImageDraw.Draw(image)
    draw.text((8, 12), clock, fill="black"); draw.text((40, 200), body, fill="black"); draw.text((560, 100), outer, fill="black")
    image.save(path)


class Changed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="captures-"); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); (self.root / "docs/ui").mkdir(parents=True)
        self.git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a], cwd=self.root, check=True, capture_output=True)
        self.git("init", "-q")
        for name in ("01-clock-only.png", "02-body.png", "03-outer.png", "04-same.png"):
            capture(self.root / "docs/ui" / name)
        self.git("add", "."); self.git("commit", "-q", "-m", "captures")
        capture(self.root / "docs/ui/01-clock-only.png", clock="9:58")
        capture(self.root / "docs/ui/02-body.png", clock="9:58", body="Vibrate")
        capture(self.root / "docs/ui/03-outer.png", outer="9:58")

    def run_tool(self, *arguments):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            code = tool.main(list(arguments), root=self.root)
        return code, said.getvalue()

    def dirty(self):
        return sorted(line[3:] for line in self.git("status", "--short").stdout.decode().splitlines())

    def test_lists_without_touching(self):
        code, said = self.run_tool()
        self.assertEqual(code, 0); self.assertIn("changed  docs/ui/02-body.png", said)
        self.assertNotIn("01-clock-only", said); self.assertNotIn("03-outer", said)
        self.assertIn("1 changed beyond the clock; 2 differ by the clock only", said)
        self.assertEqual(self.dirty(), ["docs/ui/01-clock-only.png", "docs/ui/02-body.png", "docs/ui/03-outer.png"])

    def test_restore_puts_back_the_clock_only_ones(self):
        code, said = self.run_tool("--restore")
        self.assertEqual(code, 0); self.assertIn("(put back)", said)
        self.assertEqual(self.dirty(), ["docs/ui/02-body.png"])

    def test_the_outer_display_is_compared_when_asked(self):
        code, said = self.run_tool("--restore", "--outer")
        self.assertIn("changed  docs/ui/03-outer.png", said)
        self.assertEqual(self.dirty(), ["docs/ui/02-body.png", "docs/ui/03-outer.png"])

    def test_a_capture_of_the_main_display_alone(self):
        """480 px wide, no outer part to mask (found 2026-11-23: the tool stopped on one with a ValueError)."""
        def main_only(path, clock):
            image = Image.new("RGB", (480, 640), "white")
            ImageDraw.Draw(image).text((8, 12), clock, fill="black"); image.save(path)
        main_only(self.root / "docs/ui/05-main-only.png", "7:13")
        self.git("add", "."); self.git("commit", "-q", "-m", "main only")
        main_only(self.root / "docs/ui/05-main-only.png", "9:58")
        code, said = self.run_tool("--restore")
        self.assertEqual(code, 0); self.assertNotIn("05-main-only", said)
        self.assertNotIn("docs/ui/05-main-only.png", self.dirty())

    def test_unknown_argument(self):
        self.assertEqual(tool.main(["--everything"], root=self.root), 2)


if __name__ == "__main__":
    unittest.main()

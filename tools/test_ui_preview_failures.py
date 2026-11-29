#!/usr/bin/python3 -B
"""A capture whose render fails: tools/ui-preview.sh alone stops with the reason; under the full run
(FLIP_UI_PREVIEW_FAILURES) it writes the capture down, keeps the old picture and lets the run go on.
The "interface" here is a program that is not one, so the render fails at once.

    python3 -B tools/test_ui_preview_failures.py"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
NAME = "zz-test-preview-failure"                    # never a real capture; removed if it were ever written


@unittest.skipUnless(shutil.which("qemu-arm"), "needs qemu-arm")
class FailedRender(unittest.TestCase):
    def render(self, **extra):
        env = dict(os.environ, FLIP_UI_PREVIEW_BINARY="/bin/sh", **extra)     # not an ARM interface: qemu-arm refuses it
        env.pop("FLIP_UI_PREVIEW_SCREENS", None)
        if "FLIP_UI_PREVIEW_FAILURES" not in extra:
            env.pop("FLIP_UI_PREVIEW_FAILURES", None)
        try:
            return subprocess.run([str(ROOT / "tools/ui-preview.sh"), NAME, "", "1"], env=env, capture_output=True, text=True, timeout=60)
        finally:
            self.assertFalse((ROOT / "docs/ui" / f"{NAME}.png").exists()); (ROOT / "docs/ui" / f"{NAME}.png").unlink(missing_ok=True)

    def test_alone_it_stops_and_says_which(self):
        done = self.render()
        self.assertEqual(done.returncode, 1); self.assertIn(NAME, done.stderr)

    def test_in_the_full_run_it_is_written_down_and_the_run_goes_on(self):
        with tempfile.TemporaryDirectory(prefix="preview-failures-") as tmp:
            listed = Path(tmp) / "failed"
            done = self.render(FLIP_UI_PREVIEW_FAILURES=str(listed))
            self.assertEqual(done.returncode, 0); self.assertIn("old picture is kept", done.stderr)
            self.assertTrue(listed.read_text().startswith(NAME + ": "))

    def test_the_full_script_ends_as_failed_and_marks_an_early_stop(self):
        script = (ROOT / "tools/ui-previews-all.sh").read_text()
        self.assertIn("CAPTURES INCOMPLETE", script); self.assertIn("CAPTURES FAILED", script)
        self.assertTrue(script.rstrip().endswith("fi"))                       # the summary is the last thing it does
        self.assertLess(script.index("finished=1"), script.index("CAPTURES FAILED (their old pictures are kept)"))


if __name__ == "__main__":
    unittest.main()

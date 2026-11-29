#!/usr/bin/python3 -B
"""In the suite: a fresh clone of the committed tree builds the very files this checkout built (check.py).
Skipped while tracked build inputs have uncommitted changes (the clone would not hold them) and without the ARM
cross compiler."""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


class FreshClone(unittest.TestCase):
    @unittest.skipUnless(shutil.which("arm-linux-gnueabihf-gcc"), "no ARM cross compiler")
    def test_a_fresh_clone_builds_the_same_files(self):
        dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no", "--", "build", "tools"],
                               capture_output=True, text=True).stdout.strip()
        if dirty:
            self.skipTest("tracked build inputs have uncommitted changes")
        if not (ROOT / "build/gui/flip-ui").is_file():
            self.skipTest("this checkout has no build to compare with")
        result = subprocess.run([sys.executable, "-B", str(HERE / "check.py")], capture_output=True, text=True, timeout=1500)
        self.assertEqual(result.returncode, 0, result.stdout[-1500:])
        self.assertRegex(result.stdout, r"PASS  fresh clone of [0-9a-f]+: \d+ files identical, 0 not")


if __name__ == "__main__":
    unittest.main()

"""Every Clock journey (journeys.py: the alarms, the timer, the stopwatch, the tabs) as a host suite, in the light
theme, on the built interface under qemu-arm in the journeys sandbox. Before 2026-11-23 they ran only by hand."""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


@unittest.skipUnless(shutil.which("qemu-arm") and shutil.which("bwrap"), "needs qemu-arm and bwrap")
class ClockJourneys(unittest.TestCase):
    def test_every_journey(self):
        done = subprocess.run([sys.executable, "-I", "-B", str(HERE / "journeys.py"), "--binary", str(ROOT / "build/gui/flip-ui"),
                               "--jobs", "4"], capture_output=True, text=True, timeout=3600)
        self.assertEqual(done.returncode, 0, done.stdout[-4000:] + done.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()

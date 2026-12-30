"""First boot's pages (docs/ui/first-boot.md), the real GUI under qemu: with setup pending (FLIP_SETTINGS_DIR's
setup_pending = 1) the pages come over Home and Got it! writes 0; left alone midway the mark stays 1 (they come
again at the next start); the Minimal mode page asks, Turn on takes it and Next does not; without the mark nothing is shown and nothing written; the Wi-Fi page's Set up opens the
Wi-Fi page (its job, wpa_cli status, runs)."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
LEFT, OK, BACK = 139, 28, 158


@unittest.skipUnless(shutil.which("qemu-arm") and shutil.which("arm-linux-gnueabihf-gcc"), "ARM tools required")
class FirstBoot(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(["make", "-s", "-C", str(ROOT / "build/gui"), "-j8"], check=True)

    def run_ui(self, keys, pending=True, seconds=6):
        with tempfile.TemporaryDirectory(prefix="flip-first-boot-") as directory:
            root = Path(directory)
            settings = root / "settings"; settings.mkdir()
            if pending:
                (settings / "setup_pending").write_text("1\n")
            (root / "mock").mkdir(); (root / "events").touch()
            env = dict(os.environ, FLIPUI_FAKEFB=str(root / "fb"), FLIPUI_FAKEFB1=str(root / "outer"),
                       FLIPUI_MOCK=str(root / "mock"), FLIPUI_EVENTS=str(root / "events"), FLIP_SETTINGS_DIR=str(settings),
                       FLIP_SETUP_NITZ=str(root / "nitz"), FLIPUI_JOB_LOG=str(root / "jobs"), FLIPUI_KEYSCRIPT=keys,
                       FLIPUI_EXIT_AFTER=str(seconds), FLIPUI_THEME="light")
            result = subprocess.run(["qemu-arm", str(ROOT / "build/gui/flip-ui")], env=env, capture_output=True,
                                    timeout=seconds + 10)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            mark = settings / "setup_pending"
            jobs = (root / "jobs").read_text() if (root / "jobs").exists() else ""
            minimal = settings / "minimal_mode"
            self.minimal = minimal.read_text().strip() if minimal.exists() else None
            return (mark.read_text().strip() if mark.exists() else None), jobs

    def test_walking_the_pages_clears_the_mark(self):
        # Minimal mode: Next; Wi-Fi: Next; Date & time (no network time here): Next; Ready to go!: Got it!
        self.assertEqual(self.run_ui(f"0:1500,{LEFT}:800,{LEFT}:800,{LEFT}:800,{OK}:800")[0], "0")
        self.assertIsNone(self.minimal)

    def test_minimal_mode_is_taken_and_given_back(self):
        # Turn on asks; Turn on goes on to Wi-Fi; Next, Next, Got it!
        self.assertEqual(self.run_ui(f"0:1500,{OK}:800,{OK}:800,{LEFT}:800,{LEFT}:800,{OK}:800", seconds=8)[0], "0")
        self.assertEqual(self.minimal, "1")
        self.run_ui(f"0:1500,{OK}:800,{OK}:800,{BACK}:800,{OK}:800", seconds=8)      # Back to it: Turn off
        self.assertEqual(self.minimal, "0")

    def test_minimal_mode_cancelled_stays_on_its_page(self):
        # Turn on, Cancel: not taken, and Next still walks from the Minimal mode page
        self.assertEqual(self.run_ui(f"0:1500,{OK}:800,{BACK}:800,{LEFT}:800,{LEFT}:800,{LEFT}:800,{OK}:800", seconds=8)[0], "0")
        self.assertIsNone(self.minimal)

    def test_left_midway_it_stays_pending(self):
        self.assertEqual(self.run_ui(f"0:1500,{LEFT}:800")[0], "1")

    def test_back_goes_to_the_page_before(self):
        # Next, Next, Next, Back (the Date & time page again), Next, Got it!
        self.assertEqual(self.run_ui(f"0:1500,{LEFT}:800,{LEFT}:800,{LEFT}:800,{BACK}:800,{LEFT}:800,{OK}:800", seconds=8)[0], "0")

    def test_set_up_opens_the_wifi_page(self):
        mark, jobs = self.run_ui(f"0:1500,{LEFT}:800,{OK}:1500")
        self.assertEqual(mark, "1")
        self.assertIn("flip-wifi scan", jobs)                                  # only the Wi-Fi page scans

    def test_no_mark_no_pages(self):
        self.assertEqual(self.run_ui(f"0:1500,{OK}:800,{OK}:800", pending=False)[0], None)


if __name__ == "__main__":
    unittest.main()

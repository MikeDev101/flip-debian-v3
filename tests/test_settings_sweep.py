"""flip-ui removes, as it starts, the staging files of settings writes a power cut interrupted (flip_write_sweep under
the writers' lock), and nothing else of the settings folder. Otherwise such a file would stay until that one
setting was written again (found after the settings power-cut journey). On the real ARM interface."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class SettingsSweep(unittest.TestCase):
    def test_a_power_cut_staging_file_is_gone_after_the_start(self):
        with tempfile.TemporaryDirectory(prefix="settings-sweep-") as tmp:
            work = Path(tmp)
            subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                           stdout=subprocess.DEVNULL)
            settings = work / "settings"; settings.mkdir()
            (settings / "message_preview").write_text("1\n")
            (settings / ".message_preview.flipw").write_text("0")          # cut before its rename
            (settings / ".theme.flipw").write_text("da")
            (settings / "plain.flipw").write_text("not a staging name")
            env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(settings),
                       FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="2",
                       FLIP_CONTACTS=str(work / "contacts"), FLIPUI_EVENTS=str(work / "events"),
                       FLIP_LOCK_DIR=str(work / "lock"))
            subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, check=True)
            left = sorted(p.name for p in settings.iterdir())
            self.assertNotIn(".message_preview.flipw", left)
            self.assertNotIn(".theme.flipw", left)
            self.assertIn("plain.flipw", left)
            self.assertEqual((settings / "message_preview").read_text(), "1\n")


if __name__ == "__main__":
    unittest.main()

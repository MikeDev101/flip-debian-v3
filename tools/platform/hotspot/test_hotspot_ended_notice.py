#!/usr/bin/env python3
"""The hotspot turning itself off is told on the shared notice card, and only then: the real ARM interface
(build/gui/flip-ui, qemu-arm) runs on the preview fixtures, flip-hotspot's tether flag drops 1.5 s in, and the state
dump at exit says whether the notice is up and what it reads."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BINARY = ROOT / "build/gui/flip-ui"


def run(variant, drop=True):
    with tempfile.TemporaryDirectory(prefix="hotspot-ended-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        mock = work / "mock"
        shutil.copy(mock / ("hotspot." + variant), mock / "flip-hotspot.status")
        device = work / "device"; device.mkdir()
        (device / "tether").write_text("1\n")
        settings = work / "settings"; settings.mkdir()
        env = dict(os.environ, FLIPUI_MOCK=str(mock), FLIP_DEVICE_DIR=str(device), FLIP_SETTINGS_DIR=str(settings),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="5",
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIPUI_KEYSCRIPT="", FLIP_CONTACTS=str(work / "contacts"))
        timer = threading.Timer(1.5, lambda: (device / "tether").unlink()) if drop else None
        if timer: timer.start()
        try:
            subprocess.run(["qemu-arm", str(BINARY)], env=env, check=False, timeout=60,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            if timer: timer.cancel()
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        texts = [item.get("text", "") for item in final["items"] if item.get("text")]
        return final.get("notice"), texts


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class HotspotEnded(unittest.TestCase):
    def test_turned_itself_off(self):
        for variant, text in (("idle", "Due to inactivity"), ("no-internet", "No internet access")):
            with self.subTest(variant):
                notice, texts = run(variant)
                self.assertTrue(notice)
                self.assertIn("Hotspot turned off", texts)
                self.assertIn(text, texts)

    def test_turned_off_by_the_user_or_still_on(self):
        notice, texts = run("off")                      # reason "-": stopped by the user
        self.assertFalse(notice)
        self.assertNotIn("Hotspot turned off", texts)
        notice, _ = run("idle", drop=False)             # the flag never dropped: nothing ended
        self.assertFalse(notice)


if __name__ == "__main__":
    unittest.main()

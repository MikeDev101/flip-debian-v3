"""Notifications keeps the reader's row while it rebuilds itself: in a callback mode the list is rebuilt every second
(the countdown), and a rebuild that lost the focus would leave the row below the countdown impossible to keep
long enough to open. Both callback modes are on (two rows, as the radio adapter publishes them); Down moves to the
second, several rebuilds later it is still the focused one. On the real ARM interface."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
LEFT_SOFT, DOWN = 139, 108


def focused_after(keys, seconds):
    with tempfile.TemporaryDirectory(prefix="notifications-place-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        device = work / "device"; device.mkdir()
        for mode in ("ecbm", "scbm"):
            (device / mode).write_text("1\n")
            (device / f"{mode}-ends").write_text(f"{int(time.time()) + 290}\n")
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_DEVICE_DIR=str(device), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=str(seconds), FLIPUI_KEYSCRIPT=keys,
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIPUI_EVENTS=str(work / "events"), FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=seconds + 60, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        return final["page"]["title"], [i.get("text") for i in final["items"] if i.get("focused") and i.get("text")]


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class NotificationsPlace(unittest.TestCase):
    def test_the_focused_row_stays_through_the_countdown(self):
        title, focused = focused_after(f"{LEFT_SOFT}:2500,{DOWN}:600", 9)      # ~6 s of rebuilds after Down
        self.assertEqual(title, "Notifications")
        self.assertIn("SMS Callback Mode", focused)
        self.assertNotIn("Emergency Callback Mode", focused)

    def test_it_opens_on_the_first_row(self):
        title, focused = focused_after(f"{LEFT_SOFT}:2500", 6)
        self.assertEqual(title, "Notifications")
        self.assertIn("Emergency Callback Mode", focused)


if __name__ == "__main__":
    unittest.main()

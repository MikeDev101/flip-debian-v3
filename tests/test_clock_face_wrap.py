"""The line under the clock face's time (Home's date, a ringing alarm's label) stays inside the screen: a long alarm
label is wrapped at the page's width and centred, a short one stays one line. A line that kept its
own width would let a long label run off both edges. The real ARM interface, the alarm fixture's store and clock."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
LONG = "Pick up the children from school and then go to the dentist"


def ringing(label):
    """The ringing alarm page's items, with the first alarm's label set to LABEL."""
    with tempfile.TemporaryDirectory(prefix="clock-face-") as tmp:
        work = Path(tmp)
        env = dict(os.environ, TZ="America/New_York")
        subprocess.run([sys.executable, str(ROOT / "tools/ux/clock-alarm/clock_fixture.py"), str(work / "clock"), "2026-11-18 06:20"],
                       check=True, stdout=subprocess.DEVNULL, env=env)
        store = work / "clock/alarms"
        store.write_text(store.read_text().replace("\tWork\n", f"\t{label}\n", 1))
        os.environ["TZ"] = "America/New_York"; time.tzset()
        at = int(time.mktime(datetime(2026, 11, 18, 6, 29, 52).timetuple()))
        env.update(FLIPUI_MOCK=str(ROOT / "build/gui/mock"), FLIP_SETTINGS_DIR=str(work / "clock"), FLIPUI_ALARM_CLOCK=f"0:{at}",
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="12", FLIPUI_KEYSCRIPT="0:11000",
                   FLIPUI_STATE_DUMP=str(work / "dump"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        return final["page"]["title"], {item["text"]: item for item in final["items"] if item.get("kind") == "text"}


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class ClockFace(unittest.TestCase):
    def test_a_long_alarm_label_is_wrapped_inside_the_screen(self):
        title, items = ringing(LONG)
        self.assertEqual(title, "Alarm")
        label = items[LONG]
        x, y, width, height = label["box"]
        self.assertGreaterEqual(x, 0); self.assertLessEqual(x + width, 240)
        self.assertGreaterEqual(height, 2 * 18)                    # more than one line
        self.assertNotEqual(label.get("cut"), "part")              # and none of it is cut off
        self.assertGreater(y, items["6:30"]["box"][1])             # under the time

    def test_a_short_label_stays_one_centred_line(self):
        _, items = ringing("Gym")
        x, _, width, height = items["Gym"]["box"]
        self.assertLess(height, 2 * 18)
        self.assertGreaterEqual(x, 0); self.assertGreaterEqual(width, 220)       # the page's width (within its padding)


if __name__ == "__main__":
    unittest.main()

"""Voicemail waiting (stock NotificationMgr.updateMwi), the real GUI under qemu with the radio adapter's
count as a fixture (FLIP_VOICEMAIL_STATE): a waiting count puts a row in Notifications and Open dials voicemail
("1" through the dialler: the voicemail lookup runs); none, nothing; Clear all hides it until the count changes."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
LEFT, OK, BACK = 139, 28, 158


@unittest.skipUnless(shutil.which("qemu-arm") and shutil.which("arm-linux-gnueabihf-gcc"), "ARM tools required")
class VoicemailNotice(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(["make", "-s", "-C", str(ROOT / "build/gui"), "-j8"], check=True)

    def run_ui(self, keys, count, seconds=6, battery=None, lines=False):
        with tempfile.TemporaryDirectory(prefix="flip-vm-notice-") as directory:
            root = Path(directory)
            (root / "voicemail").write_text(f"{count}\n")
            (root / "mock").mkdir(); (root / "events").touch()
            (root / "mock/flip-voicemail-number").write_text("+15550100199\n")
            (root / "mock/flip-modemd").write_text('{"candidate":false,"ecc":false}\n')   # the emergency check: not one
            env = dict(os.environ, FLIPUI_FAKEFB=str(root / "fb"), FLIPUI_FAKEFB1=str(root / "outer"),
                       FLIPUI_MOCK=str(root / "mock"), FLIPUI_EVENTS=str(root / "events"),
                       FLIP_VOICEMAIL_STATE=str(root / "voicemail"), FLIPUI_JOB_LOG=str(root / "jobs"),
                       FLIPUI_KEYSCRIPT=keys, FLIPUI_EXIT_AFTER=str(seconds), FLIPUI_THEME="light",
                       FLIPUI_STATE_DUMP=str(root / "dump"), **({"FLIPUI_BATTERY": battery} if battery else {}))
            result = subprocess.run(["qemu-arm", str(ROOT / "build/gui/flip-ui")], env=env, capture_output=True,
                                    timeout=seconds + 10)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            if lines:                                   # the text on the screen at the end, under the status bar
                final = json.loads((root / "dump").read_text().splitlines()[-1])
                return [i.get("text", "") for i in final["items"] if i["kind"] == "text" and i["box"][1] >= 36]
            return (root / "jobs").read_text() if (root / "jobs").exists() else ""

    def test_open_dials_voicemail(self):
        jobs = self.run_ui(f"0:1500,{LEFT}:1500,{OK}:2000", 2)
        self.assertGreaterEqual(jobs.count("flip-voicemail-number"), 1)
        self.assertIn("flip-call dial +15550100199", jobs)

    def test_none_waiting_nothing_to_open(self):
        self.assertNotIn("flip-call dial", self.run_ui(f"0:1500,{LEFT}:1500,{OK}:2000", 0))

    def test_the_row_says_the_count_and_the_number(self):
        shown = self.run_ui(f"{LEFT}:1500", 2, lines=True)
        self.assertIn("New voicemail (2)", shown)
        self.assertIn("Dial +15550100199", shown)
        self.assertIn("New voicemail", self.run_ui(f"{LEFT}:1500", -1, lines=True))   # waiting, no count

    def test_clear_all_hides_it_until_the_count_changes(self):
        shown = self.run_ui(f"{LEFT}:1500,{LEFT}:1200,{LEFT}:1500", 2, lines=True)   # open, Clear all, open again
        self.assertFalse([line for line in shown if line.startswith("New voicemail")], shown)

    def test_low_battery_lasts_in_notifications(self):
        shown = self.run_ui(f"0:3500,{BACK}:800,{LEFT}:1500", 0, seconds=7,
                            battery="0:50:Discharging,2500:15:Discharging", lines=True)
        self.assertIn("Battery is low", shown)
        self.assertIn("15% remaining", shown)
        shown = self.run_ui(f"0:3500,{BACK}:800,{LEFT}:1500", 0, seconds=9, lines=True,
                            battery="0:50:Discharging,2500:15:Discharging,4500:15:Charging")
        self.assertNotIn("Battery is low", shown)                         # charging ends it


if __name__ == "__main__":
    unittest.main()

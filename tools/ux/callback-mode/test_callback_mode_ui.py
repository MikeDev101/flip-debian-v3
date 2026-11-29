"""Emergency callback mode on the screen (stock TeleService EmergencyCallbackModeService / ExitDialog), the real GUI
under qemu with the radio adapter's published state as fixtures (FLIP_DEVICE_DIR: ecbm, ecbm-ends): Notifications
holds its row and Open asks to leave it; confirming sends the request through flip-modemd (AT+FLIPECBM=0, whose
input the mock job log does not keep); without the mode nothing of it appears and nothing is sent. The adapter side
(timer, wake lock, the end it publishes) is tools/telephony/emergency/patches/test_rild_ecbm.py."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[3]
LEFT, OK, BACK = 139, 28, 158


@unittest.skipUnless(shutil.which("qemu-arm") and shutil.which("arm-linux-gnueabihf-gcc"), "ARM tools required")
class CallbackModeScreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(["make", "-s", "-C", str(ROOT / "build/gui"), "-j8"], check=True)

    def run_ui(self, keys, mode=True, seconds=7, flag="ecbm"):
        with tempfile.TemporaryDirectory(prefix="flip-ecbm-ui-") as directory:
            root = Path(directory)
            device = root / "device"; device.mkdir()
            if mode:
                (device / flag).write_text("1\n")
                (device / f"{flag}-ends").write_text(f"{int(time.time()) + 299}\n")
            (root / "mock").mkdir(); (root / "mock/flip-modemd").write_text("OK\n")
            (root / "events").touch()
            env = dict(os.environ, FLIPUI_FAKEFB=str(root / "fb"), FLIPUI_FAKEFB1=str(root / "outer"),
                       FLIPUI_MOCK=str(root / "mock"), FLIPUI_EVENTS=str(root / "events"), FLIP_DEVICE_DIR=str(device),
                       FLIPUI_JOB_LOG=str(root / "jobs"), FLIPUI_KEYSCRIPT=keys, FLIPUI_EXIT_AFTER=str(seconds),
                       FLIPUI_THEME="light")
            result = subprocess.run(["qemu-arm", str(ROOT / "build/gui/flip-ui")], env=env, capture_output=True,
                                    timeout=seconds + 10)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            jobs = (root / "jobs").read_text().splitlines() if (root / "jobs").exists() else []
            return [job for job in jobs if job.startswith("flip-modemd")]

    def test_open_and_confirm_asks_the_radio_to_leave(self):
        # Home's Notifications (left key; the entry notice is dismissed by Back first), the row, Open, Exit
        self.assertEqual(self.run_ui(f"{BACK}:1500,{LEFT}:1500,{OK}:1200,{OK}:1200"), ["flip-modemd -c-"])

    def test_cancel_sends_nothing(self):
        self.assertEqual(self.run_ui(f"{BACK}:1500,{LEFT}:1500,{OK}:1200,{BACK}:1200"), [])

    def test_the_sms_callback_mode_too(self):
        """OP12's Emergency SMS Callback Mode (after a text to 911): the same row and question, AT+FLIPSCBM=0."""
        self.assertEqual(self.run_ui(f"{BACK}:1500,{LEFT}:1500,{OK}:1200,{OK}:1200", flag="scbm"), ["flip-modemd -c-"])

    def test_without_the_mode_nothing_is_offered(self):
        self.assertEqual(self.run_ui(f"{BACK}:1500,{LEFT}:1500,{OK}:1200,{OK}:1200", mode=False), [])


if __name__ == "__main__":
    unittest.main()

"""*#06# shows the IMEI as soon as it is typed (stock TeleService SpecialCharSequenceMgr.handleIMEIDisplay), the real
GUI under qemu: typing it from Home asks flip-device-identity (as About phone does) and nothing goes toward the
network (no flip-modemd, no flip-call); one key more, or another code, asks nothing."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
STAR, POUND, ZERO, SIX, OK = 522, 523, 11, 7, 28


@unittest.skipUnless(shutil.which("qemu-arm") and shutil.which("arm-linux-gnueabihf-gcc"), "ARM tools required")
class DeviceId(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        subprocess.run(["make", "-s", "-C", str(ROOT / "build/gui"), "-j8"], check=True)

    def run_ui(self, keys, seconds=6):
        with tempfile.TemporaryDirectory(prefix="flip-device-id-") as directory:
            root = Path(directory)
            (root / "mock").mkdir()
            (root / "mock/flip-device-identity.status").write_text("imei\t351234567890123\niccid\t\nims\tRegistered\n")
            (root / "events").touch()
            env = dict(os.environ, FLIPUI_FAKEFB=str(root / "fb"), FLIPUI_FAKEFB1=str(root / "outer"),
                       FLIPUI_MOCK=str(root / "mock"), FLIPUI_EVENTS=str(root / "events"),
                       FLIPUI_JOB_LOG=str(root / "jobs"), FLIPUI_KEYSCRIPT=keys, FLIPUI_EXIT_AFTER=str(seconds),
                       FLIPUI_THEME="light")
            result = subprocess.run(["qemu-arm", str(ROOT / "build/gui/flip-ui")], env=env, capture_output=True,
                                    timeout=seconds + 10)
            self.assertEqual(result.returncode, 0, result.stderr.decode())
            jobs = (root / "jobs").read_text().splitlines() if (root / "jobs").exists() else []
            return [j for j in jobs if j.split()[0] in ("flip-device-identity", "flip-modemd", "flip-call")]

    def test_typing_the_code_asks_for_the_imei_and_nothing_else(self):
        self.assertEqual(self.run_ui(f"0:1500,{STAR}:250,{POUND}:250,{ZERO}:250,{SIX}:250,{POUND}:1500"),
                         ["flip-device-identity status"])

    def test_another_code_asks_nothing(self):
        self.assertEqual(self.run_ui(f"0:1500,{STAR}:250,{POUND}:250,{ZERO}:250,{SIX}:250,{STAR}:1500"), [])


if __name__ == "__main__":
    unittest.main()

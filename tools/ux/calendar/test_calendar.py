"""Build and exercise the native Calendar without a phone or GUI."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fixture_build import FIXTURES, build_fixture


class CalendarNative(unittest.TestCase):
    @unittest.skipUnless(shutil.which("arm-linux-gnueabihf-gcc") and shutil.which("qemu-arm"), "ARM compiler and qemu required")
    def test_same_native_contracts_on_arm(self):
        with tempfile.TemporaryDirectory(prefix="calendar-arm-") as directory:
            for fixture in FIXTURES:
                binary = Path(directory) / fixture[:-2]
                build_fixture("arm-linux-gnueabihf-gcc", binary, fixture)
                result = subprocess.run(["qemu-arm", str(binary)], text=True, capture_output=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertRegex(result.stdout, r"[1-9][0-9]* (fault )?checks PASS")

    def test_rules_and_fault_contracts_under_sanitizers(self):
        with tempfile.TemporaryDirectory(prefix="calendar-sanitizers-") as directory:
            for fixture in FIXTURES:
                with self.subTest(fixture=fixture):
                    binary = Path(directory) / fixture[:-2]
                    build_fixture("cc", binary, fixture, sanitize=True)
                    result = subprocess.run([str(binary)], text=True, capture_output=True, timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertRegex(result.stdout, r"[1-9][0-9]* (fault )?checks PASS")


if __name__ == "__main__":
    unittest.main()

"""The UID-changing native-fixture wrapper must refuse unsafe names and locations."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().with_name("run-phone-fixtures.sh")


class FixtureAdmission(unittest.TestCase):
    def invoke(self, *args):
        with tempfile.TemporaryDirectory(prefix="fixture-admission-") as directory:
            return subprocess.run(["/bin/sh", str(SCRIPT), *args], cwd=directory,
                                  env={**os.environ, "PATH": "/nonexistent"},
                                  capture_output=True, text=True, timeout=5)

    def test_invalid_program_names_are_rejected_before_any_external_command(self):
        for name in ("", "../outside", "/bin/true", "two words", "line\nbreak"):
            with self.subTest(name=name):
                result = self.invoke("--program", name)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("invalid fixture program name", result.stderr)

    def test_missing_and_unknown_options_are_rejected(self):
        for args in (("--program",), ("--unknown",), ("--performance", "extra")):
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("usage:", result.stderr)

    def test_valid_modes_cannot_touch_a_directory_outside_flip_run(self):
        for args in ((), ("--performance",), ("--program", "test_calendar_pair"),
                     ("--program", "crc32-tests", "./vectors")):
            with self.subTest(args=args):
                result = self.invoke(*args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("not a private flip-run directory", result.stderr)
                self.assertNotIn("not found", result.stderr)


if __name__ == "__main__":
    unittest.main()

"""Help and invalid deployment arguments must exit before even looking for a phone."""
from pathlib import Path
import os
import subprocess
import unittest

SCRIPT = Path(__file__).resolve().parents[2] / "flip-deploy.sh"


class DeployArguments(unittest.TestCase):
    def run_args(self, *args):
        # No external commands are available: argument handling itself needs none.
        # Continuing into the deployment body must fail this contract.
        return subprocess.run(["/bin/bash", str(SCRIPT), *args],
                              env={**os.environ, "PATH": "/nonexistent"},
                              capture_output=True, text=True, timeout=5)

    def test_help_is_successful_and_does_not_contact_the_phone(self):
        for option in ("-h", "--help"):
            with self.subTest(option=option):
                result = self.run_args(option)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage:", result.stdout)
                self.assertEqual(result.stderr, "")

    def test_invalid_options_fail_before_contacting_the_phone(self):
        for args in (("--unknown",), ("--help", "extra"), ("--no-restart", "extra"), ("phone",)):
            with self.subTest(args=args):
                result = self.run_args(*args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertIn("usage:", result.stderr)
                self.assertNotIn("command not found", result.stderr)


if __name__ == "__main__":
    unittest.main()

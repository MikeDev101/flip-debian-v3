"""Runs the C unit tests (test_dial_guard.c) of the policy parser and decisions against the guard unit of the
tree under test, with strict warnings and with AddressSanitizer/UBSan. Host only.
    python3 -I -B tools/telephony/dial-guard/test_dial_guard_unit.py [--tree PATH]
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
sys.dont_write_bytecode = True                 # test-all.sh runs "python3 -I" without -B
sys.path.insert(0, str(HERE))
import guard_fixture as F  # noqa: E402

F.take_tree_argument()


class Unit(unittest.TestCase):
    def test_parser_and_decisions(self):
        trees = F.Trees()
        try:
            binary = trees.unit()
            self.run_unit(binary)
            if shutil.which("cc"):
                sanitized = trees.out / "unit-sanitized"
                tree = trees.b / "tools/telephony/dial-guard"
                build = subprocess.run(["cc", "-std=c11", "-D_DEFAULT_SOURCE", "-D_POSIX_C_SOURCE=200809L", "-O1", "-g",
                                        "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined",
                                        "-fno-sanitize-recover=all", "-o", str(sanitized), str(tree / "test_dial_guard.c"),
                                        str(tree / "dial_guard.c")], capture_output=True, text=True)
                self.assertEqual(build.returncode, 0, build.stderr)
                self.run_unit(sanitized)
        finally:
            trees.cleanup()

    def run_unit(self, binary):
        with tempfile.TemporaryDirectory(prefix="dial-guard-unit-") as directory:
            result = subprocess.run([str(binary)], env=dict(os.environ, TMPDIR=directory), capture_output=True,
                                    text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertRegex(result.stdout, r"(\d+)/\1 checks passed")
            print(result.stdout.strip().splitlines()[-1], file=sys.stderr)


if __name__ == "__main__":
    unittest.main()

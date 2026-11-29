#!/usr/bin/env python3
"""`flip run` (tools/flip): one-off files run in a private temporary directory that is removed however the run ends.
No phone: flip_ssh is replaced by a local shell, and the phone's /var/tmp by a temporary directory."""
import os, shutil, subprocess, tempfile, unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent


class FlipRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.phone_tmp = self.tmp / "phone-var-tmp"
        self.phone_tmp.mkdir()
        host = self.tmp / "host"
        host.mkdir()
        shutil.copy(TOOLS / "flip", host / "flip")
        # The real tools/flip with a stand-in flip-lib.sh: ssh's remote command line runs in a local sh.
        (host / "flip-lib.sh").write_text(
            'flip_ssh() { sh -c "$(printf %%s "$*" | sed "s|/var/tmp/|%s/|")"; }\n' % self.phone_tmp)
        self.flip = host / "flip"
        self.probe = self.tmp / "src/probe"
        self.probe.parent.mkdir()
        self.probe.write_text("#!/bin/sh\npwd > \"$OUT\"; ls >> \"$OUT\"; echo \"args:$*\" >> \"$OUT\"; exit ${CODE:-0}\n")
        self.probe.chmod(0o755)
        (self.tmp / "src/data file").write_text("data\n")

    def run_flip(self, *args, env=None):
        environ = dict(os.environ, OUT=str(self.tmp / "out"), **(env or {}))
        return subprocess.run(["bash", str(self.flip), "run", *args], capture_output=True, text=True, env=environ,
                              timeout=60)

    def test_runs_in_a_temporary_directory_and_removes_it(self):
        done = self.run_flip(str(self.probe), str(self.tmp / "src/data file"))
        self.assertEqual(done.returncode, 0, done.stderr)
        where, *listing = (self.tmp / "out").read_text().splitlines()
        self.assertTrue(where.startswith(str(self.phone_tmp / "flip-run.")))
        self.assertEqual(listing, ["data file", "probe", "args:"])
        self.assertEqual(list(self.phone_tmp.iterdir()), [])

    def test_command_status_and_quoting(self):
        done = self.run_flip(str(self.probe), "--", "CODE=7 ./probe \"it's\" two", env={})
        self.assertEqual(done.returncode, 7)
        self.assertEqual((self.tmp / "out").read_text().splitlines()[-1], "args:it's two")
        self.assertEqual(list(self.phone_tmp.iterdir()), [])

    def test_failure_before_the_command_still_cleans_up(self):
        done = self.run_flip(str(self.probe), "--", "./absent")
        self.assertNotEqual(done.returncode, 0)
        self.assertEqual(list(self.phone_tmp.iterdir()), [])

    def test_usage(self):
        self.assertEqual(self.run_flip().returncode, 2)


if __name__ == "__main__":
    unittest.main()

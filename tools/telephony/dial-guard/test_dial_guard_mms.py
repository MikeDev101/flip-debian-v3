#!/usr/bin/python3 -B
"""Board item 1: flip-mms refuses every outgoing MMS while the dial-guard file exists in any form, BEFORE it asks for
the MMS bearer; downloads still work. Runs a private copy of the tree's real flip-mms (guard_fixture.py: --tree,
$FLIP_DIAL_GUARD_TREE, or side b of $FLIP_DIAL_GUARD_PREPARED, which the mutation runner breaks) against a fake
data_connection that records bearer requests."""
import json, os, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import guard_fixture as F  # noqa: E402

F.take_tree_argument()
FAKE = '''import os
def up(kind):
    open(os.environ["BEARER_LOG"], "a").write("up %s\\n" % kind)
    raise RuntimeError("fake bearer: no network in tests")
def down(kind):
    open(os.environ["BEARER_LOG"], "a").write("down %s\\n" % kind)
'''


class MmsGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="mms-guard-")
        base = Path(cls.tmp.name)
        cls.mms = base / "mms"
        shutil.copytree(F.under_test("tools/telephony/mms"), cls.mms, ignore=shutil.ignore_patterns("__pycache__"))
        # flip-mms's shared store dependency, from /usr/local/lib/flip on the phone: the tree's own (never a stub)
        (base / "lib").mkdir()
        shutil.copy2(F.under_test("build/rootfs-overlay/usr/local/lib/flip/sqlite_durable.py"), base / "lib")
        # Import the real lazy binding too. These guard/bearer-refusal paths must never load its native writer.
        shutil.copy2(F.under_test("tools/platform/atomic-file/flip_atomic.py"), base / "lib")
        (base / "fake").mkdir(); (base / "fake/data_connection.py").write_text(FAKE)
        cls.base = base

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_mms(self, guard_setup, *args):
        work = Path(tempfile.mkdtemp(dir=self.base)); log = work / "bearer.log"; guard = work / "guard"
        (work / "store").mkdir(mode=0o700)
        (work / "carrier.json").write_text('{"operator":"00101","carrier_id":0,"profiles":{"mms":{"mmsc":"http://mmsc.example.invalid/"}},"mms_settings":{}}')
        checked = guard_setup(guard)                  # a setup may name another path for flip-mms to check
        checked = checked if isinstance(checked, Path) else guard
        env = dict(os.environ, FLIP_CARRIER_JSON=str(work / "carrier.json"), BEARER_LOG=str(log), FLIP_SMS_STORE=str(work / "store"), FLIP_DIAL_GUARD_EXTRA=str(checked),
                   PYTHONPATH=os.pathsep.join((str(self.base / "fake"), str(self.base / "lib"))), PYTHONDONTWRITEBYTECODE="1")
        done = subprocess.run([sys.executable, "-B", str(self.mms / "flip-mms"), *args], env=env, capture_output=True, text=True, timeout=60)
        # a crash (an import or setup error) must never pass for the guard's own answer
        self.assertNotIn("Traceback", done.stderr, done.stderr)
        if guard.exists() or guard.is_symlink():
            if guard.is_dir() and not guard.is_symlink(): os.chmod(guard, 0o700)
            elif not guard.is_symlink(): os.chmod(guard, 0o600)
        return done, log.read_text() if log.exists() else ""

    def refused(self, setup):
        done, bearer = self.run_mms(setup, "send", "+15550100123", "--text", "hi")
        self.assertEqual(bearer, "", "bearer requested while the guard exists")
        self.assertEqual(done.returncode, 4, done.stdout + done.stderr)
        self.assertEqual(json.loads(done.stdout)["status"], "Refused")

    def test_valid_policy_refuses(self):
        self.refused(lambda g: g.write_text("flip-dial-guard 1\nsms +15550100123\nend\n"))

    def test_malformed_policy_refuses(self):
        self.refused(lambda g: g.write_text("nonsense"))

    def test_empty_file_refuses(self):
        self.refused(lambda g: g.write_text(""))

    def test_unreadable_policy_refuses(self):
        def setup(g): g.write_text("flip-dial-guard 1\nend\n"); os.chmod(g, 0)
        self.refused(setup)

    def test_directory_refuses(self):
        self.refused(lambda g: g.mkdir())

    def test_dangling_link_refuses(self):
        self.refused(lambda g: g.symlink_to(g.parent / "missing"))

    @unittest.skipIf(os.geteuid() == 0, "root can search any directory")
    def test_a_location_that_cannot_be_searched_refuses(self):
        def setup(g):
            g.mkdir(); os.chmod(g, 0)
            return g / "dial-guard"                     # lstat fails with EACCES: cannot tell, so armed
        self.refused(setup)

    def test_attachment_and_subject_do_not_bypass(self):
        att = self.base / "a.txt"; att.write_text("x")
        done, bearer = self.run_mms(lambda g: g.write_text("x"), "send", "+15550100123", "--attach", str(att), "--subject", "s")
        self.assertEqual((bearer, done.returncode), ("", 4))

    def test_without_guard_the_send_reaches_the_bearer(self):
        done, bearer = self.run_mms(lambda g: None, "send", "+15550100123", "--text", "hi")
        self.assertIn("up mms", bearer)        # the fake bearer then fails: exit 1, not a refusal
        self.assertEqual(done.returncode, 1)

    def test_download_is_not_blocked(self):
        done, bearer = self.run_mms(lambda g: g.write_text("x"), "download", "1")
        self.assertNotEqual(done.returncode, 4)


if __name__ == "__main__":
    unittest.main(verbosity=1)

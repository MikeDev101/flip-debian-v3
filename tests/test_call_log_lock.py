"""flip-call-log takes its lock opened read-only: the interface's user can take a lock another user made (root, when a
root reader ran first after a boot). Opened for appending, it refused that user and Call history showed "Calls
unavailable" until a reboot (seen on the phone). Reproduced here with a lock the caller may read but not write."""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-call-log"


def load():
    loader = importlib.machinery.SourceFileLoader("flip_call_log", str(SCRIPT))
    spec = importlib.util.spec_from_loader("flip_call_log", loader)
    module = importlib.util.module_from_spec(spec); loader.exec_module(module)
    return module


class FakeStore:
    def __init__(self, *a, **k):
        self.db, self.sync = None, None

    def unread(self):
        return 3

    def close(self):
        pass


@unittest.skipIf(os.geteuid() == 0, "root opens anything: the case needs a user who may not write the lock")
class Lock(unittest.TestCase):
    def test_a_lock_the_caller_cannot_write_is_still_taken(self):
        tool = load()
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "flip-call-log.lock"
            lock.write_text(""); lock.chmod(0o444)                  # as root's 0644 lock is to the interface's user
            with mock.patch.object(tool, "LOCK", str(lock)), mock.patch.object(tool, "CallStore", FakeStore), \
                 mock.patch.object(tool, "catch_up", lambda *a: None), mock.patch.object(sys, "argv", ["flip-call-log", "count"]), \
                 mock.patch("builtins.print") as printed:
                tool.main()
            printed.assert_any_call(3)
            self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o444)   # untouched

    def test_absent_lock_is_made_and_a_link_is_refused(self):
        tool = load()
        with tempfile.TemporaryDirectory() as tmp:
            lock = Path(tmp) / "made.lock"
            with mock.patch.object(tool, "LOCK", str(lock)), mock.patch.object(tool, "CallStore", FakeStore), \
                 mock.patch.object(tool, "catch_up", lambda *a: None), mock.patch.object(sys, "argv", ["flip-call-log", "count"]), \
                 mock.patch("builtins.print"):
                tool.main()
            self.assertTrue(lock.is_file())
            target = Path(tmp) / "target"; target.write_text("keep")
            link = Path(tmp) / "link.lock"; link.symlink_to(target)
            with mock.patch.object(tool, "LOCK", str(link)), mock.patch.object(tool, "CallStore", FakeStore), \
                 mock.patch.object(tool, "catch_up", lambda *a: None), mock.patch.object(sys, "argv", ["flip-call-log", "count"]):
                with self.assertRaises(OSError):
                    tool.main()
            self.assertEqual(target.read_text(), "keep")


if __name__ == "__main__":
    unittest.main()

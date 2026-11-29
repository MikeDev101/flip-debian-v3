#!/usr/bin/env python3
"""flip-lock: set, check, change and clear a PIN or password; wrong tries wait as AOSP's GateKeeper; the secret is
never stored; an unreadable state never reads as "no lock"; a reboot never shortens a wait."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "tools/platform/atomic-file"))
import flip_atomic  # noqa: E402
spec = importlib.util.spec_from_file_location("flip_lock", HERE / "flip_lock.py")
lock = importlib.util.module_from_spec(spec); spec.loader.exec_module(lock)


class Lock(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-lock-build-")
        cls.lib = Path(cls.build.name) / "atomic.so"
        subprocess.run(["cc", "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-o", str(cls.lib),
                        str(ROOT / "tools/platform/atomic-file/flip_atomic.c")], check=True)
        cls.saved = (flip_atomic._native, os.environ.get("FLIP_ATOMIC_LIBRARY"))
        os.environ["FLIP_ATOMIC_LIBRARY"] = str(cls.lib); flip_atomic._native = None

    @classmethod
    def tearDownClass(cls):
        flip_atomic._native = cls.saved[0]
        if cls.saved[1] is None: os.environ.pop("FLIP_ATOMIC_LIBRARY", None)
        else: os.environ["FLIP_ATOMIC_LIBRARY"] = cls.saved[1]
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name) / "lock"; self.boot = Path(self.tmp.name) / "boot_id"
        self.boot.write_text("boot-a\n")
        patcher = mock.patch.dict(os.environ, FLIP_LOCK_DIR=str(self.dir), FLIP_LOCK_BOOT_ID=str(self.boot))
        patcher.start(); self.addCleanup(patcher.stop)
        self.clock = [1000.0]
        clock = mock.patch.object(lock.time, "monotonic", side_effect=lambda: self.clock[0])
        clock.start(); self.addCleanup(clock.stop)
        lock.ITERATIONS = 1000                                           # the real count is tested once below

    def run_lock(self, *argv, stdin=""):
        out = io.StringIO()
        with mock.patch.object(sys, "stdin", io.StringIO(stdin)), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(io.StringIO()):
            code = lock.main(list(argv))
        return code, out.getvalue().strip()

    def test_set_check_change_clear(self):
        self.assertEqual(self.run_lock("status"), (0, "none"))
        self.assertEqual(self.run_lock("check", stdin="1234\n")[0], 3)
        self.assertEqual(self.run_lock("set", "pin", stdin="\n2580\n")[0], 0)
        self.assertEqual(self.run_lock("status"), (0, "pin"))
        self.assertEqual(self.run_lock("check", stdin="2580\n")[0], 0)
        self.assertEqual(self.run_lock("check", stdin="0000\n")[0], 1)
        self.assertEqual(self.run_lock("set", "password", stdin="0000\nsecret1\n")[0], 1)   # the current one needed
        self.assertEqual(self.run_lock("set", "password", stdin="2580\nsecret1\n")[0], 0)
        self.assertEqual(self.run_lock("status"), (0, "password"))
        self.assertEqual(self.run_lock("clear", stdin="2580\n")[0], 1)
        self.assertEqual(self.run_lock("clear", stdin="secret1\n")[0], 0)
        self.assertEqual(self.run_lock("status"), (0, "none"))

    def test_the_secret_is_never_stored_and_files_are_private(self):
        self.run_lock("set", "pin", stdin="\n2580\n")
        text = (self.dir / "credential").read_text()
        self.assertNotIn("2580", text)
        stored = json.loads(text)
        self.assertEqual(len(bytes.fromhex(stored["salt"])), 16)
        self.assertEqual(self.dir.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.dir / "credential").stat().st_mode & 0o777, 0o600)
        self.run_lock("set", "pin", stdin="2580\n2580\n")                # the same PIN again: a new salt
        self.assertNotEqual(json.loads((self.dir / "credential").read_text())["salt"], stored["salt"])

    def test_codes_as_stock(self):
        for kind, secret, ok in (("pin", "123", False), ("pin", "1234", True), ("pin", "1" * 16, True),
                                 ("pin", "1" * 17, False), ("pin", "12a4", False), ("pin", "١٢٣٤", False),
                                 ("password", "1234", False), ("password", "abc1", True), ("password", "a\tbc", False)):
            with self.subTest(kind=kind, secret=secret):
                self.assertEqual(self.run_lock("set", kind, stdin="\n" + secret + "\n")[0] == 0, ok)
                self.run_lock("clear", stdin=secret + "\n")

    def test_wrong_tries_wait_as_gatekeeper(self):
        self.assertEqual([lock.retry_timeout(n) for n in (0, 1, 4, 5, 6, 10, 11, 29, 30, 40, 139, 140)],
                         [0, 0, 0, 30, 0, 30, 30, 30, 30, 60, 30 << 10, 86400])
        self.run_lock("set", "pin", stdin="\n2580\n")
        for _ in range(4):
            self.assertEqual(self.run_lock("check", stdin="0000\n"), (1, ""))
        self.assertEqual(self.run_lock("check", stdin="0000\n"), (1, "wait 30"))
        self.assertEqual(self.run_lock("check", stdin="2580\n"), (2, "wait 30"))   # even the right one waits
        self.assertEqual(self.run_lock("status"), (0, "pin\nwait 30"))
        self.clock[0] += 29.5
        self.assertEqual(self.run_lock("check", stdin="2580\n"), (2, "wait 1"))
        self.clock[0] += 1
        self.assertEqual(self.run_lock("check", stdin="2580\n")[0], 0)            # right: the count starts over
        for _ in range(4):
            self.run_lock("check", stdin="0000\n")
        self.assertEqual(self.run_lock("check", stdin="0000\n"), (1, "wait 30"))

    def test_a_reboot_never_shortens_a_wait_and_keeps_the_count(self):
        self.run_lock("set", "pin", stdin="\n2580\n")
        for _ in range(5):
            self.run_lock("check", stdin="0000\n")
        self.clock[0] += 25
        self.boot.write_text("boot-b\n"); self.clock[0] = 3.0             # rebooted: monotonic starts again
        self.assertEqual(self.run_lock("check", stdin="2580\n"), (2, "wait 30"))
        self.clock[0] += 30
        self.assertEqual(self.run_lock("check", stdin="0000\n"), (1, ""))   # the 6th: no wait, the count kept
        self.assertEqual(json.loads((self.dir / "failures").read_text())["count"], 6)

    def test_unreadable_state_is_never_no_lock(self):
        self.run_lock("set", "pin", stdin="\n2580\n")
        (self.dir / "credential").write_text("{broken")
        with self.assertRaises(RuntimeError):
            self.run_lock("check", stdin="2580\n")
        with self.assertRaises(RuntimeError):
            self.run_lock("status")

    def test_a_failed_write_leaves_the_old_lock(self):
        self.run_lock("set", "pin", stdin="\n2580\n")
        before = (self.dir / "credential").read_bytes()
        with mock.patch.object(flip_atomic, "write_bytes", side_effect=OSError(28, "full")):
            with self.assertRaises(OSError):
                self.run_lock("set", "pin", stdin="2580\n1111\n")
        self.assertEqual((self.dir / "credential").read_bytes(), before)
        self.assertEqual(self.run_lock("check", stdin="2580\n")[0], 0)

    def test_the_real_iteration_count(self):
        lock.ITERATIONS = 200000
        self.run_lock("set", "pin", stdin="\n2580\n")
        self.assertEqual(json.loads((self.dir / "credential").read_text())["iterations"], 200000)
        self.assertEqual(self.run_lock("check", stdin="2580\n")[0], 0)


if __name__ == "__main__":
    unittest.main()

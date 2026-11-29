"""Exercise the real suspend loop against a temporary directory, never live sysfs."""
import contextlib
import errno
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import tempfile
import time
import unittest


SOURCE = Path(__file__).resolve().parents[3] / "build/tools/flip-suspendd.c"


class SuspendDaemon(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory(prefix="flip-suspend-test-")
        cls.addClassCleanup(temp.cleanup)
        directory = Path(temp.name)
        cls.root = directory / "fixture"
        cls.binary = directory / "flip-suspendd"
        cc = shlex.split(os.environ.get("CC", "cc"))
        subprocess.run([*cc, "-std=c11", "-Wall", "-Wextra", "-Werror", "-O2", "-DFLIP_RUN_ROOT=flip_run_env_owner()",
                        "-DFLIP_SUSPEND_ROOT=" + json.dumps(str(cls.root)), str(SOURCE),
                        "-o", str(cls.binary)], check=True)

    def setUp(self):
        shutil.rmtree(self.root, ignore_errors=True)
        self.config = self.root / "etc/flip/autosuspend"
        self.inhibitor = self.root / "run/flip-nosuspend"
        self.count = self.root / "sys/power/wakeup_count"
        self.state = self.count.with_name("state")
        for path in (self.config, self.inhibitor, self.count):
            path.parent.mkdir(parents=True)
        self.count.write_bytes(b"42\n")
        self.state.touch()
        # a development phone (the tests below were written for it): suspend only with /etc/flip/autosuspend
        self.devmode = self.root / "state/devmode"
        self.devmode.parent.mkdir(parents=True)
        self.devmode.touch()

    def start(self):
        self.process = subprocess.Popen([self.binary], stdin=subprocess.DEVNULL,
                                        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.proc = Path("/proc") / str(self.process.pid)
        self.addCleanup(self.stop, self.process)

    def stop(self, process=None):
        process = process or self.process
        if process.poll() is None:
            process.terminate()
        try:
            _, stderr = process.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            self.fail("SIGTERM did not release the daemon")
        return process.returncode, stderr

    def until(self, ready, message, seconds=2):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if self.process.poll() is not None:
                status, stderr = self.stop()
                self.fail(f"daemon exited {status}: {stderr!r}")
            if ready():
                return
            time.sleep(0.01)
        self.fail(message)

    def suspended(self):
        return self.state.read_bytes() == b"mem\n"

    def watched_inodes(self):
        inodes = set()
        for fd in (self.proc / "fdinfo").iterdir():
            try:
                lines = fd.read_text().splitlines()
            except FileNotFoundError:
                continue
            for line in lines:
                if line.startswith("inotify "):
                    inode = next(field for field in line.split() if field.startswith("ino:"))
                    inodes.add(int(inode[4:], 16))
        return inodes

    def wait_for_watches(self, *directories):
        inodes = {directory.stat().st_ino for directory in directories}
        self.until(lambda: self.watched_inodes() == inodes, f"watches did not settle on {directories}")

    def switches(self):
        info = (self.proc / "status").read_text().splitlines()
        line = next(line for line in info if line.startswith("voluntary_ctxt_switches:"))
        return int(line.split()[1])

    def wait_for_sleep(self):
        self.until(lambda: "nanosleep" in (self.proc / "wchan").read_text(), "daemon did not settle before retry")

    def open_paths(self):
        paths = []
        for fd in (self.proc / "fd").iterdir():
            try:
                paths.append(fd.readlink())
            except FileNotFoundError:
                continue
        return paths

    @contextlib.contextmanager
    def lead_count_read_into_fifo(self):
        self.count.unlink()
        os.mkfifo(self.count)
        self.start()

        writer = None

        def reader_started():
            nonlocal writer
            try:
                writer = os.open(self.count, os.O_WRONLY | os.O_NONBLOCK)
            except OSError as error:
                if error.errno == errno.ENXIO:
                    return False
                raise
            return True

        self.until(reader_started, "the daemon never entered the wakeup_count open")
        try:
            self.until(lambda: self.count in self.open_paths(), "the daemon never opened wakeup_count")
            yield writer
        finally:
            os.close(writer)

    def test_disabled_idles_and_enable_is_immediate(self):
        self.start()
        self.wait_for_watches(self.config.parent)
        self.until(lambda: self.switches() > 0, "the daemon did not block")
        blocked = self.switches()
        for _ in range(20):
            self.inhibitor.touch()
            self.inhibitor.unlink()
        time.sleep(0.1)
        self.assertEqual(self.switches(), blocked)
        self.assertEqual(self.state.read_bytes(), b"")
        self.assertEqual((self.proc / "task" / str(self.process.pid) / "children").read_text(), "")
        self.config.touch()
        self.until(self.suspended, "enabling suspend did not trigger an attempt")

    def test_production_suspends_by_default(self):
        """No /state/devmode and no /etc/flip/autosuspend: a phone as shipped suspends (standby needs it)."""
        self.devmode.unlink()
        self.start()
        self.until(self.suspended, "a phone without devmode did not suspend by default")

    def test_bringup_root_never_suspends(self):
        """Stage 1's bring-up root has no devmode yet and an install running over USB: never, even when asked."""
        self.devmode.unlink(); self.config.touch()
        (self.root / "run/flip-root").write_text("legacy\n")
        self.start()
        self.wait_for_watches(self.config.parent)
        self.until(lambda: self.switches() > 0, "the daemon did not block")
        time.sleep(0.3)
        self.assertEqual(self.state.read_bytes(), b"")
        (self.root / "run/flip-root").write_text("main\n")            # the main root: as usual
        self.config.touch()                                            # a policy event makes it look again
        self.until(self.suspended, "the main root did not suspend")

    def test_development_suspends_when_asked(self):
        self.config.touch()
        self.start()
        self.until(self.suspended, "devmode with /etc/flip/autosuspend did not suspend")

    def test_only_roots_inhibitor_counts(self):
        """/run/flip-nosuspend and the bring-up root's /run/flip-root count only as root's regular files
        (flip-run-file.h): a link to one, as another user could plant, neither keeps the phone awake nor
        makes it the bring-up root."""
        self.config.touch()
        elsewhere = self.root / "elsewhere"; elsewhere.write_text("legacy\n")
        self.inhibitor.symlink_to(elsewhere)
        (self.root / "run/flip-root").symlink_to(elsewhere)
        self.start()
        self.until(self.suspended, "a planted link kept the phone awake")

    def test_inhibited_watches_run_until_marker_removed(self):
        self.config.touch()
        self.inhibitor.touch()
        self.start()
        self.wait_for_watches(self.config.parent, self.inhibitor.parent)
        self.assertEqual(self.state.read_bytes(), b"")
        self.inhibitor.unlink()
        self.until(self.suspended, "removing the inhibitor did not trigger an attempt")

    def test_recovers_a_replaced_config_directory(self):
        self.start()
        self.wait_for_watches(self.config.parent)
        self.config.parent.rename(self.config.parent.with_name("old"))
        self.wait_for_watches(self.config.parent.parent)
        self.config.parent.mkdir()
        self.config.touch()
        self.until(self.suspended, "daemon lost the renewed configuration directory")

    def test_recovers_a_replaced_run_directory_without_suspend(self):
        self.config.touch()
        self.inhibitor.touch()
        self.start()
        self.wait_for_watches(self.config.parent, self.inhibitor.parent)
        self.inhibitor.parent.rename(self.root / "old-run")
        self.wait_for_watches(self.config.parent, self.root)
        replacement = self.root / "replacement"
        replacement.mkdir()
        (replacement / self.inhibitor.name).touch()
        replacement.rename(self.inhibitor.parent)
        self.wait_for_watches(self.config.parent, self.inhibitor.parent)
        self.assertEqual(self.state.read_bytes(), b"")
        self.inhibitor.unlink()
        self.until(self.suspended, "daemon lost the inhibitor in the renewed run directory")

    def test_rechecks_both_policy_flags_after_blocking_count(self):
        for disable in (True, False):
            with self.subTest(disable=disable):
                self.config.touch()
                with self.lead_count_read_into_fifo() as writer:
                    if disable:
                        self.config.unlink()
                    else:
                        self.inhibitor.touch()
                    self.count.unlink()
                    self.count.touch()
                    os.write(writer, b"42\n")
                    if disable:
                        self.wait_for_watches(self.config.parent)
                    else:
                        self.wait_for_watches(self.config.parent, self.inhibitor.parent)
                    self.assertEqual(self.count.read_bytes(), b"")
                    self.assertEqual(self.state.read_bytes(), b"")
                self.stop()
                self.inhibitor.unlink(missing_ok=True)

    def test_preserves_wakeup_count_handshake_and_three_second_settle(self):
        self.config.touch()
        with self.lead_count_read_into_fifo() as writer:
            self.count.unlink()
            self.count.touch()
            began = time.monotonic()
            os.write(writer, b"65535\n")
            self.until(self.suspended, "the count was accepted but suspend was not requested")
            self.assertEqual(self.count.read_bytes(), b"65535\n")
        self.state.write_bytes(b"")
        self.until(self.suspended, "no next attempt after settling", seconds=5)
        self.assertGreaterEqual(time.monotonic() - began, 2.9)

    def test_rejected_count_write_never_requests_suspend(self):
        self.config.touch()
        with self.lead_count_read_into_fifo() as writer:
            self.count.unlink()
            self.count.mkdir()  # The read succeeded; reopening this name to write fails.
            os.write(writer, b"42\n")
            self.wait_for_sleep()
        self.assertEqual(self.state.read_bytes(), b"")

    def test_invalid_count_files_never_request_suspend(self):
        self.config.touch()
        for sample in (None, b"", b"42", b"-1\n", b"1\n2\n", b"4294967296\n", b"twelve\n"):
            with self.subTest(sample=sample):
                if sample is None:
                    self.count.unlink()
                else:
                    self.count.write_bytes(sample)
                self.start()
                self.wait_for_sleep()
                self.assertEqual(self.state.read_bytes(), b"")
                self.stop()

    def test_sigterm_while_waiting_for_policy(self):
        self.start()
        self.wait_for_watches(self.config.parent)
        self.assertEqual(self.stop(), (-signal.SIGTERM, b""))
        self.assertEqual(self.state.read_bytes(), b"")

    def test_sigterm_during_blocking_count_read(self):
        self.config.touch()
        with self.lead_count_read_into_fifo():
            self.assertEqual(self.stop(), (-signal.SIGTERM, b""))
        self.assertEqual(self.state.read_bytes(), b"")


if __name__ == "__main__":
    unittest.main()

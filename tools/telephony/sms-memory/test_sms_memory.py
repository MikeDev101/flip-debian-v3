"""Proactive SMS memory report (RIL 102) at stock's FULL level, against the real adapter with a fake RIL.

The adapter is built with -DFLIP_RILD_HOST_TEST from FLIP_SMS_MEMORY_TREE (default: this repository). Usable
space is set per test through statvfs_shim.so (LD_PRELOAD, host test only): statvfs of the spool directory answers
f_bavail from a file the test writes. FLIP_TEST_MEMORY_CHECK_MS shortens the healthy check (30 s on the phone);
FLIP_TEST_MEMORY_FAST the existing fault retry. Reports are read from the fake RIL's "TEST SMS memory N" events.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
TREE = Path(os.environ.get("FLIP_SMS_MEMORY_TREE", HERE.parents[2]))
MIB = 1024 * 1024
PLENTY = 64 * MIB
PERIOD = 0.1                      # FLIP_TEST_MEMORY_CHECK_MS below, in seconds


class SmsMemory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-sms-memory-build-")
        out = Path(cls.build.name)
        cls.binary, cls.shim = out / "rild", out / "statvfs_shim.so"
        subprocess.run(["cc", "-shared", "-fPIC", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(cls.shim),
                        str(HERE / "statvfs_shim.c"), "-ldl"], check=True)
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), str(TREE / "build/tools/flip-rild.c"),
                        str(TREE / "tools/telephony/signal/signal_level.c"),
                        str(TREE / "tools/telephony/signal/data_registration.c"),
                        str(TREE / "tools/telephony/sar/wifi_sar.c")], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-sms-memory-")
        self.root = Path(self.tmp.name)
        self.state = self.root / "state"; self.state.mkdir()
        self.inbox = self.root / "inbox"; self.inbox.mkdir()
        self.sock = self.root / "radio"
        self.free_file = self.root / "usable"; self.free(PLENTY)
        self.statvfs_log = self.root / "statvfs.log"
        (self.root / "battery").write_text("Full\n"); (self.root / "brightness").write_text("120\n")
        self.env = dict(os.environ, FLIP_MODEM_SOCK=str(self.sock), FLIP_DEVICE_DIR=str(self.state),
                        FLIP_DEVICE_BATTERY=str(self.root / "battery"),
                        FLIP_DEVICE_DISPLAY=str(self.root / "brightness"),
                        FLIP_SMS_INBOX=str(self.inbox), FLIP_RADIO_SHUTDOWN_MARKER=str(self.root / "shutdown"),
                        LD_PRELOAD=str(self.shim), FLIP_TEST_STATVFS_DIR=str(self.inbox),
                        FLIP_TEST_STATVFS_FILE=str(self.free_file), FLIP_TEST_STATVFS_LOG=str(self.statvfs_log),
                        FLIP_TEST_MEMORY_CHECK_MS=str(int(PERIOD * 1000)))
        self.process = None

    def tearDown(self):
        if self.process:
            self.process.terminate(); self.process.wait(timeout=3)
        self.tmp.cleanup()

    # -- helpers -----------------------------------------------------------------------------------------------
    def free(self, usable):
        temporary = self.free_file.with_suffix(".new")
        temporary.write_text(f"{usable}\n"); os.replace(temporary, self.free_file)

    def start(self):
        self.process = subprocess.Popen([self.binary], env=self.env)
        self.wait(lambda: self.sock.exists() and self.memory()["applied"] in (0, 1) and not self.memory()["inflight"])

    def wait(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while True:
            if self.process:
                self.assertIsNone(self.process.poll(), "the adapter exited")
            try:
                if predicate():
                    return
            except (OSError, ValueError):
                pass
            if time.monotonic() > deadline:
                self.fail(f"deadline; reports {self.reports()}, state {self.memory_or_none()}")
            time.sleep(0.01)

    def command(self, text):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(2); s.connect(str(self.sock)); s.sendall(text.encode() + b"\n"); s.shutdown(socket.SHUT_WR)
            out = b""
            while chunk := s.recv(4096):
                out += chunk
        return out

    def memory(self):
        return json.loads(self.command("AT+FLIPMEMORYSTATE").splitlines()[0])

    def memory_or_none(self):
        try:
            return self.memory()
        except (OSError, ValueError):
            return None

    def events(self):
        path = Path(str(self.sock) + ".events")
        return path.read_text() if path.exists() else ""

    def reports(self):
        """Every RIL 102 the adapter sent, in order: 0 full, 1 available."""
        return [int(line.rsplit(" ", 1)[1]) for line in self.events().splitlines() if " TEST SMS memory " in line]

    def checks(self):
        return self.statvfs_log.read_text().count("statvfs") if self.statvfs_log.exists() else 0

    def settled(self, value):
        state = self.memory()
        return state["applied"] == value and state["desired"] == value and not state["inflight"] and \
            state["blocked"] == (value == 0)

    def quiet(self, periods=8):
        """Wait PERIODS healthy checks and prove they ran (a silence without checks proves nothing)."""
        before = self.checks()
        time.sleep(periods * PERIOD)
        self.assertGreaterEqual(self.checks() - before, periods // 2, "the periodic check did not run")

    def break_inbox(self):
        """The spool path made a regular file: every save fails (the adapter's check may recreate the directory
        between our rmdir and the rename, so retry)."""
        blocker = self.root / "blocker"
        blocker.write_text("not a directory")
        for _ in range(200):
            try:
                self.inbox.rmdir()
            except FileNotFoundError:
                pass
            try:
                os.rename(blocker, self.inbox)
                return
            except OSError:
                time.sleep(0.001)
        self.fail("could not replace the spool directory")

    def mend_inbox(self):
        self.inbox.unlink(); self.inbox.mkdir()
        (self.state / "storage").write_text("1\n")        # flip-sms-event's nudge after the spool is drained

    # -- boot --------------------------------------------------------------------------------------------------
    def test_boot_reports_available_and_then_stays_silent_while_nothing_changes(self):
        self.start(); self.wait(lambda: self.settled(1))
        at_boot = self.reports()
        self.assertTrue(at_boot and set(at_boot) == {1}, at_boot)
        self.quiet()
        self.assertEqual(self.reports(), at_boot)

    def test_boot_at_the_full_level_reports_full_and_never_available(self):
        self.env["FLIP_TEST_MEMORY_FAST"] = "1"            # the fault retry measures again every 100 ms
        self.free(1 * MIB); self.start(); self.wait(lambda: self.settled(0))
        self.quiet()
        self.assertEqual(set(self.reports()), {0})

    # -- the proactive report ------------------------------------------------------------------------------------
    def test_usable_space_at_1_mib_is_reported_full_without_any_failed_save(self):
        self.start(); self.wait(lambda: self.settled(1)); before = len(self.reports())
        self.free(1 * MIB)
        self.wait(lambda: self.settled(0), timeout=2)
        self.assertEqual(self.reports()[before:], [0])
        events = self.events()
        self.assertIn("+FLIPSMS: storage at the full threshold", events)
        self.assertNotIn("TEST SMS ACK rejected", events)

    def test_one_block_above_1_mib_is_not_full(self):
        self.start(); self.wait(lambda: self.settled(1)); before = len(self.reports())
        self.free(1 * MIB + 4096)
        self.quiet()
        self.assertEqual(self.reports()[before:], [])
        self.assertTrue(self.settled(1))

    def test_rise_reports_available_once_and_a_second_fall_is_seen(self):
        self.env["FLIP_TEST_MEMORY_FAST"] = "1"            # the fault retry, 30 s on the phone like stock's check
        self.start(); self.wait(lambda: self.settled(1)); before = len(self.reports())
        self.free(512 * 1024); self.wait(lambda: self.settled(0), timeout=2)
        time.sleep(8 * PERIOD)
        self.free(1 * MIB + 4096)
        self.wait(lambda: self.settled(1), timeout=2)
        self.quiet()
        self.free(0); self.wait(lambda: self.settled(0), timeout=2)
        self.quiet()
        self.assertEqual(self.reports()[before:], [0, 1, 0])
        self.assertEqual(list(self.inbox.glob(".memory-check-*")), [])

    def test_healthy_checks_never_write_to_the_spool(self):
        self.start(); self.wait(lambda: self.settled(1))
        stamp = self.inbox.stat().st_mtime_ns
        self.quiet(10)
        self.assertEqual(self.inbox.stat().st_mtime_ns, stamp, "a healthy check created a file in the spool")

    def test_storage_nudge_checks_at_once(self):
        self.env["FLIP_TEST_MEMORY_CHECK_MS"] = "600000"
        self.start(); self.wait(lambda: self.settled(1)); before = len(self.reports())
        self.free(1 * MIB)
        time.sleep(0.3); self.assertEqual(self.reports()[before:], [])
        (self.state / "storage").write_text("1\n")
        self.wait(lambda: self.settled(0), timeout=2)
        self.assertEqual(self.reports()[before:], [0])

    # -- one state with the failed-save path -------------------------------------------------------------------
    def test_failed_save_after_the_proactive_report_sends_no_second_full(self):
        self.env["FLIP_TEST_MEMORY_FAST"] = "1"
        self.start(); self.wait(lambda: self.settled(1)); before = len(self.reports())
        self.free(1 * MIB); self.wait(lambda: self.settled(0), timeout=2)
        self.break_inbox()
        self.command("AT+TESTSMS")
        self.wait(lambda: "TEST SMS ACK rejected" in self.events())
        self.free(PLENTY)                                  # space back, but saving still fails
        time.sleep(8 * PERIOD)
        self.assertTrue(self.settled(0), self.memory())
        self.mend_inbox()
        self.wait(lambda: self.settled(1), timeout=2)
        self.assertEqual(self.reports()[before:], [0, 1])

    def test_check_never_undoes_a_failed_save(self):
        self.start(); self.wait(lambda: self.settled(1)); before = len(self.reports())
        self.break_inbox()
        self.command("AT+TESTSMS")
        self.wait(lambda: self.settled(0), timeout=2)
        time.sleep(8 * PERIOD)                             # usable space is plenty all along
        self.assertTrue(self.settled(0), self.memory())
        self.mend_inbox(); self.wait(lambda: self.settled(1), timeout=2)
        self.free(1 * MIB); self.wait(lambda: self.settled(0), timeout=2)
        self.assertEqual(self.reports()[before:], [0, 1, 0])

    def test_a_refused_full_report_is_retried_until_the_modem_takes_it(self):
        refuse = self.root / "refuse"; refuse.write_text("0\n")
        self.env.update(FLIP_TEST_MEMORY_FAIL_FILE=str(refuse), FLIP_TEST_MEMORY_FAST="1")
        self.start(); self.wait(lambda: self.settled(1))
        self.free(1 * MIB)
        self.wait(lambda: self.reports().count(0) >= 2, timeout=5)
        self.assertNotEqual(self.memory()["applied"], 0)
        refuse.unlink()
        self.wait(lambda: self.settled(0), timeout=5)
        self.assertEqual(self.reports()[-1], 0)
        self.assertNotIn(1, self.reports()[self.reports().index(0):])

    # -- wakeup cost ---------------------------------------------------------------------------------------------
    def test_one_check_per_period(self):
        self.env["FLIP_TEST_MEMORY_CHECK_MS"] = "200"
        self.start(); self.wait(lambda: self.settled(1))
        before = self.checks(); time.sleep(2.0); count = self.checks() - before
        self.assertTrue(7 <= count <= 12, f"{count} checks in 2 s at a 200 ms period")

    def test_production_period_adds_no_wakeup_within_a_second(self):
        del self.env["FLIP_TEST_MEMORY_CHECK_MS"]           # the phone's 30 s
        self.start(); self.wait(lambda: self.settled(1))
        def switches():
            status = Path(f"/proc/{self.process.pid}/task/{self.process.pid}/status").read_text()
            return sum(int(line.split(":")[1]) for line in status.splitlines() if "ctxt_switches:" in line)
        time.sleep(0.2); first = switches(); time.sleep(1.0)
        self.assertLessEqual(switches() - first, 2)


if __name__ == "__main__":
    unittest.main()

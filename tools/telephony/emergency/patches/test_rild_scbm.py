"""flip-rild SMS callback mode (text-to-911).
python3 -I tools/telephony/emergency/patches/test_rild_scbm.py"""
import os
from pathlib import Path
import socket
import sys
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0,str(ROOT/"tools/telephony"))
from radio_fixture import wait_for_listener

SOURCES = ["build/tools/flip-rild.c", "tools/telephony/signal/signal_level.c",
           "tools/telephony/signal/data_registration.c", "tools/telephony/sar/wifi_sar.c"]


def setUpModule():
    if not (ROOT / "build/tools/rild-scbm.h").exists():
        raise unittest.SkipTest("patch 0003-rild-scbm is not applied to this tree")


class CallbackMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-scbm-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), *[str(ROOT / s) for s in SOURCES]], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def start(self, **extra):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-scbm-")
        root = Path(self.directory.name)
        self.path, self.device = root / "radio.sock", root / "device"
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(root / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(root / "shutting-down"), FLIP_DEVICE_DIR=str(self.device), **extra)
        self.process = subprocess.Popen([self.binary], env=env)
        wait_for_listener(self.process,self.path)

    def tearDown(self):
        self.process.terminate()
        self.process.wait(timeout=5)
        self.directory.cleanup()

    def request(self, text):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(str(self.path))
            s.sendall(text.encode() + b"\n")
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
        return reply.decode()

    def events(self):
        return Path(str(self.path) + ".events").read_text()

    def test_the_phone_leaves_the_mode_itself_after_five_minutes(self):
        """Stock Op12SCBMManager: each entry starts 300 000 ms again with a wake lock; then the lock goes and
        request 11013 is sent once (here 0.6 s instead of stock's 300 s: FLIP_TEST_SCM_EXIT_MS, host builds only)."""
        self.start(FLIP_TEST_SCM_EXIT_MS="600")
        self.request("AT+TESTSCBM=1")
        self.wait_for("TEST wake lock flip-scbm on")
        self.wait_for("+FLIPSCBM: timed out", 5)
        events = self.events()
        self.assertLess(events.index("TEST wake lock flip-scbm off"), events.index("TEST text callback mode exit request"))
        self.wait_for("+FLIPSCBM: exited", 5)
        self.assertEqual((self.device / "scbm-ends").read_text(), "0\n")

    def wait_for(self, text, seconds=5.0):
        deadline = time.monotonic() + seconds
        while text not in self.events():
            self.assertLess(time.monotonic(), deadline, f"never: {text}")
            time.sleep(0.05)

    def test_enter_publish_and_user_exit(self):
        self.start()
        self.assertEqual(self.request("AT+FLIPSCBM?"), "+FLIPSCBM: 0\nOK\n")
        self.request("AT+TESTSCBM=1")
        self.assertEqual(self.request("AT+FLIPSCBM?"), "+FLIPSCBM: 1\nOK\n")
        self.assertEqual((self.device / "scbm").read_text(), "1\n")
        ends = int((self.device / "scbm-ends").read_text())               # the screen's countdown: 5 min from now
        self.assertTrue(time.time() + 295 <= ends <= time.time() + 302, ends)
        self.request("AT+TESTSCBM=1")                                   # repeated indication: one event
        self.assertEqual(self.events().count("+FLIPSCBM: entered"), 1)
        self.assertEqual(self.request("AT+FLIPSCBM=0"), "OK\n")
        self.assertIn("TEST text callback mode exit request", self.events())
        self.assertEqual(self.request("AT+FLIPSCBM?"), "+FLIPSCBM: 0\nOK\n")
        self.assertEqual((self.device / "scbm").read_text(), "0\n")
        self.assertIn("+FLIPSCBM: exited", self.events())
        self.assertEqual((self.device / "scbm-ends").read_text(), "0\n")

    def test_failed_exit_keeps_the_mode_and_bad_arguments_are_refused(self):
        self.start(FLIP_TEST_SCBM_FAIL="1")
        self.request("AT+TESTSCBM=1")
        self.assertIn("ERROR callback mode 2", self.request("AT+FLIPSCBM=0"))
        self.assertEqual(self.request("AT+FLIPSCBM?"), "+FLIPSCBM: 1\nOK\n")
        for bad in ("AT+FLIPSCBM=1", "AT+FLIPSCBM", "AT+FLIPSCBM=0;x"):
            self.assertIn("ERROR invalid callback mode request", self.request(bad))
        self.assertEqual(self.events().count("TEST text callback mode exit request"), 1)

    def test_state_does_not_survive_a_backend_restart(self):
        self.start()
        self.request("AT+TESTSCBM=1")
        self.assertEqual((self.device / "scbm").read_text(), "1\n")
        self.process.kill()
        self.process.wait(timeout=5)
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(self.device.parent / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(self.device.parent / "shutting-down"), FLIP_DEVICE_DIR=str(self.device))
        self.path.unlink(missing_ok=True)
        self.process = subprocess.Popen([self.binary], env=env)
        wait_for_listener(self.process,self.path)
        self.assertEqual((self.device / "scbm").read_text(), "0\n")
        self.assertEqual(self.request("AT+FLIPSCBM?"), "+FLIPSCBM: 0\nOK\n")

    def test_network_exit(self):
        self.start()
        self.request("AT+TESTSCBM=1")
        self.request("AT+TESTSCBM=0")
        self.assertEqual(self.request("AT+FLIPSCBM?"), "+FLIPSCBM: 0\nOK\n")


if __name__ == "__main__":
    unittest.main()

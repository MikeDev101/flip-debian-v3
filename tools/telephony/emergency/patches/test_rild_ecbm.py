"""flip-rild emergency callback mode.
python3 -I tools/telephony/emergency/patches/test_rild_ecbm.py"""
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
    if not (ROOT / "build/tools/rild-ecbm.h").exists():
        raise unittest.SkipTest("patch 0002-rild-ecbm is not applied to this tree")


class CallbackMode(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-ecbm-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), *[str(ROOT / s) for s in SOURCES]], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def start(self, **extra):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-ecbm-")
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

    def test_enter_publish_and_user_exit(self):
        self.start()
        self.assertEqual(self.request("AT+FLIPECBM?"), "+FLIPECBM: 0\nOK\n")
        self.request("AT+TESTECBM=1")
        self.assertEqual(self.request("AT+FLIPECBM?"), "+FLIPECBM: 1\nOK\n")
        self.assertEqual((self.device / "ecbm").read_text(), "1\n")
        self.request("AT+TESTECBM=1")                                   # repeated indication: one event
        self.assertEqual(self.events().count("+FLIPECBM: entered"), 1)
        self.assertEqual(self.request("AT+FLIPECBM=0"), "OK\n")
        self.assertIn("TEST callback mode exit request", self.events())
        self.assertEqual(self.request("AT+FLIPECBM?"), "+FLIPECBM: 0\nOK\n")
        self.assertEqual((self.device / "ecbm").read_text(), "0\n")
        self.assertIn("+FLIPECBM: exited", self.events())

    def test_failed_exit_keeps_the_mode_and_bad_arguments_are_refused(self):
        self.start(FLIP_TEST_ECBM_FAIL="1")
        self.request("AT+TESTECBM=1")
        self.assertIn("ERROR callback mode 2", self.request("AT+FLIPECBM=0"))
        self.assertEqual(self.request("AT+FLIPECBM?"), "+FLIPECBM: 1\nOK\n")
        for bad in ("AT+FLIPECBM=1", "AT+FLIPECBM", "AT+FLIPECBM=0;x"):
            self.assertIn("ERROR invalid callback mode request", self.request(bad))
        self.assertEqual(self.events().count("TEST callback mode exit request"), 1)

    def wait_for(self, text, seconds=5.0):
        deadline = time.monotonic() + seconds
        while text not in self.events():
            self.assertLess(time.monotonic(), deadline, f"never: {text}")
            time.sleep(0.05)

    def test_the_phone_leaves_the_mode_itself_after_the_exit_time(self):
        """Stock ImsPhone mExitEcmRunnable after ecm_exit_timer (here 0.6 s), a wake lock held all the while."""
        self.start(FLIP_TEST_ECM_EXIT_MS="600")
        started = time.monotonic()
        self.request("AT+TESTECBM=1")
        self.wait_for("TEST wake lock flip-ecbm on")
        ends = int((self.device / "ecbm-ends").read_text())                # the countdown's end, wall-clock seconds
        self.assertTrue(time.time() - 1 <= ends <= time.time() + 2, ends)
        self.wait_for("+FLIPECBM: exited", 5)
        self.assertEqual((self.device / "ecbm-ends").read_text(), "0\n")
        self.assertGreaterEqual(time.monotonic() - started, 0.55)
        events = self.events()
        self.assertLess(events.index("+FLIPECBM: timed out"), events.index("TEST callback mode exit request"))
        self.assertIn("TEST wake lock flip-ecbm off", events)
        self.assertEqual((self.device / "ecbm").read_text(), "0\n")

    def test_the_time_stops_while_a_call_is_up_and_starts_again_after_it(self):
        self.start(FLIP_TEST_ECM_EXIT_MS="800")
        self.request("AT+TESTECBM=1")
        self.request("AT+TESTCALLS=1:0"); self.request("AT+CLCC")        # a call up (the dispatcher calling back)
        time.sleep(1.6)
        self.assertNotIn("TEST callback mode exit request", self.events())
        self.request("AT+TESTCALLS=")                                     # the call ends
        self.request("AT+CLCC")
        ended = time.monotonic()
        self.wait_for("TEST callback mode exit request", 5)
        self.assertGreaterEqual(time.monotonic() - ended, 0.7)          # a whole exit time from the call's end

    def test_a_refused_timed_exit_is_said_and_the_mode_stays(self):
        self.start(FLIP_TEST_ECM_EXIT_MS="300", FLIP_TEST_ECBM_FAIL="1")
        self.request("AT+TESTECBM=1")
        self.wait_for("ERROR callback mode exit refused", 5)
        self.assertEqual(self.request("AT+FLIPECBM?"), "+FLIPECBM: 1\nOK\n")   # the modem may still end it
        self.assertIn("TEST wake lock flip-ecbm off", self.events())            # stock: released before asking
        time.sleep(0.8)
        self.assertEqual(self.events().count("TEST callback mode exit request"), 1)   # asked once, as stock

    def test_state_does_not_survive_a_backend_restart(self):
        self.start()
        self.request("AT+TESTECBM=1")
        self.assertEqual((self.device / "ecbm").read_text(), "1\n")
        self.process.kill()
        self.process.wait(timeout=5)
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(self.device.parent / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(self.device.parent / "shutting-down"), FLIP_DEVICE_DIR=str(self.device))
        self.path.unlink(missing_ok=True)
        self.process = subprocess.Popen([self.binary], env=env)
        wait_for_listener(self.process,self.path)
        self.assertEqual((self.device / "ecbm").read_text(), "0\n")
        self.assertEqual(self.request("AT+FLIPECBM?"), "+FLIPECBM: 0\nOK\n")

    def test_network_exit(self):
        self.start()
        self.request("AT+TESTECBM=1")
        self.request("AT+TESTECBM=0")
        self.assertEqual(self.request("AT+FLIPECBM?"), "+FLIPECBM: 0\nOK\n")


if __name__ == "__main__":
    unittest.main()

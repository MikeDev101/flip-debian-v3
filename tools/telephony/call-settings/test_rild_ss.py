"""flip-rild call settings (AT+FLIPSS, build/tools/rild-ss.h): each command reaches the stock request with
stock's payload, each answer comes back in its line, a refusal is an error, a malformed request never reaches the
radio, and the forwarding number never goes to the event stream.
python3 -I tools/telephony/call-settings/test_rild_ss.py"""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/telephony"))
from radio_fixture import wait_for_listener

SOURCES = ["build/tools/flip-rild.c", "tools/telephony/signal/signal_level.c",
           "tools/telephony/signal/data_registration.c", "tools/telephony/sar/wifi_sar.c"]


class CallSettings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-ss-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), *[str(ROOT / s) for s in SOURCES]], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def start(self, **extra):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-ss-")
        root = Path(self.directory.name)
        self.path = root / "radio.sock"
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(root / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(root / "shutting-down"), FLIP_DEVICE_DIR=str(root / "device"), **extra)
        self.process = subprocess.Popen([self.binary], env=env)
        wait_for_listener(self.process, self.path)

    def tearDown(self):
        if hasattr(self, "process"):
            self.process.terminate(); self.process.wait(timeout=5); self.directory.cleanup()

    def request(self, text):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5); s.connect(str(self.path)); s.sendall(text.encode() + b"\n"); s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
        return reply.decode()

    def events(self):
        return Path(str(self.path) + ".events").read_text()

    def test_queries_answer_in_their_lines(self):
        self.start()
        self.assertEqual(self.request("AT+FLIPSS=cw?"), "+FLIPSS: cw,1\nOK\n")
        self.assertIn("TEST ss 35 1,-1", self.events())                  # int[1]{voice}, as stock
        self.assertEqual(self.request("AT+FLIPSS=clir?"), "+FLIPSS: clir,0,4\nOK\n")
        self.assertEqual(self.request("AT+FLIPSS=cf?2"), "+FLIPSS: cf,2,1,1,20,+15550100123\nOK\n")
        self.assertIn("TEST ss 33 status=2 reason=2 class=1 toa=0 seconds=0 number=", self.events())
        self.assertEqual(self.request("AT+FLIPSS=cf?0"), "+FLIPSS: cf,0,0,1,0,\nOK\n")

    def test_sets_send_stock_payloads(self):
        self.start()
        self.assertEqual(self.request("AT+FLIPSS=cw,0"), "OK\n")
        self.assertIn("TEST ss 36 0,1", self.events())
        self.assertEqual(self.request("AT+FLIPSS=clir,1"), "OK\n")
        self.assertIn("TEST ss 32 1,-1", self.events())
        self.assertEqual(self.request("AT+FLIPSS=cf,3,2,+15550100123,25"), "OK\n")
        self.assertIn("TEST ss 34 status=3 reason=2 class=1 toa=145 seconds=25 number=+15550100123", self.events())
        self.assertEqual(self.request("AT+FLIPSS=cf,0,0"), "OK\n")
        self.assertIn("TEST ss 34 status=0 reason=0 class=1 toa=129 seconds=0 number=", self.events())

    def test_refusal_is_an_error(self):
        self.start(FLIP_TEST_SS="refuse")
        self.assertEqual(self.request("AT+FLIPSS=cw?"), "ERROR ss 38\n")
        self.assertEqual(self.request("AT+FLIPSS=cf,1,0,5550100"), "ERROR ss 38\n")

    def test_malformed_requests_never_reach_the_radio(self):
        self.start()
        for bad in ("cw,2", "cw?x", "clir,3", "cf?4", "cf?5", "cf?6", "cf,2,0,123", "cf,1,0", "cf,3,0,12a4",
                    "cf,1,0,+1+2", "cf,3,0,5550100,25", "cf,3,2,5550100,4", "cf,3,2,5550100,31", "cf,3,2,5550100,",
                    "cf,0,0,123456789012345678901234567890123456789012", "x"):
            self.assertEqual(self.request("AT+FLIPSS=" + bad), "ERROR invalid call setting request\n", bad)
        self.assertNotIn("TEST ss", self.events())

    def test_the_forwarding_number_stays_out_of_the_events(self):
        self.start()
        self.request("AT+FLIPSS=cf?2")
        events = [line for line in self.events().splitlines() if not line.split(" ", 1)[-1].startswith("TEST ")]
        self.assertFalse([line for line in events if "5550100123" in line])


if __name__ == "__main__":
    unittest.main()

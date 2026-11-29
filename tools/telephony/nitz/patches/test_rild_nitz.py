"""flip-rild network time wiring: URC 1008 and the serving MCC reach flip-nitz.
  python3 -I tools/telephony/nitz/patches/test_rild_nitz.py"""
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
    if not (ROOT / "build/tools/rild-nitz.h").exists():
        raise unittest.SkipTest("patch 0001-rild-nitz is not applied to this tree")


class Nitz(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-nitz-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), *[str(ROOT / s) for s in SOURCES]], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.start()

    def start(self, **extra):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-nitz-")
        self.path = Path(self.directory.name) / "radio.sock"
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path),
                   FLIP_SMS_INBOX=str(Path(self.directory.name) / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(Path(self.directory.name) / "shutting-down"),
                   FLIP_DEVICE_DIR=str(Path(self.directory.name) / "device"), **extra)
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
        return reply

    def nitz_events(self, count):
        deadline = time.monotonic() + 3
        while True:
            try:
                lines = [l.split(" ", 1)[1] for l in Path(str(self.path) + ".events").read_text().splitlines()
                         if " TEST NITZ " in " " + l]
            except OSError:
                lines = []
            if len(lines) >= count or time.monotonic() > deadline:
                return lines
            time.sleep(.01)

    def test_country_then_time_signal_with_stock_spacing(self):
        A = "26/11/16,20:04:05-20,0"                    # 1794859445 UTC
        self.request("AT+CEREG?")                       # registration poll -> RIL 21 -> serving MCC 311
        self.assertEqual(self.nitz_events(1), ["TEST NITZ mcc=311 age=- -"])     # country-only rule, once
        self.request("AT+TESTCLOCK=1794859445")         # the system clock agrees with the network
        self.request("AT+TESTNITZ=" + A)
        self.assertEqual(self.nitz_events(2)[1], "TEST NITZ mcc=311 age=0 " + A)
        self.request("AT+TESTNITZ=" + A)                                          # identical repeat: nothing new
        self.request("AT+TESTNITZ=26/11/16,20:04:06-20,0")                        # 1 s later: inside the 2 s tolerance
        self.request("AT+CEREG?"); time.sleep(.2)
        self.assertEqual(len(self.nitz_events(0)), 2)
        self.request("AT+TESTCLOCK=1794863045")         # something set the system clock an hour wrong
        self.request("AT+TESTNITZ=" + A)                                          # same signal again: must correct it
        self.assertEqual(self.nitz_events(3)[2], "TEST NITZ mcc=311 age=0 " + A)
        self.request("AT+TESTCLOCK=1794859445")
        self.request("AT+TESTNITZ=" + A); time.sleep(.2)                          # clock right again: dropped again
        self.assertEqual(len(self.nitz_events(0)), 3)
        self.request("AT+TESTCLOCK=1794859475")
        self.request("AT+TESTNITZ=26/11/16,20:04:35-20,0")                        # the network's time moved 30 s: new
        self.assertEqual(self.nitz_events(4)[3], "TEST NITZ mcc=311 age=0 26/11/16,20:04:35-20,0")
        self.request("AT+TESTNITZ=26/11/16,20:04:35-24,0")                        # offset changed: always new
        self.assertEqual(self.nitz_events(5)[4], "TEST NITZ mcc=311 age=0 26/11/16,20:04:35-24,0")
        self.request("AT+TESTNITZ=26/11/16,20:04:35-24,1")                        # DST flag changed: always new
        self.assertEqual(self.nitz_events(6)[5], "TEST NITZ mcc=311 age=0 26/11/16,20:04:35-24,1")

    def test_malformed_signals_never_reach_the_helper(self):
        for bad in ("26/11/16", "26/11/16,20:04:05-20,0;reboot", "26/11/16,20:04:05-20,0 --root /", "x" * 80,
                    "$(id)/11/16,20:04:05-20,0", "80/01/06,00:00:00+00,0", "26/13/40,20:04:05-20,0",
                    "26/11/16,20:04:05-99,0", "26/11/16,20:04:05-20,7"):       # the shared parser's rules too
            self.request("AT+TESTNITZ=" + bad)
        self.request("AT+TESTNITZ=26/11/16,20:04:05+08,1")
        events = [e for e in self.nitz_events(1) if not e.endswith(" -")]
        self.assertEqual([e.split(" ", 4)[4] for e in events], ["26/11/16,20:04:05+08,1"])

    def test_new_country_reruns_the_country_rule(self):
        self.request("AT+CEREG?")
        self.request("AT+TESTMCC=425")
        self.request("AT+TESTEARFCN=900")
        self.request("AT+CEREG?")
        deadline = time.monotonic() + 3
        while "TEST NITZ mcc=425 age=- -" not in self.nitz_events(2) and time.monotonic() < deadline:
            self.request("AT+CEREG?")
            time.sleep(.05)
        self.assertEqual(self.nitz_events(2)[:2], ["TEST NITZ mcc=311 age=- -", "TEST NITZ mcc=425 age=- -"])

    def test_signal_before_the_country_is_replayed_with_its_age_once_the_country_is_known(self):
        # Handset 2026-11-16: the time signal came first; the zone must wait for the country, not be guessed.
        self.tearDown(); self.start(FLIP_TEST_MCC="0")                    # not registered anywhere yet
        self.request("AT+TESTNITZ=26/11/16,20:04:05-20,0")
        self.request("AT+CEREG?")
        self.assertEqual(self.nitz_events(1), ["TEST NITZ mcc=- age=0 26/11/16,20:04:05-20,0"])   # clock only: no --mcc
        self.request("AT+TESTMCC=311"); self.request("AT+TESTEARFCN=900")
        deadline = time.monotonic() + 3
        while len(self.nitz_events(0)) < 2 and time.monotonic() < deadline:      # (0): look, do not wait
            self.request("AT+CEREG?"); time.sleep(.05)
        self.assertEqual(self.nitz_events(2)[1], "TEST NITZ mcc=311 age=replayed 26/11/16,20:04:05-20,0")
        for _ in range(3): self.request("AT+CEREG?")                              # same country: nothing more
        time.sleep(.2)
        self.assertEqual(len(self.nitz_events(3)), 2)

    def test_without_an_earlier_signal_a_new_country_uses_the_country_rule_only(self):
        self.tearDown(); self.start(FLIP_TEST_MCC="0")
        self.request("AT+TESTMCC=425"); self.request("AT+TESTEARFCN=900")
        deadline = time.monotonic() + 3
        while not self.nitz_events(0) and time.monotonic() < deadline:
            self.request("AT+CEREG?"); time.sleep(.05)
        self.assertEqual(self.nitz_events(1), ["TEST NITZ mcc=425 age=- -"])

if __name__ == "__main__":
    unittest.main()

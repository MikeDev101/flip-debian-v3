"""flip-rild in-call actions (patch 0002-rild-call-hold-swap-merge, since revised for VoLTE): AT+CHLD is
refused and the call notification URC is passed on, against the adapter's built-in simulated radio. The identity
actions (hold, resume, end one of several) are tested with the call screen.
python3 -I tools/telephony/callcontrol/patches/test_rild_callctl.py"""
import os
from pathlib import Path
import socket
import sys
import subprocess
import tempfile
import time
import unittest

ROOT = Path(os.environ.get("FLIP_TEST_ROOT") or Path(__file__).resolve().parents[4])
sys.path.insert(0,str(ROOT/"tools/telephony"))
from radio_fixture import wait_for_listener

SOURCES = ["build/tools/flip-rild.c", "tools/telephony/signal/signal_level.c",
           "tools/telephony/signal/data_registration.c", "tools/telephony/sar/wifi_sar.c"]


def setUpModule():
    if not (ROOT / "build/tools/rild-callctl.h").exists():
        raise unittest.SkipTest("patch 0002-rild-call-hold-swap-merge is not applied to this tree")


class CallActions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-callctl-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), *[str(ROOT / s) for s in SOURCES]], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-callctl-")
        root = Path(self.directory.name)
        self.path = root / "radio.sock"
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(root / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(root / "shutting-down"), FLIP_DEVICE_DIR=str(root / "device"),
                   FLIP_USSD_FILE=str(root / "ussd"))
        self.process = subprocess.Popen([self.binary], env=env)
        wait_for_listener(self.process,self.path)

    def tearDown(self):
        self.process.terminate(); self.process.wait(timeout=5); self.directory.cleanup()

    def request(self, text):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5); s.connect(str(self.path)); s.sendall(text.encode() + b"\n"); s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096): reply += chunk
        return reply.decode()

    def events(self):
        path = Path(str(self.path) + ".events")
        return path.read_text() if path.exists() else ""

    def calls(self, expected, within=5):
        """Wait until the published call list is EXPECTED: {index: state}."""
        deadline = time.monotonic() + within
        while True:
            path = Path(str(self.path) + ".calls")
            lines = path.read_text().splitlines()[1:] if path.exists() else []
            got = {}
            for line in lines:
                if line.startswith("+FLIPCALL: ") and line != "+FLIPCALL: idle":
                    state, _, index = line[len("+FLIPCALL: "):].split(",")[:3]; got[int(index)] = int(state)
            if got == expected: return
            self.assertLess(time.monotonic(), deadline, f"calls {got}, expected {expected}")
            time.sleep(.02)

    def test_chld_is_refused_before_the_radio(self):
        # The GSM requests behind AT+CHLD answered OK without acting on a VoLTE call: no fake OK. In-call
        # actions are AT+FLIPHOLD/FLIPRESUME/FLIPEND by call identity.
        self.request("AT+TESTCALLS=1:0,2:1"); self.request("AT+CLCC"); self.calls({1: 0, 2: 1})
        for command in ("0", "1", "2", "3", "4", "12", "21", "5", "", "?", "2;ATD911;"):
            with self.subTest(command=command):
                self.assertEqual(self.request("AT+CHLD=" + command), "ERROR call action unsupported\n")
        self.assertNotIn("TEST call action ", self.events()); self.assertNotIn("TEST modem ", self.events())
        self.calls({1: 0, 2: 1})

    def test_network_notifications_are_passed_on_without_the_number(self):
        for sent, line in (("0,2", "+FLIPSSN: 0,2"), ("1,2", "+FLIPSSN: 1,2"), ("1,3", "+FLIPSSN: 1,3"), ("0,3", "+FLIPSSN: 0,3")):
            self.request("AT+TESTSSN=" + sent)
            deadline = time.monotonic() + 5
            while line not in self.events(): self.assertLess(time.monotonic(), deadline, line); time.sleep(.01)
        before = self.events().count("ERROR malformed call notification")
        for bad in ("2,0", "0,9", "1,11", "0,-1", "x"):
            self.request("AT+TESTSSN=" + bad)
        deadline = time.monotonic() + 5
        while self.events().count("ERROR malformed call notification") < before + 5: self.assertLess(time.monotonic(), deadline); time.sleep(.01)
        self.assertNotIn("5550100100", self.events())
        self.assertEqual(self.events().count("+FLIPSSN:"), 4)
        self.assertIsNone(self.process.poll())


if __name__ == "__main__":
    unittest.main()

"""flip-rild emergency dial branch. Host only: a fake RIL records request 151.
  python3 -I tools/telephony/emergency/patches/test_rild_emergency.py"""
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
    if not (ROOT / "build/tools/rild-ecc.h").exists():
        raise unittest.SkipTest("patch 0001-rild-emergency-dial is not applied to this tree")


class Emergency(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-ecc-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), *[str(ROOT / s) for s in SOURCES]], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    extra = {}

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-ecc-")
        self.path = Path(self.directory.name) / "radio.sock"
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path),
                   FLIP_SMS_INBOX=str(Path(self.directory.name) / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(Path(self.directory.name) / "shutting-down"),
                   FLIP_DEVICE_DIR=str(Path(self.directory.name) / "device"), **self.extra)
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

    def dials(self):
        text = Path(str(self.path) + ".events").read_text()
        return [l.split(" ", 4)[4] for l in text.splitlines() if " TEST emergency dial " in l]

    def test_defaults_before_any_list(self):
        self.assertIn("OK", self.request("ATD911;"))
        self.assertIn("OK", self.request("ATD112;"))
        self.assertEqual(self.dials(), ["911 category=0 routing=0 testing=0", "112 category=0 routing=0 testing=0"])

    def test_ordinary_numbers_use_the_normal_path(self):
        for number in ("ATD123;", "ATD9110;", "ATD5551234;", "ATD91;"):
            self.assertIn("OK", self.request(number))
        self.assertEqual(self.dials(), [])

    def test_network_list_supplements_defaults_and_supplies_category(self):
        self.request("AT+TESTECC=911,*911,110/3")
        self.assertIn("OK", self.request("ATD*911;"))
        self.assertIn("OK", self.request("ATD110;"))
        self.assertIn("OK", self.request("ATD9-1-1;"))
        self.assertEqual(self.dials(), ["*911 category=0 routing=0 testing=0", "110 category=3 routing=0 testing=0",
                                        "911 category=0 routing=0 testing=0"])
        self.request("ATD112;")                       # defaults remain valid beside carrier additions
        self.assertEqual(len(self.dials()), 4)

    def test_malformed_list_keeps_the_previous_one(self):
        self.request("AT+TESTECC=911,933")
        self.request("AT+TESTECC=bad")
        self.assertIn("ERROR malformed emergency number list", Path(str(self.path) + ".events").read_text())
        self.request("ATD933;")
        self.assertEqual(self.dials(), ["933 category=0 routing=0 testing=0"])

    def test_emergency_call_appears_in_the_call_list(self):
        self.request("ATD911;")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if "+FLIPCALL: idle" not in Path(str(self.path) + ".events").read_text().splitlines()[-1]:
                break
            time.sleep(.02)
        self.assertIn("+CLCC:", self.request("AT+CLCC"))
        self.assertIn("+FLIPCALL: emergency dial", Path(str(self.path) + ".events").read_text())


class PropertyFallback(Emergency):
    """No URC 1052 (the state on Debian today): the RIL's own ril.ecclist property supplies carrier numbers."""
    extra = {"FLIP_TEST_ECCLIST": "*911,#911,922,*272911"}

    def test_property_numbers_and_defaults(self):
        for number in ("ATD*911;", "ATD#911;", "ATD911;", "ATD112;"):
            self.assertIn("OK", self.request(number))
        self.assertEqual([d.split(" ")[0] for d in self.dials()], ["*911", "#911", "911", "112"])
        self.request("ATD92;")
        self.request("ATD9222;")
        self.assertEqual(len(self.dials()), 4)

    def test_urc_list_replaces_the_property_numbers(self):
        self.request("AT+TESTECC=911")
        self.request("ATD*911;")
        self.assertEqual(self.dials(), [])


if __name__ == "__main__":
    unittest.main()

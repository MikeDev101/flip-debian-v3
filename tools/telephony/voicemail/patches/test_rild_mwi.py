"""flip-rild voicemail indication over IMS: URC 3098 parts -> persistent state.
  python3 -I tools/telephony/voicemail/patches/test_rild_mwi.py"""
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
CRLF = "<ascii_13><ascii_10>"


def setUpModule():
    if not (ROOT / "build/tools/rild-mwi.h").exists():
        raise unittest.SkipTest("patch 0001-rild-mwi is not applied to this tree")


class Voicemail(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-mwi-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), *[str(ROOT / s) for s in SOURCES]], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-mwi-")
        root = Path(self.directory.name)
        self.path, self.state = root / "radio.sock", root / "voicemail"
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(root / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(root / "shutting-down"), FLIP_DEVICE_DIR=str(root / "device"),
                   FLIP_VOICEMAIL_STATE=str(self.state))
        self.process = subprocess.Popen([self.binary], env=env)
        wait_for_listener(self.process,self.path)

    def tearDown(self):
        self.process.terminate()
        self.process.wait(timeout=5)
        self.directory.cleanup()

    def part(self, index, total, data):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(str(self.path))
            s.sendall(f"AT+TESTMWI={index},{total},{data}\n".encode())
            s.shutdown(socket.SHUT_WR)
            while s.recv(4096):
                pass

    def events(self):
        return Path(str(self.path) + ".events").read_text()

    def test_single_part_sets_and_clears(self):
        self.part(1, 1, f"Messages-Waiting: yes{CRLF}Message-Account: sip:user@example.invalid{CRLF}Voice-Message: 3/1 (0/0){CRLF}")
        self.assertEqual(self.state.read_text(), "3\n")
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o640)   # radio's; the GUI (group radio) reads it
        self.assertIn("+FLIPVOICEMAIL: 3", self.events())
        self.assertNotIn("example.invalid", self.events())            # the body is never logged
        self.part(1, 1, f"Messages-Waiting: no{CRLF}Voice-Message: 0/4{CRLF}")
        self.assertEqual(self.state.read_text(), "0\n")

    def test_multipart_body_and_unknown_count(self):
        self.part(1, 3, "Messages-Wai")
        self.part(2, 3, f"ting: yes{CRLF}Voice-Mess")
        self.assertFalse(self.state.exists())
        self.part(3, 3, f"age: 12/0{CRLF}")
        self.assertEqual(self.state.read_text(), "12\n")
        self.part(1, 1, f"Messages-Waiting: yes{CRLF}")
        self.assertEqual(self.state.read_text(), "-1\n")

    def test_malformed_or_foreign_bodies_leave_the_state(self):
        self.part(1, 1, f"Messages-Waiting: yes{CRLF}Voice-Message: 2/0{CRLF}")
        self.part(2, 2, "orphan part")
        self.part(1, 1, "<dialog-info/>")
        self.part(1, 99, "too many parts")
        self.assertEqual(self.state.read_text(), "2\n")
        self.assertIn("ERROR malformed voicemail indication", self.events())
        self.assertEqual(list(self.state.parent.glob("voicemail.*")), [])   # no temporary files left


if __name__ == "__main__":
    unittest.main()

"""flip-rild headless SIM Toolkit responder.
python3 -I tools/telephony/stk/patches/test_rild_stk.py   (synthetic commands modelled on 3GPP TS 31.124)"""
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
DISPLAY_TEXT = "D01A8103012180820281028D0F04546F6F6C6B697420546573742031"
SET_UP_MENU = ("D03B810301250082028182850C546F6F6C6B6974204D656E758F07014974656D20318F07024974656D20328F07"
               "034974656D20338F07044974656D2034")
REMOVE_MENU = "D00D81030125008202818285008F00"
EVENT_LIST = "D00D81030105008202818299020405"
LAUNCH_BROWSER = "D01581030115008202818285" + "0A476F6F676C652E636F6D"
SELECT_ITEM = ("D040810301240082028182850E546F6F6C6B69742053656C6563748F07014974656D20318F07024974656D2032"
               "8F07034974656D20338F07044974656D2034100102")


def setUpModule():
    if not (ROOT / "build/tools/rild-stk.h").exists():
        raise unittest.SkipTest("patch 0001-rild-stk is not applied to this tree")


class Toolkit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-stk-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), *[str(ROOT / s) for s in SOURCES]], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.start()

    def start(self, menu=None):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-stk-")
        root = Path(self.directory.name)
        self.path, self.menu = root / "radio.sock", Path(menu) if menu else root / "stk-menu"
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(root / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(root / "shutting-down"), FLIP_DEVICE_DIR=str(root / "device"),
                   FLIP_STK_MENU=str(self.menu))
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

    def responses(self):
        text = Path(str(self.path) + ".events").read_text()
        return [l.split("TEST toolkit response ", 1)[1] for l in text.splitlines() if "TEST toolkit response " in l]

    def test_service_running_report(self):
        self.assertEqual(self.request("AT+FLIPSTK=1"), "OK\n")
        self.assertIn("TEST toolkit service running", Path(str(self.path) + ".events").read_text())

    def test_every_command_class_gets_the_right_answer(self):
        for command in (SET_UP_MENU, EVENT_LIST, DISPLAY_TEXT, SELECT_ITEM, LAUNCH_BROWSER):
            self.request("AT+TESTSTK=" + command)
        self.assertEqual(self.responses(), [
            "810301250082028281830100",          # menu stored: OK
            "810301050082028281830100",          # event list: OK
            "81030121808202828183022001",        # display text: terminal unable, screen busy
            "81030124008202828183022001",        # select item: same
            "810301150082028281830130",          # browser: beyond terminal capabilities
        ])

    def test_nothing_is_reported_as_done_that_was_not_done(self):
        self.request("AT+TESTSTK=D0158103012800820281828D0A0449646C652054657874")   # SET UP IDLE MODE TEXT "Idle Text"
        self.request("AT+TESTSTK=D009810301200082028103")                             # PLAY TONE
        self.request("AT+TESTSTK=D00B8103012800820281828D00")                         # remove the idle text
        self.assertEqual(self.responses(), [
            "81030128008202828183022001",        # not shown: terminal unable, screen busy
            "81030120008202828183022000",        # not played: terminal unable
            "810301280082028281830100",          # nothing to show any more: OK
        ])
        # The rest of the policy is unchanged by this: a menu and an event list are still acknowledged, a text for
        # the screen is still "unable", an unsupported command still "beyond capabilities".
        for command in (SET_UP_MENU, EVENT_LIST, DISPLAY_TEXT, LAUNCH_BROWSER):
            self.request("AT+TESTSTK=" + command)
        self.assertEqual(self.responses()[3:], ["810301250082028281830100", "810301050082028281830100",
                                                "81030121808202828183022001", "810301150082028281830130"])
        # Malformed variants of the two commands are answered as malformed, never as performed.
        before = len(self.responses())
        self.request("AT+TESTSTK=D0158103012800820281828D0A0449646C65")          # idle text cut short
        self.request("AT+TESTSTK=D00981030120008202")                            # play tone cut short
        for answer in self.responses()[before:]:
            self.assertNotEqual(answer[-2:], "00", answer)                       # whatever is said, not "performed"
        self.assertIn("OK", self.request("AT+CPIN?"))

    def test_a_menu_that_cannot_be_stored_is_reported_and_the_card_is_still_answered(self):
        if "flip_write_file" not in (ROOT / "build/tools/rild-stk.h").read_text():
            self.skipTest("patch 0003-rild-shared-file-writer is not applied to this tree")
        self.tearDown(); self.start(menu="/nonexistent-directory/stk-menu")
        self.request("AT+TESTSTK=" + SET_UP_MENU)
        self.assertEqual(self.responses(), ["810301250082028281830100"])       # the card's command was accepted
        self.assertIn("ERROR SIM menu not stored", Path(str(self.path) + ".events").read_text())
        self.request("AT+TESTSTK=" + REMOVE_MENU)                              # nothing to remove is not an error
        self.assertNotIn("ERROR SIM menu not removed", Path(str(self.path) + ".events").read_text())
        self.assertIn("OK", self.request("AT+CPIN?"))

    def test_menu_is_published_and_removed(self):
        self.request("AT+TESTSTK=" + SET_UP_MENU)
        self.assertEqual(self.menu.read_text(), "0\tToolkit Menu\n1\tItem 1\n2\tItem 2\n3\tItem 3\n4\tItem 4\n")
        self.assertEqual(self.menu.stat().st_mode & 0o777, 0o600)
        self.request("AT+TESTSTK=" + REMOVE_MENU)
        self.assertFalse(self.menu.exists())

    def test_malformed_commands_and_call_setup(self):
        self.request("AT+TESTSTK=ZZ")
        self.request("AT+TESTSTK=D003820281")                 # no command details: nothing to answer
        self.assertEqual(self.responses(), [])
        self.request("AT+TESTSTK=D01A8103012180820281028D0F04546F")   # outer length says more than arrived
        self.assertEqual(self.responses(), [])
        self.assertEqual(Path(str(self.path) + ".events").read_text().count("ERROR malformed SIM toolkit command"), 3)
        self.request("AT+TESTSTK=call")
        events = Path(str(self.path) + ".events").read_text()
        self.assertIn("TEST toolkit call decision 0", events)
        self.assertNotIn("BAD-LENGTH", events)
        self.assertIn("OK", self.request("AT+CPIN?"))          # the daemon is still serving


if __name__ == "__main__":
    unittest.main()

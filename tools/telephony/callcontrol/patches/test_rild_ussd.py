"""flip-rild network service codes and ringback.
python3 -I tools/telephony/callcontrol/patches/test_rild_ussd.py"""
import os
from pathlib import Path
import socket
import sys
import subprocess
import tempfile
import threading
import time
import unittest

ROOT = Path(os.environ.get("FLIP_TEST_ROOT") or Path(__file__).resolve().parents[4])
sys.path.insert(0,str(ROOT/"tools/telephony"))
from radio_fixture import wait_for_listener

SOURCES = ["build/tools/flip-rild.c", "tools/telephony/signal/signal_level.c",
           "tools/telephony/signal/data_registration.c", "tools/telephony/sar/wifi_sar.c"]


def setUpModule():
    if not (ROOT / "build/tools/rild-ussd.h").exists():
        raise unittest.SkipTest("patch 0001-rild-ussd-ringback is not applied to this tree")


class ServiceCodes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-ussd-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), *[str(ROOT / s) for s in SOURCES]], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def start(self, **extra):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-ussd-")
        root = Path(self.directory.name)
        self.path, self.device = root / "radio.sock", root / "device"
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(root / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(root / "shutting-down"), FLIP_DEVICE_DIR=str(self.device), **{"FLIP_USSD_FILE": str(root / "ussd"), **extra})
        self.ussd = root / "ussd"
        self.process = subprocess.Popen([self.binary], env=env)
        wait_for_listener(self.process,self.path)

    def tearDown(self):
        self.process.terminate()
        self.process.wait(timeout=5)
        self.directory.cleanup()

    def request(self, text, timeout=5):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(timeout)
            s.connect(str(self.path))
            s.sendall(text.encode() + b"\n")
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
        return reply.decode()

    def events(self):
        return Path(str(self.path) + ".events").read_text()

    def wait_for(self, text, count=1):
        deadline = time.monotonic() + 5
        while self.events().count(text) < count:
            self.assertLess(time.monotonic(), deadline, text)
            time.sleep(.01)

    def test_one_shot_code_shows_the_network_text(self):
        self.start()
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 0\nOK\n")
        self.assertEqual(self.request("AT+FLIPUSSD=*225#"), "OK\n")
        self.wait_for("+FLIPUSSD: 0,29")                                       # type and size only
        self.assertIn("TEST service code *225#", self.events())                # exact string reached the RIL
        self.assertEqual(self.ussd.read_text(), "0\nBalance: $12.34\nExpires 12/01")   # UI file keeps the line break
        self.assertEqual(self.ussd.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 0\nOK\n")
        self.assertNotIn("Balance", self.events()); self.assertNotIn("12.34", self.events())   # the answer is private
        self.assertEqual(self.request("AT+FLIPUSSD=*0#"), "ERROR service code 2\n")          # a new attempt, refused
        self.assertFalse(self.ussd.exists())                                                 # the old answer is gone

    def test_menu_session_answer_and_cancel(self):
        self.start()
        self.assertEqual(self.request("AT+FLIPUSSD=*100#"), "OK\n")
        self.wait_for("+FLIPUSSD: 1,16")
        self.assertEqual(self.ussd.read_text(), "1\n1 Balance\n2 Data")
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 2\nOK\n")   # the network waits for an answer
        self.assertEqual(self.request("AT+FLIPUSSD=1"), "OK\n")
        self.wait_for("+FLIPUSSD: 0,14")
        self.assertEqual(self.ussd.read_text(), "0\nBalance: $5.00")
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 0\nOK\n")
        self.assertEqual(self.request("AT+FLIPUSSD=*100#"), "OK\n")
        self.wait_for("+FLIPUSSD: 1,", 2)
        self.assertEqual(self.request("AT+FLIPUSSD="), "OK\n")                 # Back/End: cancel the session
        self.assertIn("TEST service code cancel", self.events())
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 0\nOK\n")

    def test_refusals_unsupported_and_malformed_replies(self):
        self.start()
        self.assertEqual(self.request("AT+FLIPUSSD=*0#"), "ERROR service code 2\n")     # RIL refused: back to idle
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 0\nOK\n")
        self.assertEqual(self.request("AT+FLIPUSSD=*999#"), "OK\n")
        self.wait_for("+FLIPUSSD: 4,")                                                # not supported, no text
        for bad in ("AT+FLIPUSSD", "AT+FLIPUSSDX", 'AT+FLIPUSSD=*1"#', "AT+FLIPUSSD=" + "1" * 183):
            self.assertEqual(self.request(bad), "ERROR invalid service code\n", bad)
        self.assertEqual(self.events().count("TEST service code"), 2)                 # nothing invalid reached the RIL
        self.request("AT+TESTUSSDBAD")
        self.wait_for("ERROR malformed network service reply", 2)
        self.assertIsNone(self.process.poll())
        self.request("AT+TESTUSSD=2,Session ended")                                   # network-initiated end
        self.wait_for("+FLIPUSSD: 2,13")
        self.assertEqual(self.ussd.read_text(), "2\nSession ended")

    def background(self, text):
        """A client whose request is still waiting: returns (thread, holder); holder['reply'] when it ends."""
        holder = {}
        def run():
            try:
                holder["reply"] = self.request(text, timeout=20)
            except OSError as error:
                holder["reply"] = "socket: %s" % type(error).__name__
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread, holder

    def test_cancel_reaches_the_radio_while_a_send_is_still_pending(self):
        self.start()
        sending, sent = self.background("AT+FLIPUSSD=*300#")
        self.wait_for("TEST service code *300#")
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 1\nOK\n")          # Sending
        self.assertEqual(self.request("AT+FLIPUSSD="), "OK\n")                        # Back / Home while Sending
        self.assertIn("TEST service code cancel", self.events())                      # request 30 was submitted
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 0\nOK\n")
        self.assertTrue(sending.is_alive())                                           # the radio has not answered the send
        self.assertEqual(self.request("AT+FLIPUSSD=*225#"), "ERROR service code busy\n")   # its token is still out
        self.assertEqual(self.request("AT+FLIPUSSD="), "OK\n")                        # repeated Back is harmless
        self.request("AT+TESTUSSDFINISH=0")                                           # late success of the old send
        sending.join(5); self.assertFalse(sending.is_alive())
        self.assertEqual(sent["reply"], "ERROR service code cancelled\n")
        self.wait_for("+FLIPUSSD: discarded")                                         # the late text belongs to nobody
        self.assertFalse(self.ussd.exists())                                          # ...and is not left for the next code
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 0\nOK\n")
        self.assertEqual(self.request("AT+FLIPUSSD=*225#"), "OK\n")                   # a new send works again
        self.wait_for("+FLIPUSSD: 0,29")
        self.assertEqual(self.ussd.read_text(), "0\nBalance: $12.34\nExpires 12/01")
        self.assertNotIn("Late answer", self.events())
        self.assertNotIn("+FLIPUSSD: 0,11", self.events())

    def test_late_error_refused_cancel_and_a_client_that_went_away(self):
        self.start()
        sending, sent = self.background("AT+FLIPUSSD=*300#")
        self.wait_for("TEST service code *300#")
        self.request("AT+TESTUSSDCANCEL=2")
        self.assertEqual(self.request("AT+FLIPUSSD="), "ERROR service code 2\n")      # the radio refused the cancel
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 1\nOK\n")          # so the send is still what is happening
        self.assertEqual(self.request("AT+FLIPUSSD="), "OK\n")                        # second try accepted
        self.request("AT+TESTUSSDFINISH=7")                                           # late error of the old send
        sending.join(5)
        self.assertEqual(sent["reply"], "ERROR service code cancelled\n")
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 0\nOK\n")
        # A client that closes its socket while its send is pending: nothing is written anywhere else.
        with socket.socket(socket.AF_UNIX) as gone:
            gone.connect(str(self.path)); gone.sendall(b"AT+FLIPUSSD=*300#\n")
            self.wait_for("TEST service code *300#", 2)
        self.assertEqual(self.request("AT+FLIPUSSD="), "OK\n")
        probe, probed = self.background("AT+FLIPUSSD?")                               # may reuse the closed descriptor number
        probe.join(5)
        self.request("AT+TESTUSSDFINISH=0")
        self.wait_for("+FLIPUSSD: discarded")
        self.assertEqual(probed["reply"], "+FLIPUSSD: 0\nOK\n")                       # exactly its own answer, nothing stray
        self.assertIsNone(self.process.poll())
        self.assertEqual(self.request("AT+FLIPUSSD=*225#"), "OK\n")

    def test_new_send_waits_for_an_older_cancel_acknowledgement(self):
        self.start()
        sending,sent=self.background("AT+FLIPUSSD=*300#")
        self.wait_for("TEST service code *300#")
        self.request("AT+TESTUSSDCANCEL=8")
        cancelling,cancelled=self.background("AT+FLIPUSSD=")
        self.wait_for("TEST service code cancel")
        self.request("AT+TESTUSSDFINISH=2")
        sending.join(5)
        self.assertEqual(sent['reply'],"ERROR service code 2\n")
        try:
            # The original send is finished, but its cancel is still pending.
            reply=self.request("AT+FLIPUSSD=*225#")
            self.assertEqual(reply,"ERROR service code busy\n")
            self.assertNotIn("TEST service code *225#",self.events())
        finally:
            self.request("AT+TESTUSSDCANCELFINISH=0")
            cancelling.join(5)
        self.assertEqual(cancelled['reply'],"OK\n")
        self.assertEqual(self.request("AT+FLIPUSSD=*225#"),"OK\n")
        self.wait_for("+FLIPUSSD: 0,29")

    def test_cancel_submission_cannot_overtake_its_send(self):
        with tempfile.TemporaryDirectory(prefix='ussd-submit-') as directory:
            gate=Path(directory)/'gate';gate.touch()
            self.start(FLIP_TEST_USSD_SUBMIT_GATE=str(gate))
            sending,sent=self.background("AT+FLIPUSSD=*300#")
            self.wait_for("TEST service code *300#")
            cancelling,cancelled=self.background("AT+FLIPUSSD=")
            try:
                self.wait_for("TEST service cancel entered")
                time.sleep(.1)
                self.assertNotIn("TEST service code cancel",self.events())
            finally:gate.unlink(missing_ok=True)
            self.wait_for("TEST service code cancel")
            cancelling.join(5);self.assertEqual(cancelled['reply'],"OK\n")
            self.request("AT+TESTUSSDFINISH=2")
            sending.join(5);self.assertEqual(sent['reply'],"ERROR service code cancelled\n")

    def test_refused_cancel_preserves_a_reply_wanted_session(self):
        self.start()
        self.assertEqual(self.request("AT+FLIPUSSD=*100#"),"OK\n")
        self.wait_for("+FLIPUSSD: 1,16")
        self.request("AT+TESTUSSDCANCEL=2")
        self.assertEqual(self.request("AT+FLIPUSSD="),"ERROR service code 2\n")
        self.assertEqual(self.request("AT+FLIPUSSD?"),"+FLIPUSSD: 2\nOK\n")
        self.assertEqual(self.request("AT+FLIPUSSD=1"),"OK\n")
        self.wait_for("+FLIPUSSD: 0,14")
        self.assertEqual(self.ussd.read_text(),"0\nBalance: $5.00")

    def test_the_discard_window_closes_so_network_messages_are_shown_again(self):
        self.start(FLIP_TEST_USSD_STRAY="1")
        self.assertEqual(self.request("AT+FLIPUSSD=*100#"), "OK\n")
        self.wait_for("+FLIPUSSD: 1,16")
        self.assertEqual(self.request("AT+FLIPUSSD="), "OK\n")                        # user leaves the question
        self.request("AT+TESTUSSD=2,Session ended")                                   # the old session's tail
        self.wait_for("+FLIPUSSD: discarded")
        self.assertEqual(self.ussd.read_text(), "1\n1 Balance\n2 Data")               # nothing new was stored
        time.sleep(2.1)                                                               # the window is over
        self.request("AT+TESTUSSD=0,Your balance is low")                             # a message the network starts itself
        self.wait_for("+FLIPUSSD: 0,19")
        self.assertEqual(self.ussd.read_text(), "0\nYour balance is low")
        self.assertEqual(self.events().count("+FLIPUSSD: discarded"), 1)

    def test_a_send_that_fails_without_any_cancel_is_reported_as_before(self):
        self.start()
        sending, sent = self.background("AT+FLIPUSSD=*300#")
        self.wait_for("TEST service code *300#")
        self.request("AT+TESTUSSDFINISH=2")
        sending.join(5)
        self.assertEqual(sent["reply"], "ERROR service code 2\n")
        self.assertEqual(self.request("AT+FLIPUSSD?"), "+FLIPUSSD: 0\nOK\n")

    def test_a_cancel_the_radio_never_answers_ends_the_backend(self):
        self.start(FLIP_TEST_USSD_TIMEOUT="1")
        self.request("AT+TESTUSSDCANCEL=9")
        cancelling, cancelled = self.background("AT+FLIPUSSD=")
        self.process.wait(timeout=10)                                                 # not a hang, not a stale session
        self.assertIn("TEST service code cancel", self.events())
        self.assertIn("ERROR stock radio request timed out", self.events())
        cancelling.join(5)

    def test_a_reply_that_cannot_be_stored_for_the_screen_is_reported(self):
        self.start(FLIP_USSD_FILE="/nonexistent-directory/ussd")
        self.assertEqual(self.request("AT+FLIPUSSD=*225#"), "OK\n")
        self.wait_for("+FLIPUSSD: 0,29")
        self.wait_for("ERROR network service reply could not be stored for display")
        self.assertIsNone(self.process.poll())

    def test_ringback_is_published_once_and_never_outlives_the_call(self):
        self.start()
        self.assertEqual((self.device / "ringback").read_text(), "0\n")
        self.request("AT+TESTRINGBACK=1"); self.request("AT+TESTRINGBACK=1")
        self.assertEqual((self.device / "ringback").read_text(), "1\n")
        self.assertEqual(self.events().count("+FLIPRINGBACK: 1"), 1)
        self.request("AT+TESTRINGBACK=0")
        self.assertEqual((self.device / "ringback").read_text(), "0\n")
        self.request("AT+TESTRINGBACK=1")
        self.request("AT+CLCC")                                                       # call list is empty: tone off
        self.wait_for("+FLIPRINGBACK: 0", 2)
        self.assertEqual((self.device / "ringback").read_text(), "0\n")


if __name__ == "__main__":
    unittest.main()

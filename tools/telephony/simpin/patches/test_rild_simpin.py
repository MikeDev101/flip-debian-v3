"""flip-rild SIM PIN and PUK.
python3 -I tools/telephony/simpin/patches/test_rild_simpin.py"""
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
    if not (ROOT / "build/tools/rild-simpin.h").exists():
        raise unittest.SkipTest("patch 0001-rild-simpin is not applied to this tree")


class SimCodes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-simpin-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-o", str(cls.binary), *[str(ROOT / s) for s in SOURCES]], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def start(self, **extra):
        if getattr(self,'process',None):self.stop()
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-simpin-")
        root = Path(self.directory.name)
        self.path, self.device = root / "radio.sock", root / "device"
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(root / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(root / "shutting-down"), FLIP_DEVICE_DIR=str(self.device), FLIP_USSD_FILE=str(root / "ussd"), **extra)
        self.ussd = root / "ussd"
        self.process = subprocess.Popen([self.binary], env=env)
        wait_for_listener(self.process,self.path)

    def stop(self):
        self.process.terminate()
        self.process.wait(timeout=5)
        self.directory.cleanup()

    def tearDown(self):self.stop()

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

    def test_wrong_pin_counts_down_then_puk_sets_a_new_pin(self):
        self.start()
        self.assertEqual(self.request("AT+FLIPPIN=0000"), "+FLIPPIN: 2\nERROR sim code 3\n")
        self.assertEqual(self.request("AT+FLIPPIN=1111"), "+FLIPPIN: 1\nERROR sim code 3\n")
        self.assertEqual(self.request("AT+FLIPPIN=2222"), "+FLIPPIN: 0\nERROR sim code 3\n")
        self.assertEqual(self.request("AT+FLIPPIN=1234"), "+FLIPPIN: 0\nERROR sim code 3\n")      # blocked: right PIN no longer helps
        self.assertEqual(self.request("AT+FLIPPUK=00000000,4321"), "+FLIPPIN: 9\nERROR sim code 3\n")
        self.assertEqual(self.request("AT+FLIPPUK=12345678,4321"), "OK\n")
        self.assertEqual(self.request("AT+FLIPPIN=4321"), "OK\n")

    def test_selected_application_and_class_reach_all_security_operations(self):
        self.start(FLIP_TEST_SIM_APP='multi')
        self.assertEqual(self.request('AT+FLIPPINLOCK?'),'+FLIPPINLOCK: 1\nOK\n')
        self.assertEqual(self.request('AT+FLIPPIN=1234'),'OK\n')
        self.assertEqual(self.request('AT+FLIPPINLOCK=0,1234'),'OK\n')
        self.assertEqual(self.request('AT+FLIPPINCHANGE=1234,4321'),'OK\n')
        self.assertEqual(self.request('AT+FLIPPUK=12345678,1234'),'OK\n')
        events=self.events()
        self.assertEqual(events.count('TEST sim application query'),5)
        self.assertEqual(events.count('TEST sim code request'),5)
        self.assertLess(events.index('TEST sim application query'),events.index('TEST sim code request'))
        self.assertNotIn('A0000000',events)

    def test_plain_sim_and_cdma_subscription_application_are_supported(self):
        for mode in ('plain','cdma'):
            with self.subTest(mode=mode):
                self.start(FLIP_TEST_SIM_APP=mode)
                self.assertEqual(self.request('AT+FLIPPINLOCK?'),'+FLIPPINLOCK: 1\nOK\n')

    def test_unusable_app_status_never_dispatches_a_pin_attempt(self):
        for mode in ('absent','bad-index','bad-count','bad-aid','unknown','error','truncated'):
            with self.subTest(mode=mode):
                self.start(FLIP_TEST_SIM_APP=mode)
                expected=1 if mode=='error' else 43
                self.assertEqual(self.request('AT+FLIPPIN=0000'),f'+FLIPPIN: -1\nERROR sim code {expected}\n')
                self.assertNotIn('TEST sim code request',self.events())

    def test_unknown_lock_state_is_not_reported_as_disabled(self):
        self.start(FLIP_TEST_SIM_APP='bad-lock-status')
        self.assertEqual(self.request('AT+FLIPPINLOCK?'),'+FLIPPIN: -1\nERROR sim code 43\n')

    def test_absent_application_aid_is_passed_empty_as_the_framework_does(self):
        self.start(FLIP_TEST_SIM_APP='aidless')
        self.assertEqual(self.request('AT+FLIPPINLOCK?'),'+FLIPPIN: -1\nERROR sim code 43\n')
        # A failed SC query must not prevent carrying explicit PIN input with
        # the same nullable AID; never substitute a guessed USIM identifier.
        self.assertEqual(self.request('AT+FLIPPIN=1234'),'OK\n')

    def test_correct_pin_change_and_lock_switch(self):
        self.start()
        self.assertEqual(self.request("AT+FLIPPIN=1234"), "OK\n")
        self.assertEqual(self.request("AT+FLIPPINLOCK?"), "+FLIPPINLOCK: 1\nOK\n")
        self.assertEqual(self.request("AT+FLIPPINLOCK=0,9999"), "+FLIPPIN: 2\nERROR sim code 3\n")
        self.assertEqual(self.request("AT+FLIPPINLOCK=0,1234"), "OK\n")
        self.assertEqual(self.request("AT+FLIPPINLOCK?"), "+FLIPPINLOCK: 0\nOK\n")
        self.assertEqual(self.request("AT+FLIPPINCHANGE=1234,87654321"), "OK\n")
        self.assertEqual(self.request("AT+FLIPPINLOCK=1,87654321"), "OK\n")
        self.assertEqual(self.request("AT+FLIPPINLOCK?"), "+FLIPPINLOCK: 1\nOK\n")

    def test_a_typing_slip_never_reaches_the_sim(self):
        self.start()
        bad = ["AT+FLIPPIN=", "AT+FLIPPIN=123", "AT+FLIPPIN=123456789", "AT+FLIPPIN=12a4", "AT+FLIPPIN=1234,1", "AT+FLIPPIN",
               "AT+FLIPPINX=1234", "AT+FLIPPUK=1234567,1234", "AT+FLIPPUK=123456789,1234", "AT+FLIPPUK=12345678,123",
               "AT+FLIPPUK=12345678", "AT+FLIPPINCHANGE=1234", "AT+FLIPPINCHANGE=1234,12", "AT+FLIPPINLOCK=2,1234",
               "AT+FLIPPINLOCK=1,12", "AT+FLIPPINLOCK=1", "AT+FLIPPINLOCK", "AT+FLIPPINLOCK?extra"]
        for text in bad:
            self.assertEqual(self.request(text), "ERROR invalid sim code\n", text)
        self.assertNotIn("TEST sim code request", self.events() if Path(str(self.path) + ".events").exists() else "")
        self.assertEqual(self.request("AT+FLIPPIN=1234"), "OK\n")                               # all three attempts intact

    def test_codes_are_never_written_to_the_event_stream(self):
        self.start()
        self.request("AT+FLIPPIN=5678"); self.request("AT+FLIPPUK=12345678,2468"); self.request("AT+FLIPPINCHANGE=2468,1357")
        events = "\n".join(line.split(" ", 1)[-1] for line in self.events().splitlines())   # without the timestamps
        self.assertEqual(events.count("TEST sim code request"), 3)
        for secret in ("5678", "12345678", "2468", "1357"):
            self.assertNotIn(secret, events)


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/python3 -B
"""Airplane mode in the real radio adapter (flip-rild host build, ASan/UBSan) against the fake RIL.

    python3 -I -B tools/platform/flight-mode/test_flight_rild.py      (FLIP_FLIGHT_TREE=PATH for another tree)

Synthetic emergency numbers only (FLIP_TEST_ECCLIST); nothing reaches a real radio."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import flight_fixture  # noqa: E402

TREE = flight_fixture.tree()
ECC = "+15550100779"          # a made-up number the fake radio lists as an emergency number
SMS = b'AT+CMGS=18,"0001000B915155100107F9000005C8329BFD06"\n'


class Adapter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flight-rild-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        flight_fixture.build_rild(TREE, cls.binary)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="flight-rild-run-")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "radio.sock"
        self.saved = Path(str(self.path) + ".flight_mode")
        self.props = Path(str(self.path) + ".props")
        self.env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(Path(self.directory.name) / "inbox"),
                        FLIP_RADIO_SHUTDOWN_MARKER=str(Path(self.directory.name) / "shutting-down"),
                        FLIP_TEST_ECCLIST=ECC, ASAN_OPTIONS="detect_leaks=0")
        Path(str(self.path) + ".cb-channels").write_text("4370 4399\n")
        self.process = None
        self.start()
        self.addCleanup(self.stop)

    def start(self, **environment):
        self.stop()
        self.process = subprocess.Popen([str(self.binary)], env=dict(self.env, **environment), stderr=subprocess.PIPE)
        deadline = time.monotonic() + 10
        while True:
            if self.process.poll() is not None:
                raise AssertionError("adapter exited %s: %s" % (self.process.returncode, self.process.stderr.read().decode()[-2000:]))
            self.assertLess(time.monotonic(), deadline)
            try:
                with socket.socket(socket.AF_UNIX) as probe:
                    probe.settimeout(.2); probe.connect(str(self.path))
                return
            except (FileNotFoundError, ConnectionRefusedError, socket.timeout):
                time.sleep(.01)

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.terminate()
            _, err = self.process.communicate(timeout=10)
            self.assertNotIn(b"ERROR: AddressSanitizer", err)
            self.assertNotIn(b"runtime error", err)
        self.process = None

    def request(self, data, timeout=10):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(timeout); s.connect(str(self.path))
            s.sendall(data if data.endswith(b"\n") else data + b"\n")
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
            return reply

    def events(self):
        path = Path(str(self.path) + ".events")
        return [line.split(" ", 1)[1] for line in path.read_text().splitlines()] if path.exists() else []

    def status(self):
        return Path(str(self.path) + ".status").read_text().split()

    def query(self):
        reply = self.request(b"AT+FLIPRADIO?")
        self.assertTrue(reply.startswith(b"+FLIPRADIO: ") and reply.endswith(b"\nOK\n"), reply)
        return reply.split(b"\n")[0][12:].decode()

    def power_requests(self):
        return [e[len("TEST radio power args "):] for e in self.events() if e.startswith("TEST radio power args ")]

    def r60(self):
        return json.loads(self.request(b"AT+TESTRILCOUNTS").split(b"\n")[0])["r60"]

    def assert_refused_outbound(self):
        before = self.r60()
        for command in (b"ATD5550100123;", b"ATd5550100123;", SMS, b"AT+FLIPDATA=default", b"AT+FLIPUSSD=*225#",
                        b"AT+FLIPSS=cw?", b"AT+FLIPSS=cf,1,0,5550100", b"AT+EFUN=1", b"AT+efun=1", b"AT+CFUN=1",
                        b"AT+CFUN=1,1"):
            self.assertEqual(self.request(command), b"ERROR airplane mode\n", command)
        self.assertEqual(self.r60(), before)                     # nothing reached the radio
        self.assertNotIn("TEST service code *225#", self.events())
        self.assertNotIn("TEST ss ", self.events())

    # ---------------------------------------------------------------- control: passes before and after the change
    def test_control_without_airplane_mode_nothing_changes(self):
        self.start(FLIP_TEST_BOOT_SEQUENCE="immediate")
        self.assertIn("TEST radio power args 1,0,0", self.events())
        self.assertEqual(self.request(b"ATD5550100123;"), b"test response\nOK\n")
        self.assertEqual(self.request(SMS), b"+CMGS: 73\nOK\n")
        self.assertTrue(self.request(b"AT+EFUN=1").endswith(b"OK\n"))
        self.assertEqual(self.request(f"AT+FLIPECCDIAL={ECC}".encode()), b"OK\n")
        self.assertNotIn("TEST radio power args 1,1,1", self.events())   # RF was on: no power request for it

    # ---------------------------------------------------------------- normal operation
    def test_query_reports_power_airplane_and_blocker(self):
        self.assertEqual(self.query(), "1,0,0")

    def test_on_hangs_up_turns_rf_off_and_fences_ordinary_outbound(self):
        self.request(b"AT+TESTCALLS=1:0"); self.request(b"AT+CLCC")
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"OK\n")
        events = self.events()
        prop, hang, off = (events.index("TEST airplane property true"), events.index("TEST hang up all"),
                           events.index("TEST radio power args 0,0,0"))
        self.assertLess(prop, hang); self.assertLess(hang, off)       # stock: setting, then calls, then RF
        self.assertEqual(self.query(), "0,1,0")
        self.assertTrue(self.props.read_text().endswith("persist.vendor.radio.airplane.mode.on=true\n"))
        time.sleep(.2)
        self.assertNotIn(self.status()[2], ("1", "5"))              # no registration or signal survives RF off
        self.assertEqual(self.status()[4:6], ["99", "0"])
        self.assert_refused_outbound()
        for command in (b"AT+EFUN=0", b"AT+CFUN=4", b"AT+CFUN=0", b"AT+CSQ"):   # switching off and status pass
            self.assertTrue(self.request(command).endswith(b"OK\n"), command)

    def test_off_turns_rf_on_and_lifts_the_fence(self):
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"OK\n")
        self.assertEqual(self.request(b"AT+FLIPRADIO=1"), b"OK\n")
        self.assertEqual(self.power_requests(), ["0,0,0", "1,0,0"])
        self.assertEqual(self.query(), "1,0,0")
        self.assertTrue(self.props.read_text().endswith("=false\n"))
        self.assertEqual(self.request(b"ATD5550100123;"), b"test response\nOK\n")

    def test_saved_choice_fences_before_the_radio_is_switched(self):
        self.saved.write_text("1\n")
        self.assertEqual(self.query(), "1,1,0")
        self.assert_refused_outbound()
        self.saved.write_text("0\n")
        self.assertEqual(self.request(b"ATD5550100123;"), b"test response\nOK\n")

    def test_cell_broadcast_and_registration_recover_after_off(self):
        self.request(b"AT+TESTSMSREADY")
        time.sleep(.2)
        before = sum(e.startswith("TEST alert channels") for e in self.events())
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"OK\n")
        self.assertEqual(self.request(b"AT+FLIPRADIO=1"), b"OK\n")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and sum(e.startswith("TEST alert channels") for e in self.events()) <= before:
            time.sleep(.05)
        self.assertGreater(sum(e.startswith("TEST alert channels") for e in self.events()), before)
        while time.monotonic() < deadline and self.status()[2] != "1":
            time.sleep(.05)
        self.assertEqual(self.status()[2], "1")                       # registered again from the radio's own state

    # ---------------------------------------------------------------- boot, restart, reset, shutdown
    def test_backend_start_keeps_rf_off_when_saved_and_mirrors_the_property(self):
        self.saved.write_text("1\n")
        self.start(FLIP_TEST_BOOT_SEQUENCE="immediate")
        events = self.events()
        self.assertIn("+FLIPRADIO: airplane mode kept from the saved setting", events)
        self.assertLess(events.index("TEST airplane property true"), events.index("TEST radio power args 0,0,0"))
        self.assertNotIn("TEST radio power args 1,0,0", events)
        self.assertIn("TEST boot data allow", events)
        self.assertEqual(self.query(), "0,1,0")
        self.saved.write_text("0\n")
        self.start(FLIP_TEST_BOOT_SEQUENCE="immediate")
        self.assertEqual(self.power_requests()[-1], "1,0,0")
        self.assertTrue(self.props.read_text().endswith("=false\n"))
        self.assertEqual(self.query(), "1,0,0")

    def test_modem_reset_restarts_the_backend_and_airplane_mode_holds(self):
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"OK\n")
        self.saved.write_text("1\n")                                 # as flip-flight saved it
        try:
            self.request(b"AT+TESTMODEMRESET")
        except OSError:
            pass
        self.process.wait(timeout=5)
        self.start(FLIP_TEST_BOOT_SEQUENCE="delayed")
        self.assertEqual(self.power_requests()[-1], "0,0,0")
        self.assertEqual(self.query(), "0,1,0")

    def test_ready_sim_in_airplane_mode_does_no_radio_on_work(self):
        self.saved.write_text("1\n")
        self.start(FLIP_TEST_BOOT_SEQUENCE="immediate")
        for command in (b"AT+TESTCPIN=SIM PIN", b"AT+TESTCPIN=READY", b"AT+TESTSIMCHANGE", b"AT+TESTSMSREADY"):
            self.request(command)
        time.sleep(.5)
        self.assertEqual(self.power_requests(), ["0,0,0"])
        self.assertEqual(self.query(), "0,1,0")

    def test_shutdown_in_airplane_mode_keeps_the_choice(self):
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"OK\n")
        self.saved.write_text("1\n")
        self.assertEqual(self.request(b"AT+FLIPSHUTDOWN"), b"OK\n")
        self.assertEqual(self.request(b"AT+FLIPRADIO=1"), b"ERROR radio is shutting down\n")
        self.assertEqual(self.saved.read_text(), "1\n")
        self.assertTrue(self.props.read_text().endswith("=true\n"))

    # ---------------------------------------------------------------- emergency
    def test_emergency_dial_leaves_airplane_mode_powers_for_ecc_then_uses_151(self):
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"OK\n")
        self.saved.write_text("1\n")
        self.assertEqual(self.request(f"AT+FLIPECCDIAL={ECC}".encode()), b"OK\n")
        events = self.events()
        power = events.index("TEST radio power args 1,1,1")
        self.assertLess(events.index("TEST airplane property false"), power)
        self.assertLess(power, events.index(f"TEST emergency dial {ECC} category=0 routing=0 testing=0"))
        self.assertIn("+FLIPRADIO: airplane mode restore requested", events)
        self.assertEqual(self.saved.read_text(), "0\n")               # stock RadioOnHelper: airplane mode is off
        self.assertEqual(self.query(), "1,0,1")                       # an emergency call is up
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"ERROR emergency call active\n")
        self.assertEqual(self.power_requests(), ["0,0,0", "1,1,1"])

    def test_emergency_dial_by_atd_and_with_only_the_choice_saved(self):
        self.saved.write_text("1\n")
        self.assertEqual(self.request(f"ATD{ECC};".encode()), b"OK\n")
        self.assertEqual(self.power_requests(), ["1,1,1"])
        self.assertEqual(self.saved.read_text(), "0\n")

    def test_emergency_dial_is_attempted_even_when_rf_cannot_be_powered(self):
        self.start(FLIP_TEST_RADIO_POWER="error", FLIP_TEST_BOOT_SEQUENCE="immediate")   # rf starts on: error only at runtime
        self.saved.write_text("1\n")
        self.assertEqual(self.request(f"AT+FLIPECCDIAL={ECC}".encode()), b"OK\n")
        self.assertIn(f"TEST emergency dial {ECC} category=0 routing=0 testing=0", self.events())
        self.assertIn("+FLIPRADIO: emergency radio on error=2", self.events())

    def test_no_airplane_mode_during_an_emergency_call_or_callback_mode(self):
        self.start(FLIP_TEST_ECCLIST=ECC + ",5550100101")
        self.request(b"AT+TESTCALLS=1:0"); self.request(b"AT+CLCC")    # the fake lists 5550100101: an emergency number
        self.assertEqual(self.query(), "1,0,1")
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"ERROR emergency call active\n")
        self.request(b"AT+TESTCALLS="); self.request(b"AT+CLCC")
        self.request(b"AT+TESTECBM=1")
        self.assertEqual(self.query(), "1,0,2")
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"ERROR callback mode active\n")
        self.assertEqual(self.power_requests(), [])
        self.assertEqual(self.request(b"ATD5550100123;"), b"test response\nOK\n")      # never fenced by a refusal
        self.assertEqual(self.request(b"AT+FLIPRADIO=0,1"), b"OK\n")
        events = self.events()
        self.assertLess(events.index("TEST callback mode exit request"), events.index("TEST radio power args 0,0,0"))
        self.assertEqual(self.request(b"AT+FLIPRADIO=1"), b"OK\n")
        self.request(b"AT+TESTSCBM=1")
        self.assertEqual(self.request(b"AT+FLIPRADIO=0,1"), b"OK\n")
        self.assertIn("TEST text callback mode exit request", self.events())

    # ---------------------------------------------------------------- failures
    def test_rf_off_failures_are_reported_and_the_fence_stays(self):
        for mode, reply in (("error", b"ERROR radio did not turn off\n"), ("lie", b"ERROR radio did not turn off\n"),
                            ("hang", b"ERROR radio did not turn off\n")):
            self.start(FLIP_TEST_RADIO_POWER=mode)
            self.assertEqual(self.request(b"AT+FLIPRADIO=0"), reply, mode)
            self.assertEqual(self.query(), "1,1,0", mode)              # truthful: RF still on, ordinary requests refused
            self.assert_refused_outbound()
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"ERROR radio did not turn off\n")   # token still held: busy
        self.start(FLIP_TEST_RADIO_POWER="late")
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"OK\n")    # the state follows a little later: waited for

    def test_a_request_the_radio_still_holds_is_never_reused(self):
        mode = Path(self.directory.name) / "mode"
        mode.write_text("hang\n")
        self.start(FLIP_TEST_RADIO_POWER_FILE=str(mode))
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"ERROR radio did not turn off\n")
        mode.write_text("\n")                                       # the radio would answer a new request now
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"ERROR radio did not turn off\n")
        self.assertEqual(self.request(b"AT+FLIPRADIO=1"), b"ERROR radio did not turn on\n")
        self.assertEqual(len(self.power_requests()), 1)              # its token is still the vendor's

    def test_rf_on_failure_keeps_the_fence_until_rf_is_confirmed(self):
        mode = Path(self.directory.name) / "mode"
        self.start(FLIP_TEST_RADIO_POWER_FILE=str(mode))
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"OK\n")
        mode.write_text("on-error\n")
        self.assertEqual(self.request(b"AT+FLIPRADIO=1"), b"ERROR radio did not turn on\n")
        self.assertEqual(self.query(), "0,1,0")
        self.assert_refused_outbound()
        mode.write_text("\n")
        self.assertEqual(self.request(b"AT+FLIPRADIO=1"), b"OK\n")
        self.assertEqual(self.query(), "1,0,0")

    def test_property_failure_is_reported_but_rf_still_goes_off(self):
        self.start(FLIP_TEST_FLIGHT_PROPERTY_FAIL="1")
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"ERROR airplane setting not saved\n")
        self.assertEqual(self.query(), "0,1,0")

    def test_unavailable_radio_raises_the_fence_without_a_request(self):
        self.start(FLIP_TEST_RADIO_STATE="unavailable")
        self.assertEqual(self.request(b"AT+FLIPRADIO=0"), b"ERROR radio unavailable\n")
        self.assertEqual(self.power_requests(), [])
        self.assertEqual(self.query(), "2,1,0")
        self.assertEqual(self.request(b"AT+FLIPRADIO=1"), b"ERROR radio unavailable\n")
        self.assertEqual(self.query(), "2,1,0")

    def test_invalid_requests(self):
        for command in (b"AT+FLIPRADIO=2", b"AT+FLIPRADIO=0,2", b"AT+FLIPRADIO=1,1", b"AT+FLIPRADIO", b"AT+FLIPRADIO=01"):
            self.assertEqual(self.request(command), b"ERROR invalid airplane mode request\n", command)
        self.assertEqual(self.power_requests(), [])

    # ---------------------------------------------------------------- rapid changes
    def test_rapid_toggles_are_serialised_and_end_in_the_last_state(self):
        replies = []
        def toggle(value):
            replies.append(self.request(b"AT+FLIPRADIO=%d" % value, timeout=30))
        threads = [threading.Thread(target=toggle, args=(i % 2,)) for i in range(7)]
        for thread in threads:
            thread.start(); time.sleep(.01)
        for thread in threads:
            thread.join()
        self.assertEqual(replies, [b"OK\n"] * 7)
        self.assertEqual(len(self.power_requests()), 7)
        for value in (0, 1, 0):
            self.assertEqual(self.request(b"AT+FLIPRADIO=%d" % value), b"OK\n")
        self.assertEqual(self.query(), "0,1,0")
        self.assertEqual(self.power_requests()[-1], "0,0,0")


if __name__ == "__main__":
    unittest.main()

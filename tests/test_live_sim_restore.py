"""Queue 54: a changed, ready SIM is configured while the radio runs (MTK unsolicited 1019).

The real adapter (host build, fake stock RIL) decides WHEN to run flip-radio-restore: on a card becoming READY,
or READY again after a SIM change. A removed, locked or unreadable card requests nothing; a request during a
running restore starts exactly one more after it; during a call the restore waits for an observed idle
transition. The restore child is held by the test build (TEST restore started / AT+TESTRESTOREDONE=N).
What the restore does with a repeated or a new card is tested in test_radio_restore.py."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools/telephony"))
from radio_fixture import wait_for_listener

SOURCES = ["build/tools/flip-rild.c", "tools/telephony/signal/signal_level.c",
           "tools/telephony/signal/data_registration.c", "tools/telephony/sar/wifi_sar.c"]


class LiveSimRestore(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-live-sim-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-fsanitize=address,undefined", "-o", str(cls.binary)] + [str(ROOT / s) for s in SOURCES], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def start(self, cpin="READY"):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-live-sim-run-")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "radio.sock"
        env = dict(os.environ, FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(Path(self.directory.name) / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(Path(self.directory.name) / "shutting-down"),
                   FLIP_TEST_INITIAL_CPIN=cpin)
        self.process = subprocess.Popen([self.binary], env=env)
        self.addCleanup(self.stop)
        wait_for_listener(self.process, self.path)
        self.request(b"AT+CPIN?\n")                 # the adapter's first look at the card

    def stop(self):
        self.process.terminate()
        self.process.wait(timeout=5)

    def request(self, data):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(5)
            s.connect(str(self.path))
            s.sendall(data)
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
            return reply

    def events(self):
        p = Path(str(self.path) + ".events")
        return p.read_text().splitlines() if p.exists() else []

    def started(self):
        return sum(e.endswith("TEST restore started") for e in self.events())

    def settle(self):
        """Lets the adapter's loop run: a status round trip, then a short quiet time."""
        self.request(b"AT+CSQ\n")
        time.sleep(0.15)
        self.request(b"AT+CSQ\n")

    def wait_started(self, count):
        deadline = time.monotonic() + 5
        while self.started() < count and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.started(), count, self.events())

    def finish(self, code=0):
        self.assertTrue(self.request(b"AT+TESTRESTOREDONE=%d\n" % code).endswith(b"OK\n"))
        self.settle()

    def set_calls(self, fixture):
        self.request(b"AT+TESTCALLS=" + fixture + b"\n")
        self.request(b"AT+CLCC\n")
        self.settle()

    # --- the journey the old adapter never configured -----------------------------------------------------
    def test_changed_ready_sim_requests_a_restore(self):
        self.start()
        self.wait_started(1)                         # first READY of this backend
        self.finish()
        self.request(b"AT+TESTSIMPLUGOUT\n")         # card out ...
        self.request(b"AT+TESTCPIN=READY\n")         # ... another card in, READY (1019)
        self.request(b"AT+CPIN?\n")
        self.wait_started(2)
        self.finish()
        self.request(b"AT+TESTCPIN=READY\n")         # a refresh (1019) with the card still READY
        self.request(b"AT+CPIN?\n")
        self.wait_started(3)                         # the restore compares; writes nothing for the same card
        self.assertNotIn("TEST restore overlap", "\n".join(self.events()))

    def test_ready_without_change_and_status_noise_request_nothing(self):
        self.start()
        self.wait_started(1)
        self.finish()
        for _ in range(3):
            self.request(b"AT+TESTLINE=+CPIN: READY\n")
            self.request(b"AT+CPIN?\n")
            self.request(b"AT+CSQ\n")
        self.settle()
        self.assertEqual(self.started(), 1, self.events())

    def test_removed_or_locked_card_requests_nothing(self):
        self.start(cpin="SIM PIN")
        self.settle()
        self.assertEqual(self.started(), 0)
        self.request(b"AT+TESTCPIN=SIM PUK\n"); self.request(b"AT+CPIN?\n")
        self.request(b"AT+TESTSIMPLUGOUT\n"); self.request(b"AT+CPIN?\n")
        self.request(b"AT+TESTCPIN=ERROR\n"); self.request(b"AT+CPIN?\n")
        self.settle()
        self.assertEqual(self.started(), 0, self.events())
        self.request(b"AT+TESTCPIN=READY\n"); self.request(b"AT+CPIN?\n")   # the PIN entered: now it counts
        self.wait_started(1)

    def test_ready_card_wakes_the_adapter_by_itself(self):
        """Nothing else happens on a quiet phone: the READY card alone must start the restore."""
        self.start(cpin="SIM PIN")
        self.settle()
        self.assertEqual(self.started(), 0)
        self.request(b"AT+TESTCPIN=READY\n")         # one command; no further traffic
        self.wait_started(1)

    def test_change_during_a_running_restore_runs_once_more(self):
        self.start()
        self.wait_started(1)                         # held: still running
        self.request(b"AT+TESTSIMPLUGOUT\n")
        self.request(b"AT+TESTCPIN=READY\n"); self.request(b"AT+CPIN?\n")
        self.request(b"AT+TESTCPIN=READY\n"); self.request(b"AT+CPIN?\n")   # a burst: two changes
        self.settle()
        self.assertEqual(self.started(), 1)
        self.assertNotIn("TEST restore overlap", "\n".join(self.events()))
        self.finish()
        self.wait_started(2)                         # exactly one more, for the newest card
        self.finish()
        self.settle()
        self.assertEqual(self.started(), 2)

    def test_restore_waits_for_an_observed_idle_transition(self):
        self.start()
        self.wait_started(1)
        self.finish()
        self.set_calls(b"1:0")                       # in a call (regular or emergency: same path)
        self.request(b"AT+TESTSIMPLUGOUT\n")
        self.request(b"AT+TESTCPIN=READY\n"); self.request(b"AT+CPIN?\n")
        self.settle()
        self.assertEqual(self.started(), 1, "restore started during a call")
        self.set_calls(b"")                          # the call ends
        self.wait_started(2)

    def test_busy_restore_retries_after_a_call_not_in_a_loop(self):
        self.start()
        self.wait_started(1)
        self.finish(75)                              # busy: no immediate retry
        self.settle()
        self.assertEqual(self.started(), 1)
        self.set_calls(b"1:0")
        self.set_calls(b"")
        self.wait_started(2)


class CarrierDomain(unittest.TestCase):
    """flip-carrier domain: a digest of what auto would apply; reads only, no subscriber data out."""

    @classmethod
    def setUpClass(cls):
        import importlib.machinery
        os.environ["FLIP_CARRIER_DATA"] = str(ROOT / "build/rootfs-overlay/usr/share/flip/carriers.json")
        os.environ["FLIP_CARRIER_OVERRIDES"] = str(ROOT / "build/rootfs-overlay/usr/share/flip/carrier-overrides.json")
        cls.carrier = importlib.machinery.SourceFileLoader(
            "flipcarrier_q54", str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-carrier")).load_module()

    def sim(self, imsi="311480000000000", gid1="", iccid="8901000000000000001"):
        return dict(imsi=imsi, mnc_digits=3, gid1=gid1, gid2="", spn="", iccid=iccid)

    def digest(self, sim):
        import contextlib, io
        from unittest import mock
        c = self.carrier
        out = io.StringIO()
        with mock.patch("sys.argv", ["flip-carrier", "domain"]), mock.patch.object(c, "read_sim", return_value=sim), \
             mock.patch.object(c, "at", side_effect=AssertionError("modem command in domain mode")), \
             mock.patch.object(c, "apply", side_effect=AssertionError("apply in domain mode")), \
             mock.patch.object(c, "prepare_pack", side_effect=AssertionError("pack in domain mode")), \
             mock.patch.object(c, "runtime_settings", side_effect=AssertionError("settings in domain mode")), \
             contextlib.redirect_stdout(out):
            c.main()
        return out.getvalue().strip()

    def test_digest_follows_card_and_selection_only(self):
        a = self.digest(self.sim())
        self.assertRegex(a, r"^[0-9a-f]{32}$")
        self.assertEqual(a, self.digest(self.sim()))
        self.assertNotEqual(a, self.digest(self.sim(iccid="8901000000000000002")))     # same operator, other card
        self.assertNotEqual(a, self.digest(self.sim(imsi="310260000000000")))          # other operator
        self.assertNotEqual(a, self.digest(self.sim(gid1="BA01")))                     # MVNO on the same network
        for secret in ("311480000000000", "8901000000000000001"):
            self.assertNotIn(secret, a)

    def test_unreadable_card_exits_3_without_effects(self):
        from unittest import mock
        c = self.carrier
        with mock.patch("sys.argv", ["flip-carrier", "domain"]), \
             mock.patch.object(c, "read_sim", side_effect=RuntimeError("no EF")) as reader, \
             mock.patch.object(c.time, "sleep"), \
             mock.patch.object(c, "apply", side_effect=AssertionError("apply")), \
             mock.patch.object(c, "select", side_effect=AssertionError("select")):
            with self.assertRaises(SystemExit) as result:
                c.main()
        self.assertEqual(result.exception.code, 3)
        self.assertEqual(reader.call_count, 3)


if __name__ == "__main__":
    unittest.main(verbosity=1)

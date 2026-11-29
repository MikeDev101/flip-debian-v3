"""flip-rild Caller ID on outgoing calls (build/tools/rild-clir.h; docs/telephony/S-call-settings.md):
a raw ATD carries stock's CLIR prefix (#31# hide, *31# show) from the saved value, *67 / *82, or nothing; a dial the
person prefixed is left alone; emergency numbers never get one; the saved value is re-sent on registration.
The recorder (dial-guard/guard_record.c) shows the exact string that reached the fake RIL. Synthetic numbers only.
python3 -I tools/telephony/call-settings/test_rild_clir.py"""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/telephony"))
from radio_fixture import wait_for_listener  # noqa: E402

HELPERS = ["tools/telephony/signal/signal_level.c", "tools/telephony/signal/data_registration.c",
           "tools/telephony/sar/wifi_sar.c"]
CALL = "+15550100123"


class CallerId(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-rild-clir-build-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        subprocess.run(["cc", "-DFLIP_RILD_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-I", str(ROOT / "build/tools"), "-o", str(cls.binary),
                        str(ROOT / "tools/telephony/dial-guard/guard_record.c"), *[str(ROOT / s) for s in HELPERS]],
                       check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def start(self, **extra):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-rild-clir-")
        root = Path(self.directory.name)
        self.path, self.record = root / "radio.sock", root / "record"
        env = {k: v for k, v in os.environ.items() if k not in ("FLIP_TEST_CLIR_N", "FLIP_TEST_SS")}
        env.update(FLIP_MODEM_SOCK=str(self.path), FLIP_SMS_INBOX=str(root / "inbox"),
                   FLIP_RADIO_SHUTDOWN_MARKER=str(root / "shutting-down"), FLIP_DEVICE_DIR=str(root / "device"),
                   FLIP_TEST_RIL_RECORD=str(self.record), **extra)
        self.process = subprocess.Popen([self.binary], env=env)
        wait_for_listener(self.process, self.path)

    def stop(self):
        if hasattr(self, "process"):
            self.process.terminate(); self.process.wait(timeout=5); self.directory.cleanup()
            del self.process

    tearDown = stop

    def request(self, text):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(10); s.connect(str(self.path)); s.sendall(text.encode() + b"\n"); s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
        return reply.decode()

    def recorded(self):
        try:
            return self.record.read_text().splitlines()
        except FileNotFoundError:
            return []

    def events(self):
        try:
            return Path(str(self.path) + ".events").read_text()
        except FileNotFoundError:
            return ""

    def dialled(self, line):
        """The request-60 dial strings that reached the radio while LINE was handled, and the reply."""
        before = len(self.recorded())
        reply = self.request(line)
        return [r[3:] for r in self.recorded()[before:] if r.startswith("60 ATD")], reply

    def wait_for(self, condition, seconds=5):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.05)
        return condition()

    def test_nothing_saved_dials_unchanged(self):
        self.start()
        self.assertEqual(self.dialled(f"ATD{CALL};")[0], [f"ATD{CALL};"])
        time.sleep(0.5)
        self.assertNotIn("TEST ss 32", self.events())               # nothing saved: nothing re-sent

    def test_saved_value_becomes_stock_prefix(self):
        self.start()
        for mode, expected in (("1", f"ATD#31#{CALL};"), ("2", f"ATD*31#{CALL};"), ("0", f"ATD{CALL};")):
            self.assertEqual(self.request(f"AT+FLIPSS=clir,{mode}"), "OK\n")
            self.assertEqual(self.dialled(f"ATD{CALL};")[0], [expected], mode)

    def test_refused_setting_is_not_applied(self):
        self.start(FLIP_TEST_SS="refuse")
        self.assertEqual(self.request("AT+FLIPSS=clir,1"), "ERROR ss 38\n")
        self.assertEqual(self.dialled(f"ATD{CALL};")[0], [f"ATD{CALL};"])

    def test_per_call_codes(self):
        self.start(FLIP_TEST_CLIR_N="2")
        number = CALL[1:]
        self.assertEqual(self.dialled(f"ATD*67{number};")[0], [f"ATD#31#*67{number};"])     # TCL: 1, digits kept
        self.assertEqual(self.dialled(f"ATD*82{number};")[0], [f"ATD*31#*82{number};"])     # TCL: 2
        self.assertEqual(self.dialled(f"ATD#31#{CALL};")[0], [f"ATD#31#{CALL};"])           # the person's own
        self.assertEqual(self.dialled(f"ATD*31#{CALL};")[0], [f"ATD*31#{CALL};"])

    def test_saved_slot_field_from_multi_sim_property(self):
        self.start(FLIP_TEST_CLIR_N="1,2")
        self.assertEqual(self.dialled(f"ATD{CALL};")[0], [f"ATD#31#{CALL};"])

    def test_unreadable_saved_value_adds_nothing(self):
        for value in ("", "3", "12", "x", "-1"):
            with self.subTest(value=value):
                self.start(FLIP_TEST_CLIR_N=value)
                self.assertEqual(self.dialled(f"ATD{CALL};")[0], [f"ATD{CALL};"])
                self.stop()

    def test_emergency_never_prefixed(self):
        self.start(FLIP_TEST_CLIR_N="1")
        before = len(self.recorded())
        self.request("ATD911;")
        reached = self.recorded()[before:]
        self.assertIn("151 911", reached)
        self.assertFalse([r for r in reached if r.startswith("60 ATD")])

    def test_non_dial_lines_untouched(self):
        self.start(FLIP_TEST_CLIR_N="1")
        before = len(self.recorded())
        self.request("ATD;")
        self.request(f"ATD{CALL}")                                  # not a voice dial (no ';')
        reached = [r for r in self.recorded()[before:] if r.startswith("60 ATD")]
        self.assertEqual(reached, ["60 ATD;", f"60 ATD{CALL}"])

    def test_line_too_long_is_refused_not_shown(self):
        self.start(FLIP_TEST_CLIR_N="1")
        dialled, reply = self.dialled("ATD" + "1" * 1016 + ";")
        self.assertEqual((dialled, reply), ([], "ERROR dial string too long\n"))
        dialled, _ = self.dialled("ATD" + "1" * 1015 + ";")            # 1023 with the prefix: still fits
        self.assertEqual(dialled, ["ATD#31#" + "1" * 1015 + ";"])

    def test_saved_value_resent_on_registration(self):
        self.start(FLIP_TEST_CLIR_N="1")
        self.assertTrue(self.wait_for(lambda: "TEST ss 32 1,-1" in self.events()), self.events())
        count = self.events().count("TEST ss 32 ")
        self.request("AT+CREG?")                                   # still registered: no second re-send
        time.sleep(0.5)
        self.assertEqual(self.events().count("TEST ss 32 "), count)


if __name__ == "__main__":
    unittest.main()

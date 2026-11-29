#!/usr/bin/python3 -B
"""The saved Wi-Fi/Bluetooth choice kept by the real flip-wifi and flip-bt (their own sandboxes from tests/ and
tools/platform/bt-chip/), the shared radio-preference library, and the boot start in /etc/init.d/flip-radio.

    python3 -I -B tools/platform/flight-mode/test_radio_preference.py   (FLIP_FLIGHT_TREE=PATH for another tree)"""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import flight_fixture  # noqa: E402

TREE = flight_fixture.tree()
PREFERENCE = TREE / "build/rootfs-overlay/usr/local/lib/flip/radio-preference"
os.environ["FLIP_RADIO_PREFERENCE"] = str(PREFERENCE)        # the bt sandbox runs a copy of flip-bt elsewhere
os.environ["FLIP_BOUNDED_LOG"] = str(PREFERENCE.parent / "bounded-log.sh")   # and the boot sandbox a copy of flip-radio


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


wifi_tests = load("flight_wifi_backend", TREE / "tests/test_wifi_backend.py")
bt_tests = load("flight_bt_chip", TREE / "tools/platform/bt-chip/test_bt_chip.py")


def only_new(base):
    """The sandbox of an existing suite without re-running that suite's own tests here."""
    return {name: None for name in dir(base) if name.startswith("test_")}


class Library(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flight-pref-"); self.addCleanup(self.tmp.cleanup)
        self.etc = Path(self.tmp.name) / "flip"
        self.assertTrue(PREFERENCE.is_file(), "the shared radio-preference library is missing")

    def run_lib(self, script):
        return subprocess.run(["sh", "-c", '. "$1"; ' + script, "sh", str(PREFERENCE)], env=dict(os.environ, FLIP_ETC=str(self.etc)),
                              capture_output=True, text=True)

    def files(self):
        return sorted(p.name for p in self.etc.iterdir()) if self.etc.exists() else []

    def test_the_three_stock_states_and_their_transitions(self):
        self.assertEqual(self.run_lib("pref_on wifi").returncode, 0)
        self.assertEqual(self.files(), ["autostart-wifi"])                       # 1 on
        self.assertEqual(self.run_lib("pref_pause wifi").returncode, 0)
        self.assertEqual(self.files(), ["airplane-resume-wifi"])                 # 3 / BT 2: off for airplane mode
        self.assertEqual(self.run_lib("pref_wanted wifi").returncode, 0)
        self.assertEqual(self.run_lib("pref_on wifi").returncode, 0)
        self.assertEqual(self.files(), ["autostart-wifi"])                       # 2 / BT 1: turned on in airplane mode
        self.assertEqual(self.run_lib("pref_off wifi").returncode, 0)
        self.assertEqual(self.files(), [])                                       # 0 off
        self.assertNotEqual(self.run_lib("pref_wanted wifi").returncode, 0)
        self.assertEqual(self.run_lib("pref_pause wifi").returncode, 0)
        self.assertEqual(self.files(), [])                                       # off stays off

    def test_a_pause_that_cannot_save_its_marker_keeps_the_on_choice(self):
        self.etc.mkdir(); (self.etc / "autostart-wifi").touch()
        (self.etc / "airplane-resume-wifi").symlink_to("/proc/self/no-such-dir/marker")   # cannot be created
        self.assertNotEqual(self.run_lib("pref_pause wifi").returncode, 0)
        self.assertIn("autostart-wifi", self.files())                    # the marker first: "on" is never lost

    def test_a_write_that_fails_is_reported(self):
        self.etc.mkdir(); (self.etc / "autostart-bt").touch(); self.etc.chmod(0o555)
        self.addCleanup(self.etc.chmod, 0o755)
        if os.access(self.etc, os.W_OK):
            self.skipTest("running as root")
        self.assertNotEqual(self.run_lib("pref_on wifi").returncode, 0)          # cannot create
        self.assertNotEqual(self.run_lib("pref_off bt").returncode, 0)
        self.assertNotEqual(self.run_lib("pref_pause bt").returncode, 0)
        self.assertEqual(self.files(), ["autostart-bt"])


class Wifi(wifi_tests.WifiBackend):
    locals().update(only_new(wifi_tests.WifiBackend))

    def flip(self):
        return self.root / "flip"

    def prefs(self):
        return sorted(p.name for p in self.flip().iterdir()) if self.flip().exists() else []

    def test_control_a_good_connection_is_saved_for_the_next_start(self):
        self.legacy_store()
        self.assertEqual(self.connect("HomeNet").returncode, 0)
        self.assertEqual(self.prefs(), ["autostart-wifi"])

    def test_turning_off_is_saved(self):
        self.flip().mkdir(); (self.flip() / "autostart-wifi").touch(); (self.flip() / "airplane-resume-wifi").touch()
        result = self.run_wifi("down")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.prefs(), [])

    def test_turning_on_is_saved(self):
        self.legacy_store()
        result = self.run_wifi("reconnect")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.prefs(), ["autostart-wifi"])

    def test_pause_remembers_and_resume_rejoins_without_waiting_for_a_network(self):
        self.legacy_store()
        self.flip().mkdir(); (self.flip() / "autostart-wifi").touch()
        self.assertEqual(self.run_wifi("pause").returncode, 0)
        self.assertEqual(self.prefs(), ["airplane-resume-wifi"])
        (self.root / "calls").unlink(missing_ok=True)
        (self.root / "status").write_text("wpa_state=SCANNING\n")              # nothing in range
        result = self.run_wifi("resume")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.prefs(), ["autostart-wifi"])
        self.assertEqual([c["argv"][-1] for c in self.calls("wpa_supplicant")], [str(self.store)])

    def test_resume_of_a_radio_that_was_off_does_nothing(self):
        self.legacy_store()
        self.assertEqual(self.run_wifi("resume").returncode, 0)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.prefs(), [])

    def test_turning_on_when_the_choice_cannot_be_saved_is_said_not_fatal(self):
        self.legacy_store()
        self.flip().mkdir(); self.flip().chmod(0o555); self.addCleanup(self.flip().chmod, 0o755)
        if os.access(self.flip(), os.W_OK):
            self.skipTest("running as root")
        result = self.run_wifi("reconnect")
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertIn("could not be saved", result.stdout.decode())

    def test_a_choice_that_cannot_be_saved_is_said(self):
        self.flip().mkdir(); (self.flip() / "autostart-wifi").touch(); self.flip().chmod(0o555)
        self.addCleanup(self.flip().chmod, 0o755)
        if os.access(self.flip(), os.W_OK):
            self.skipTest("running as root")
        result = self.run_wifi("down")
        self.assertEqual(result.returncode, 3)
        self.assertIn("could not be saved", result.stdout.decode())


class Bluetooth(bt_tests.FlipBt):
    locals().update(only_new(bt_tests.FlipBt))

    def flip(self):
        return self.root / "etc/flip"

    def prefs(self):
        return sorted(p.name for p in self.flip().iterdir()) if self.flip().exists() else []

    def working_chip(self):
        self.chip('mkdir -p "$FLIP_BT_ROOT/sys/class/bluetooth/hci0"\ntrap \'rm -rf "$FLIP_BT_ROOT/sys/class/bluetooth/hci0"; exit 0\' TERM\n'
                  'while :; do sleep 0.1; done')

    def test_up_and_down_are_saved(self):
        self.working_chip()
        self.assertEqual(self.run_bt("up").returncode, 0)
        self.assertEqual(self.prefs(), ["autostart-bt"])
        self.assertEqual(self.run_bt("down").returncode, 0)
        self.assertEqual(self.prefs(), [])

    def test_pause_and_resume(self):
        self.working_chip()
        self.assertEqual(self.run_bt("up").returncode, 0)
        self.assertEqual(self.run_bt("pause").returncode, 0)
        self.assertEqual(self.prefs(), ["airplane-resume-bt"])
        self.assertFalse((self.root / "sys/class/bluetooth/hci0").exists())
        self.assertEqual(self.run_bt("resume").returncode, 0)
        self.assertEqual(self.prefs(), ["autostart-bt"])
        self.assertTrue((self.root / "sys/class/bluetooth/hci0").exists())
        self.assertEqual(self.run_bt("down").returncode, 0)

    def test_resume_of_a_radio_that_was_off_starts_nothing(self):
        self.chip("echo started >> \"$FLIP_BT_ROOT/calls\"; exit 3")
        self.assertEqual(self.run_bt("resume").returncode, 0)
        calls = (self.root / "calls").read_text() if (self.root / "calls").exists() else ""
        self.assertNotIn("started", calls)


class Boot(unittest.TestCase):
    """/etc/init.d/flip-radio start with every radio command recorded, /etc/flip moved into a sandbox."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flight-boot-"); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / "bin").mkdir(); (self.root / "flip").mkdir(); (self.root / "log").mkdir()
        for name in ("flip-modem", "flip-wifi", "flip-bt"):
            stub = self.root / "bin" / name
            stub.write_text('#!/bin/sh\necho "%s $*" >> "%s/calls"\n' % (name, self.root)); stub.chmod(0o755)
        flight = TREE / "build/rootfs-overlay/usr/local/sbin/flip-flight"
        text = (TREE / "build/rootfs-overlay/etc/init.d/flip-radio").read_text()
        text = text.replace("/etc/flip", str(self.root / "flip")).replace("/var/log", str(self.root / "log"))
        text = text.replace("export PATH=", "export FLIP_ETC=%s; export PATH=%s:%s:" % (self.root / "flip", self.root / "bin", flight.parent))
        self.script = self.root / "flip-radio"; self.script.write_text(text)

    def boot(self, *files, airplane=False):
        for name in ("autostart-modem",) + files:
            (self.root / "flip" / name).touch()
        if airplane:
            (self.root / "flip/flight_mode").write_text("1\n")
        subprocess.run(["sh", str(self.script), "start"], check=True, timeout=10)
        for _ in range(100):
            calls = (self.root / "calls").read_text().split("\n") if (self.root / "calls").exists() else []
            if len([c for c in calls if c]) >= 1 + len([f for f in files if True]) or _ == 99:
                break
            import time; time.sleep(.05)
        import time; time.sleep(.3)
        return sorted(c for c in (self.root / "calls").read_text().split("\n") if c)

    def test_control_normal_boot_starts_what_is_on(self):
        self.assertEqual(self.boot("autostart-wifi", "autostart-bt"), ["flip-bt up", "flip-modem up", "flip-wifi reconnect"])

    def test_control_airplane_boot_starts_the_modem_and_radios_turned_on_there(self):
        self.assertEqual(self.boot("autostart-wifi", "airplane-resume-bt", airplane=True), ["flip-modem up", "flip-wifi reconnect"])

    def test_boot_after_an_interrupted_exit_resumes_the_remembered_radio(self):
        self.assertEqual(self.boot("airplane-resume-bt"), ["flip-bt resume", "flip-modem up"])

    def test_interrupted_pause_counts_as_paused_at_an_airplane_boot(self):
        self.assertEqual(self.boot("autostart-wifi", "airplane-resume-wifi", airplane=True), ["flip-modem up"])


class LegacyBootstrap(unittest.TestCase):
    """Source check (flip-modem's bootstrap needs the modem): the stock power command follows the saved choice."""

    def test_bootstrap_power_command_follows_airplane_mode(self):
        text = (TREE / "build/rootfs-overlay/usr/local/sbin/flip-modem").read_text()
        self.assertIn("power=1; [ \"$(flip-flight saved)\" != 1 ] || power=0", text)
        self.assertIn('"AT+EFUN=$power"; do', text)
        self.assertNotIn("'AT+EFUN=1'; do", text)


if __name__ == "__main__":
    unittest.main()

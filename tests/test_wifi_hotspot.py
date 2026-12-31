"""flip-wifi and the Wi-Fi hotspot: station Wi-Fi and the hotspot are exclusive, as on stock. Turning Wi-Fi on (up,
reconnect, connect, join) turns a running or starting hotspot off first; a scan is refused while the hotspot holds
the radio; the hotspot's own calls (FLIP_HOTSPOT_INTERNAL=1) are never redirected and leave the saved choice alone.
Commands are mocked as in test_wifi_backend.py; flip-hotspot is a stand-in, its supervisor a process named
flip-hotspotd.
python3 -I -m unittest discover -s tests -p test_wifi_hotspot.py"""
import fcntl
import json
import os
import signal
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_wifi_backend as base  # noqa: E402

HOTSPOT = r'''#!/bin/sh
printf '{"name": "flip-hotspot", "argv": ["%s"], "stdin": "%s", "internal": "%s"}\n' "$1" "$(readlink /proc/$$/fd/0)" "${FLIP_HOTSPOT_INTERNAL:-}" >> "$WIFI_TEST_ROOT/calls"
[ ! -e "$WIFI_TEST_ROOT/hotspot-stuck" ] || { echo busy; exit 1; }
pid=$(cat "$FLIP_HOTSPOT_RUN/supervisor.pid" 2>/dev/null) && kill "$pid"; rm -f "$FLIP_HOTSPOT_RUN/supervisor.pid"
[ ! -e "$WIFI_TEST_ROOT/hotspot-owes" ] || { echo busy; exit 1; }     # off, but its data context not given back yet
'''


class WifiAndHotspot(unittest.TestCase):
    setUp_base = base.WifiBackend.setUp
    run_wifi = base.WifiBackend.run_wifi
    connect = base.WifiBackend.connect
    calls = base.WifiBackend.calls
    legacy_store = base.WifiBackend.legacy_store
    watchers = base.WifiBackend.watchers
    stop_watchers = base.WifiBackend.stop_watchers
    clients = base.WifiBackend.clients
    stop_clients = base.WifiBackend.stop_clients
    mine = base.WifiBackend.mine
    stop_everything = base.WifiBackend.stop_everything

    def setUp(self):
        self.setUp_base()
        self.hotspot = self.root / "hotspot"; self.hotspot.mkdir()
        stub = self.root / "bin/flip-hotspot"; stub.write_text(HOTSPOT); stub.chmod(0o755)
        self.env["FLIP_HOTSPOT_RUN"] = str(self.hotspot)

    def hotspot_on(self):
        supervisor = self.root / "bin/flip-hotspotd"                     # a script: its comm is its name
        supervisor.write_text("#!/bin/sh\nwhile :; do sleep 1; done\n"); supervisor.chmod(0o755)
        daemon = subprocess.Popen([str(supervisor)], start_new_session=True)
        self.addCleanup(lambda: (os.killpg(daemon.pid, signal.SIGKILL) if daemon.poll() is None else None, daemon.wait()))
        (self.hotspot / "supervisor.pid").write_text("%d\n" % daemon.pid)
        return daemon

    def order(self):
        return [c["name"] for c in self.calls() if c["name"] in ("flip-hotspot", "wpa_supplicant", "iw")]

    def test_turning_wifi_on_turns_the_hotspot_off_first(self):
        for command in ("reconnect", "connect", "join"):
            with self.subTest(command=command):
                (self.root / "calls").unlink(missing_ok=True)
                self.legacy_store(); daemon = self.hotspot_on()
                if command == "connect":
                    result = self.connect("HomeNet")
                else:
                    result = self.run_wifi(*([command] if command == "reconnect" else [command, "Old Net"]))
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(self.order()[:2], ["flip-hotspot", "wpa_supplicant"])
                self.assertEqual(daemon.wait(timeout=5), -signal.SIGTERM)
                stop = self.calls("flip-hotspot")[0]
                self.assertEqual((stop["argv"], stop["stdin"]), (["stop"], "/dev/null"))   # never the password
                self.stop_watchers(); self.stop_clients()

    def test_up_turns_the_hotspot_off_before_the_radio_is_touched(self):
        self.hotspot_on()
        self.run_wifi("up")                                      # no radio on the host: it fails after the stop
        self.assertEqual(self.calls()[0]["name"], "flip-hotspot")

    def test_a_starting_hotspot_counts_as_on(self):
        self.legacy_store()
        with open(self.hotspot / "start.lock", "a") as lock:     # a start in progress holds it (no pid file yet)
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = self.run_wifi("scan")
        self.assertEqual(result.returncode, 1)
        self.assertIn("the hotspot is using Wi-Fi", result.stdout.decode())
        self.assertEqual(self.calls("iw"), [])
        self.assertEqual(self.run_wifi("reconnect").returncode, 0)          # released: nothing to stop
        self.assertEqual(self.calls("flip-hotspot"), [])

    def test_no_hotspot_nothing_asked(self):
        self.legacy_store()
        (self.hotspot / "supervisor.pid").write_text("%d\n" % os.getpid())  # a stale pid of someone else
        self.assertEqual(self.run_wifi("reconnect").returncode, 0)
        self.assertEqual(self.calls("flip-hotspot"), [])

    def test_a_scan_never_takes_the_radio_from_the_hotspot(self):
        daemon = self.hotspot_on()
        result = self.run_wifi("scan")
        self.assertEqual(result.returncode, 1)
        self.assertEqual((self.calls("iw"), self.calls("flip-hotspot")), ([], []))
        self.assertIsNone(daemon.poll())

    def test_the_hotspots_own_calls_go_through_and_keep_the_saved_choice(self):
        self.legacy_store()
        self.assertEqual(self.run_wifi("reconnect").returncode, 0)
        self.assertTrue((self.root / "flip/autostart-wifi").exists())
        daemon = self.hotspot_on()
        self.env["FLIP_HOTSPOT_INTERNAL"] = "1"
        self.assertEqual(self.run_wifi("down").returncode, 0)                # the hotspot takes the radio
        self.assertTrue((self.root / "flip/autostart-wifi").exists())         # Wi-Fi comes back after it, or at boot
        self.assertEqual(self.run_wifi("reconnect").returncode, 0)           # the hotspot gives it back
        self.assertEqual(self.calls("flip-hotspot"), [])
        self.assertIsNone(daemon.poll())
        del self.env["FLIP_HOTSPOT_INTERNAL"]
        self.assertEqual(self.run_wifi("down").returncode, 0)                # the user's own off is saved
        self.assertFalse((self.root / "flip/autostart-wifi").exists())

    def test_a_hotspot_that_does_not_stop_keeps_wifi_off(self):
        self.legacy_store(); daemon = self.hotspot_on(); (self.root / "hotspot-stuck").touch()
        result = self.run_wifi("reconnect")
        self.assertEqual(result.returncode, 1)
        self.assertIn("the hotspot could not be turned off", result.stdout.decode())
        self.assertEqual(self.calls("wpa_supplicant"), [])
        self.assertIsNone(daemon.poll())

    def test_a_hotspot_that_is_off_but_still_owes_its_context_frees_the_radio(self):
        self.legacy_store(); daemon = self.hotspot_on(); (self.root / "hotspot-owes").touch()
        self.assertEqual(self.run_wifi("reconnect").returncode, 0)
        self.assertEqual(daemon.wait(timeout=5), -signal.SIGTERM)
        self.assertEqual(self.order()[:2], ["flip-hotspot", "wpa_supplicant"])
        self.stop_watchers(); self.stop_clients()


class SettingsFacts(unittest.TestCase):
    """flip-settings-info: Wi-Fi reported off and hotspot_on 1 only while a supervisor holds its lock."""
    SCRIPT = base.ROOT / "build/rootfs-overlay/usr/local/sbin/flip-settings-info"

    def facts(self, run, **more):
        done = subprocess.run([sys.executable, "-I", str(self.SCRIPT)], env=dict(os.environ, FLIP_HOTSPOT_RUN=str(run), **more),
                              capture_output=True, text=True, timeout=30, check=True)
        return dict(line.split("\t", 1) for line in done.stdout.splitlines())

    def test_what_the_phone_is_and_runs(self):
        """About phone's facts, read under a stand-in root: the model and stock build from the vendor properties, the
        system, the up time as stock writes it, the Wi-Fi address; and empty, never a guess, when a source is absent."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, text in (("run/android-props", "ro.product.model=4058G\nro.build.version.incremental=UPEJ\nother=x=y\n"),
                               ("etc/debian_version", "13.7\n"), ("usr/local/share/flip/release", "v1.2.0\n"), ("proc/uptime", "363723.51 1000.00\n"),
                               ("sys/class/net/wlan0/address", "02:00:00:aa:bb:cc\n")):
                (root / name).parent.mkdir(parents=True, exist_ok=True); (root / name).write_text(text)
            facts = self.facts(tmp, FLIP_FACTS_ROOT=tmp)
            self.assertEqual([facts[key] for key in ("model", "firmware", "os_version", "release", "uptime", "wifi_mac")],
                             ["4058G", "UPEJ", "Debian 13.7", "v1.2.0", "101:02:03", "02:00:00:aa:bb:cc"])
            self.assertEqual(facts["kernel"], os.uname().release)
            self.assertIn("bt_address", facts)
            (root / "sys/class/net/wlan0/address").write_text("not an address\n")
            (root / "proc/uptime").write_text("soon\n"); (root / "run/android-props").unlink(); (root / "etc/debian_version").unlink()
            (root / "usr/local/share/flip/release").unlink()
            facts = self.facts(tmp, FLIP_FACTS_ROOT=tmp)
            self.assertEqual([facts[key] for key in ("model", "firmware", "os_version", "release", "uptime", "wifi_mac")], [""] * 6)

    def test_only_a_supervisor_counts_as_a_hotspot(self):
        import tempfile
        with tempfile.TemporaryDirectory() as run:
            self.assertEqual(self.facts(run)["hotspot_on"], "0")                 # nothing there
            lock = Path(run) / "supervisor.lock"
            with open(lock, "a") as reader:                                      # another reader testing it
                fcntl.flock(reader, fcntl.LOCK_SH)
                self.assertEqual(self.facts(run)["hotspot_on"], "0")
            with open(lock, "a") as supervisor:
                fcntl.flock(supervisor, fcntl.LOCK_EX)
                facts = self.facts(run)
            self.assertEqual((facts["hotspot_on"], facts["wifi_enabled"]), ("1", "0"))


if __name__ == "__main__":
    unittest.main()

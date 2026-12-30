#!/usr/bin/python3 -B
"""flip-flight end to end: the real script, the real radio adapter (host build, fake RIL) behind a stand-in for
`flip-modem at`, and Wi-Fi/Bluetooth stand-ins that use the real radio-preference library.

    python3 -I -B tools/platform/flight-mode/test_flight_coordinator.py   (FLIP_FLIGHT_TREE=PATH for another tree)"""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import flight_fixture  # noqa: E402

TREE = flight_fixture.tree()
SCRIPT = TREE / "build/rootfs-overlay/usr/local/sbin/flip-flight"
PREFERENCE = TREE / "build/rootfs-overlay/usr/local/lib/flip/radio-preference"
ECC = "+15550100779"

MODEM = r'''#!/usr/bin/python3 -I
import json, os, socket, sys
from pathlib import Path
root = Path(os.environ["FLIGHT_TEST_ROOT"])
with (root / "calls").open("a") as f: f.write(json.dumps(["flip-modem", *sys.argv[1:]]) + "\n")
path = os.environ["FLIGHT_TEST_SOCKET"]
if (root / "legacy").exists():                       # the bootstrap frontend answers raw AT only
    print("OK" if sys.argv[2].startswith("AT+EFUN=") else "ERROR"); sys.exit(0)
try:
    s = socket.socket(socket.AF_UNIX); s.settimeout(20); s.connect(path)
except OSError:
    print("flip-modem: ERROR: radio backend unavailable (run flip-modem up)"); sys.exit(1)
s.sendall(sys.argv[2].encode() + b"\n"); s.shutdown(socket.SHUT_WR); reply = b""
while chunk := s.recv(4096): reply += chunk
sys.stdout.write(reply.decode())
'''
# Wi-Fi and Bluetooth stand-ins: the real preference library, the radio as a directory, faults by file.
RADIO = r'''#!/bin/sh
name=${0##*/}; short=${name#flip-}; [ "$short" = bt ] && sys="$FLIGHT_TEST_ROOT/sys/class/bluetooth/hci0" || sys="$FLIGHT_TEST_ROOT/sys/class/net/wlan0"
echo "[\"$name\", \"$1\"]" >> "$FLIGHT_TEST_ROOT/calls"
. "$FLIP_RADIO_PREFERENCE"
[ ! -e "$FLIGHT_TEST_ROOT/hang-$short-$1" ] || { touch "$FLIGHT_TEST_ROOT/hanging"; sleep 30; }
fault() { [ ! -e "$FLIGHT_TEST_ROOT/fail-$short-$1" ] || exit 1; }
on() { fault "$1"; mkdir -p "$sys"; echo 1 > "$sys/flags"; }
off() { fault "$1"; rm -rf "$sys"; }
case $1 in
up) on up; pref_on "$short" ;;
down) pref_off "$short"; off down ;;
pause) pref_pause "$short"; off pause ;;
resume) if pref_wanted "$short"; then pref_on "$short"; on resume; fi ;;
esac
'''
# The hotspot's CLI stand-in: stop ends the supervisor (a process named flip-hotspotd) and its context.
HOTSPOT = r'''#!/bin/sh
echo "[\"flip-hotspot\", \"$1\"]" >> "$FLIGHT_TEST_ROOT/calls"
[ ! -e "$FLIGHT_TEST_ROOT/fail-hotspot" ] || exit 1
kill "$(cat "$FLIP_HOTSPOT_RUN/supervisor.pid")" && rm -f "$FLIP_HOTSPOT_RUN/supervisor.pid" "$FLIGHT_TEST_ROOT/run/flip-data-dun.json"
'''
DATA = r'''#!/bin/sh
echo "[\"flip-data\", \"$1\", \"$2\"]" >> "$FLIGHT_TEST_ROOT/calls"
[ ! -e "$FLIGHT_TEST_ROOT/fail-data" ] || exit 1
rm -f "$FLIGHT_TEST_ROOT/run/flip-data-$2.json"
'''


class Coordinator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flight-coord-")
        cls.binary = Path(cls.build.name) / "flip-rild"
        flight_fixture.build_rild(TREE, cls.binary)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flight-coord-run-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for directory in ("bin", "etc", "run", "locks", "hotspot", "sys/class/net", "sys/class/bluetooth"):
            (self.root / directory).mkdir(parents=True)
        for name, text in (("flip-modem", MODEM), ("flip-wifi", RADIO), ("flip-bt", RADIO), ("flip-data", DATA),
                           ("flip-hotspot", HOTSPOT)):
            (self.root / "bin" / name).write_text(text); (self.root / "bin" / name).chmod(0o755)
        self.socket = self.root / "radio.sock"
        self.etc = self.root / "etc"
        self.env = dict(os.environ, PATH="%s:%s" % (self.root / "bin", os.environ["PATH"]), FLIGHT_TEST_ROOT=str(self.root),
                        FLIGHT_TEST_SOCKET=str(self.socket), FLIP_RADIO_PREFERENCE=str(PREFERENCE), FLIP_ETC=str(self.etc),
                        FLIP_LOCK_DIR=str(self.root / "locks"), FLIP_FLIGHT_LOG=str(self.root / "flight.log"),
                        FLIP_FLIGHT_SYS=str(self.root / "sys"), FLIP_FLIGHT_DATA_RUN=str(self.root / "run"),
                        FLIP_FLIGHT_MODEM_STATUS=str(self.socket) + ".status", FLIP_FLIGHT_PROC="/proc",
                        FLIP_HOTSPOT_RUN=str(self.root / "hotspot"))
        self.adapter = None
        self.addCleanup(self.stop_adapter)
        self.start_adapter()

    # ------------------------------------------------------------------ helpers
    def start_adapter(self, **environment):
        self.stop_adapter()
        env = dict(self.env, FLIP_MODEM_SOCK=str(self.socket), FLIP_TEST_FLIGHT_FILE=str(self.etc / "flight_mode"),
                   FLIP_SMS_INBOX=str(self.root / "inbox"), FLIP_RADIO_SHUTDOWN_MARKER=str(self.root / "down"),
                   FLIP_TEST_ECCLIST=ECC, ASAN_OPTIONS="detect_leaks=0", FLIP_TEST_BOOT_SEQUENCE="immediate", **environment)
        self.adapter = subprocess.Popen([str(self.binary)], env=env)
        deadline = time.monotonic() + 10
        while True:
            self.assertIsNone(self.adapter.poll())
            self.assertLess(time.monotonic(), deadline)
            try:
                with socket.socket(socket.AF_UNIX) as probe:
                    probe.connect(str(self.socket)); return
            except (FileNotFoundError, ConnectionRefusedError):
                time.sleep(.01)

    def stop_adapter(self):
        if self.adapter and self.adapter.poll() is None:
            self.adapter.terminate(); self.adapter.wait(timeout=10)
        self.adapter = None
        self.socket.unlink(missing_ok=True)

    def ask(self, command):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(10); s.connect(str(self.socket)); s.sendall(command.encode() + b"\n"); s.shutdown(socket.SHUT_WR)
            reply = b""
            while chunk := s.recv(4096):
                reply += chunk
            return reply.decode()

    def flight(self, *args, wait=True, **environment):
        command = [str(SCRIPT), *args]
        if not wait:
            return subprocess.Popen(command, env=dict(self.env, **environment), start_new_session=True)
        return subprocess.run(command, env=dict(self.env, **environment), capture_output=True, text=True, timeout=60)

    def calls(self):
        path = self.root / "calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def radio_events(self):
        path = Path(str(self.socket) + ".events")
        return [line.split(" ", 1)[1] for line in path.read_text().splitlines()] if path.exists() else []

    def saved(self):
        return (self.etc / "flight_mode").read_text()

    def prefs(self):
        return sorted(p.name for p in self.etc.iterdir() if p.name.startswith(("autostart-", "airplane-resume-")))

    def radios(self):
        return ((self.root / "sys/class/net/wlan0").exists(), (self.root / "sys/class/bluetooth/hci0").exists())

    def turn_on(self, short):
        subprocess.run([str(self.root / "bin" / ("flip-" + short)), "up"], env=self.env, check=True)

    def turn_off(self, short):
        subprocess.run([str(self.root / "bin" / ("flip-" + short)), "down"], env=self.env, check=True)

    def status(self):
        return self.flight("status").stdout.strip()

    # ------------------------------------------------------------------ preferences alone
    def test_wifi_and_bluetooth_preferences_without_airplane_mode(self):
        self.turn_on("wifi"); self.turn_off("bt")
        self.assertEqual(self.prefs(), ["autostart-wifi"])
        self.assertEqual(self.radios(), (True, False))

    # ------------------------------------------------------------------ on / off
    def test_on_releases_data_then_rf_then_pauses_wifi_and_bluetooth(self):
        self.turn_on("wifi")
        (self.root / "run/flip-data-mms.json").write_text("{}")
        (self.root / "calls").unlink()
        result = self.flight("on")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.saved(), "1\n")
        order = [c[0] if c[0] != "flip-modem" else c[2] for c in self.calls()]
        self.assertEqual(order, ["AT+FLIPRADIO?", "flip-data", "AT+FLIPRADIO=0", "flip-wifi", "flip-bt"])
        self.assertEqual(self.prefs(), ["airplane-resume-wifi"])     # stock wifi_on 3: back on when airplane mode ends
        self.assertEqual(self.radios(), (False, False))
        self.assertEqual(self.status(), "airplane=1 cellular=off wifi=off bluetooth=off")
        self.assertEqual(self.ask("ATD5550100123;"), "ERROR airplane mode\n")

    def hotspot_on(self):
        """A running hotspot as flip-wifi and flip-flight see it: a live flip-hotspotd named in supervisor.pid."""
        supervisor = self.root / "bin/flip-hotspotd"                               # a script: its comm is its name
        supervisor.write_text("#!/bin/sh\nwhile :; do sleep 1; done\n"); supervisor.chmod(0o755)
        daemon = subprocess.Popen([str(supervisor)], start_new_session=True)
        self.addCleanup(lambda: (os.killpg(daemon.pid, signal.SIGKILL) if daemon.poll() is None else None, daemon.wait()))
        (self.root / "hotspot/supervisor.pid").write_text("%d\n" % daemon.pid)
        (self.root / "run/flip-data-dun.json").write_text("{}")
        return daemon

    def test_on_turns_the_hotspot_off_before_data_and_rf(self):
        daemon = self.hotspot_on()
        result = self.flight("on")
        self.assertEqual(result.returncode, 0, result.stderr)
        order = [c[0] if c[0] != "flip-modem" else c[2] for c in self.calls()]
        self.assertEqual(order, ["AT+FLIPRADIO?", "flip-hotspot", "AT+FLIPRADIO=0", "flip-wifi", "flip-bt"])
        self.assertEqual(daemon.wait(timeout=5), -signal.SIGTERM)
        self.assertEqual(self.flight("off").returncode, 0)
        self.assertNotIn(["flip-hotspot", "start"], self.calls())                 # not restored afterwards (stock)

    def test_a_hotspot_that_does_not_stop_is_reported_and_airplane_mode_still_applies(self):
        self.hotspot_on(); (self.root / "fail-hotspot").touch()
        result = self.flight("on")
        self.assertEqual(result.returncode, 1)
        self.assertIn("hotspot not turned off", (self.root / "flight.log").read_text())
        self.assertIn(["flip-data", "down", "dun"], self.calls())                  # its context released anyway
        self.assertEqual(self.status(), "airplane=1 cellular=off wifi=off bluetooth=off")

    def test_refused_airplane_mode_leaves_the_hotspot_on(self):
        daemon = self.hotspot_on()
        self.assertEqual(self.ask(f"AT+FLIPECCDIAL={ECC}"), "OK\n")
        self.assertEqual(self.flight("on").returncode, 3)                          # an emergency call: nothing changes
        self.assertNotIn(["flip-hotspot", "stop"], self.calls())
        self.assertIsNone(daemon.poll())

    def test_off_restores_cellular_and_exactly_the_radios_that_were_on(self):
        self.turn_on("wifi")
        self.assertEqual(self.flight("on").returncode, 0)
        self.assertEqual(self.flight("off").returncode, 0)
        self.assertEqual(self.saved(), "0\n")
        self.assertEqual(self.prefs(), ["autostart-wifi"])
        self.assertEqual(self.radios(), (True, False))
        self.assertEqual(self.status(), "airplane=0 cellular=on wifi=on bluetooth=off")
        self.assertEqual(self.ask("ATD5550100123;"), "test response\nOK\n")

    def test_radios_turned_on_during_airplane_mode_stay_on_after_it(self):
        # Design acceptance: Wi-Fi on and Bluetooth off before; Bluetooth turned on in airplane mode -> both on after.
        self.turn_on("wifi")
        self.assertEqual(self.flight("on").returncode, 0)
        self.turn_on("bt")
        self.assertEqual(self.prefs(), ["airplane-resume-wifi", "autostart-bt"])
        self.assertEqual(self.flight("off").returncode, 0)
        self.assertEqual(self.prefs(), ["autostart-bt", "autostart-wifi"])
        self.assertEqual(self.radios(), (True, True))

    def test_a_radio_turned_on_then_off_during_airplane_mode_stays_off_after_it(self):
        # Stock WifiSettingsStore: on before (3) -> on in airplane mode (2) -> off (0) -> stays off.
        self.turn_on("wifi"); self.turn_on("bt")
        self.assertEqual(self.flight("on").returncode, 0)
        self.turn_on("wifi"); self.turn_off("wifi"); self.turn_off("bt")
        self.assertEqual(self.prefs(), [])
        self.assertEqual(self.flight("off").returncode, 0)
        self.assertEqual(self.radios(), (False, False))
        self.assertEqual(self.prefs(), [])

    def test_saved_command_and_status_without_adapter(self):
        self.assertEqual(self.flight("saved").stdout, "0\n")
        (self.etc / "flight_mode").write_text(" 1 \n")
        self.assertEqual(self.flight("saved").stdout, "1\n")
        self.stop_adapter()
        self.assertEqual(self.status(), "airplane=1 cellular=unavailable wifi=off bluetooth=off")

    def test_status_counts_a_blocked_controller_as_off_and_a_missing_file_says_nothing(self):
        self.turn_on("bt")                     # the Vortex V3 keeps hci0 and blocks it with rfkill instead
        rfkill = self.root / "sys/class/bluetooth/hci0/rfkill3"
        rfkill.mkdir()
        (rfkill / "soft").write_text("1\n")
        result = self.flight("status")
        self.assertTrue(result.stdout.strip().endswith("bluetooth=off"), result.stdout)
        self.assertEqual(result.stderr, "")    # no saved choice yet: not an error
        (rfkill / "soft").write_text("0\n")
        self.assertTrue(self.status().endswith("bluetooth=on"))

    def test_without_an_adapter_the_phones_own_modem_service_switches_the_radio(self):
        # the Vortex V3: ModemManager, through vortex-modem; its flip-modem (the call helpers' path to the plugin) is
        # there too and is not asked to switch the radio (it once was: airplane mode left the cellular radio on)
        own = self.root / "bin/vortex-modem"
        own.write_text("""#!/bin/sh
cd "$FLIGHT_TEST_ROOT"; [ $# = 1 ] || echo "[\\"vortex-modem\\", \\"$1\\", \\"$2\\"]" >> calls
[ ! -e own-exit ] || exit "$(cat own-exit)"
[ $# = 1 ] && cat own-state || echo "$2" > own-state
"""); own.chmod(0o755)
        self.turn_on("wifi")
        self.assertEqual(self.flight("on").returncode, 0)
        self.assertEqual(self.status(), "airplane=1 cellular=off wifi=off bluetooth=off")
        self.assertEqual(self.flight("off").returncode, 0)
        self.assertEqual(self.status(), "airplane=0 cellular=on wifi=on bluetooth=off")
        self.assertEqual([c for c in self.calls() if c[0] == "vortex-modem"],
                         [["vortex-modem", "radio", "off"], ["vortex-modem", "radio", "on"]])
        self.assertEqual([c for c in self.calls() if c[0] == "flip-modem" and "AT+FLIPRADIO=" in " ".join(c)], [])
        for code, result, cellular in ((1, 1, "failed"), (3, 0, "unavailable")):
            (self.root / "own-exit").write_text(str(code))
            self.assertEqual(self.flight("on").returncode, result)
            self.assertIn("airplane=1 cellular=%s result=%d" % (cellular, result), (self.root / "flight.log").read_text())
            self.assertEqual(self.status(), "airplane=1 cellular=unavailable wifi=off bluetooth=off")

    # ------------------------------------------------------------------ refusals
    def test_refused_during_an_emergency_call_changes_nothing(self):
        self.turn_on("wifi")
        (self.root / "run/flip-data-default.json").write_text("{}")
        self.assertEqual(self.ask(f"AT+FLIPECCDIAL={ECC}"), "OK\n")
        (self.root / "calls").unlink()
        result = self.flight("on")
        self.assertEqual(result.returncode, 3)
        self.assertEqual(self.saved(), "0\n")                         # put back, as stock PhoneGlobals does
        self.assertEqual([c for c in self.calls() if c[0] != "flip-modem"], [])
        self.assertEqual(self.prefs(), ["autostart-wifi"])
        self.assertEqual(self.radios(), (True, False))

    def test_callback_mode_refuses_unless_it_is_to_be_left(self):
        self.ask("AT+TESTECBM=1")
        result = self.flight("on")
        self.assertEqual(result.returncode, 4)
        self.assertEqual(self.saved(), "0\n")
        self.assertNotIn("TEST callback mode exit request", self.radio_events())
        self.assertEqual(self.flight("on", "--leave-callback-mode").returncode, 0)
        self.assertIn("TEST callback mode exit request", self.radio_events())
        self.assertEqual(self.saved(), "1\n")
        self.assertEqual(self.flight("on", "--bogus").returncode, 2)

    # ------------------------------------------------------------------ faults in every step
    def test_faults_on_the_way_in_leave_the_others_done_and_the_state_truthful(self):
        for fault, expected in (("fail-data", 0), ("fail-wifi-pause", 1), ("fail-bt-pause", 1)):
            with self.subTest(fault=fault):
                self.flight("off"); self.turn_on("wifi"); self.turn_on("bt")
                (self.root / "run/flip-data-mms.json").write_text("{}")
                (self.root / fault).touch()
                self.assertEqual(self.flight("on").returncode, expected)
                (self.root / fault).unlink()
                self.assertEqual(self.saved(), "1\n")
                wifi, bt = self.radios()
                self.assertEqual((wifi, bt), (fault == "fail-wifi-pause", fault == "fail-bt-pause"))
                self.assertIn("cellular=off", self.status())
                self.assertEqual(self.flight("apply").returncode, 0)    # a retry finishes the job
                self.assertEqual(self.radios(), (False, False))

    def test_rf_fault_on_the_way_in_keeps_ordinary_requests_refused(self):
        self.start_adapter(FLIP_TEST_RADIO_POWER="error")
        self.turn_on("bt")
        self.assertEqual(self.flight("on").returncode, 1)
        self.assertEqual(self.saved(), "1\n")
        self.assertEqual(self.status(), "airplane=1 cellular=on wifi=off bluetooth=off")   # truthful: RF still on
        self.assertEqual(self.ask("ATD5550100123;"), "ERROR airplane mode\n")

    def test_faults_on_the_way_out_restore_what_they_can(self):
        mode = self.root / "rf-mode"
        self.start_adapter(FLIP_TEST_RADIO_POWER_FILE=str(mode))
        for fault in ("rf", "fail-wifi-resume", "fail-bt-resume"):
            with self.subTest(fault=fault):
                self.turn_on("wifi"); self.turn_on("bt")
                self.assertEqual(self.flight("on").returncode, 0)
                if fault == "rf":
                    mode.write_text("on-error\n")
                else:
                    (self.root / fault).touch()
                self.assertEqual(self.flight("off").returncode, 1)
                self.assertEqual(self.saved(), "0\n")
                self.assertEqual(self.radios(), (fault != "fail-wifi-resume", fault != "fail-bt-resume"))
                if fault == "rf":
                    self.assertIn("cellular=off", self.status())
                    self.assertEqual(self.ask("ATD5550100123;"), "ERROR airplane mode\n")   # fenced until RF is on
                    mode.write_text("\n")
                else:
                    (self.root / fault).unlink()
                self.assertEqual(self.flight("apply").returncode, 0)
                self.assertEqual(self.status(), "airplane=0 cellular=on wifi=on bluetooth=on")

    def test_backend_unavailable_saves_the_choice_and_the_next_start_honours_it(self):
        self.stop_adapter()
        self.turn_on("wifi")
        self.assertEqual(self.flight("on").returncode, 0)
        self.assertIn("cellular=unavailable", (self.root / "flight.log").read_text())
        self.assertEqual(self.radios(), (False, False))
        Path(str(self.socket) + ".events").unlink()                     # only what the next start does
        self.start_adapter()
        self.assertIn("TEST radio power args 0,0,0", self.radio_events())
        self.assertNotIn("TEST radio power args 1,0,0", self.radio_events())
        self.assertEqual(self.ask("AT+FLIPRADIO?"), "+FLIPRADIO: 0,1,0\nOK\n")

    def test_legacy_frontend_gets_the_stock_power_command(self):
        (self.root / "legacy").touch()
        status = Path(str(self.socket) + ".status")
        self.stop_adapter()
        holder = subprocess.Popen(["sleep", "30"]); self.addCleanup(holder.kill)
        procs = self.root / "proc" / str(holder.pid); procs.mkdir(parents=True)
        (procs / "comm").write_text("flip-modemd\n")
        status.write_text("%d 1 1 7 17 3\n" % holder.pid)
        self.assertEqual(self.flight("on", FLIP_FLIGHT_PROC=str(self.root / "proc")).returncode, 0)
        self.assertIn(["flip-modem", "at", "AT+EFUN=0"], self.calls())
        self.assertEqual(self.flight("off", FLIP_FLIGHT_PROC=str(self.root / "proc")).returncode, 0)
        self.assertIn(["flip-modem", "at", "AT+EFUN=1"], self.calls())

    # ------------------------------------------------------------------ interruption, rapid changes, lock
    def test_interrupted_on_and_off_are_finished_by_the_next_apply(self):
        for direction, hang in (("on", "hang-wifi-pause"), ("off", "hang-wifi-resume")):
            with self.subTest(direction=direction):
                if direction == "on":
                    self.turn_on("wifi"); self.turn_on("bt")
                (self.root / hang).touch()
                running = self.flight(direction, wait=False)
                deadline = time.monotonic() + 10
                while not (self.root / "hanging").exists():
                    self.assertLess(time.monotonic(), deadline); time.sleep(.02)
                os.killpg(running.pid, signal.SIGKILL); running.wait()      # power cut / killed mid-way
                (self.root / hang).unlink(); (self.root / "hanging").unlink()
                self.assertEqual(self.saved(), "1\n" if direction == "on" else "0\n")   # the choice is saved first
                self.assertEqual(self.flight("apply").returncode, 0)
                expected = "airplane=1 cellular=off wifi=off bluetooth=off" if direction == "on" else \
                           "airplane=0 cellular=on wifi=on bluetooth=on"
                self.assertEqual(self.status(), expected)
                self.assertEqual(self.prefs(), ["airplane-resume-bt", "airplane-resume-wifi"] if direction == "on" else
                                 ["autostart-bt", "autostart-wifi"])

    def test_pause_cut_between_its_two_writes_still_counts_as_paused(self):
        self.turn_on("wifi")
        (self.etc / "airplane-resume-wifi").touch()                  # marker written, autostart not yet removed
        (self.etc / "flight_mode").write_text("1\n")
        self.assertEqual(self.flight("apply").returncode, 0)
        self.assertEqual(self.prefs(), ["airplane-resume-wifi"])
        self.assertEqual(self.flight("off").returncode, 0)
        self.assertEqual(self.prefs(), ["autostart-wifi"])

    def test_rapid_changes_converge_on_the_last_saved_choice(self):
        self.turn_on("wifi"); self.turn_on("bt")
        runs = []
        for i in range(8):
            runs.append(self.flight("on" if i % 2 == 0 else "off", wait=False))
            time.sleep(.03)
        for run in runs:
            self.assertEqual(run.wait(timeout=120), 0)
        last = self.saved()
        self.assertEqual(self.flight("apply").returncode, 0)            # nothing left to do: already there
        expected = "airplane=1 cellular=off wifi=off bluetooth=off" if last == "1\n" else \
                   "airplane=0 cellular=on wifi=on bluetooth=on"
        self.assertEqual(self.status(), expected)

    def test_busy_lock_is_bounded(self):
        import fcntl
        with open(self.root / "locks/flip-flight.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            started = time.monotonic()
            self.assertEqual(self.flight("apply", FLIP_FLIGHT_WAIT="1").returncode, 75)
            self.assertLess(time.monotonic() - started, 5)

    # ------------------------------------------------------------------ helpers that power RF themselves
    def test_ims_reattach_cannot_turn_rf_on_in_airplane_mode(self):
        # flip-ims enable with re-attach (EFUN 0 then 1) on an unregistered radio: the restore paths that run on a
        # ready SIM use FLIP_IMS_REATTACH=0, but any raw power-on is refused by the adapter while it is on.
        ims = TREE / "build/rootfs-overlay/usr/local/sbin/flip-ims"
        env = dict(self.env, FLIP_IMS_REATTACH="1", FLIP_ANDROID_PROPS=str(self.root / "props"),
                   FLIP_IMS_STATE=str(self.root / "ims"), FLIP_IMS_LOG=str(self.root / "ims.log"))
        self.assertEqual(self.flight("on").returncode, 0)
        subprocess.run(["sh", str(ims), "enable"], env=env, capture_output=True, timeout=30)
        sent = [c[2] for c in self.calls() if c[0] == "flip-modem" and c[2].startswith("AT+EFUN")]
        self.assertEqual(sent, ["AT+EFUN=0", "AT+EFUN=1"])
        self.assertEqual(self.ask("AT+FLIPRADIO?"), "+FLIPRADIO: 0,1,0\nOK\n")
        self.assertNotIn("TEST radio power args 1,0,0", self.radio_events()[-20:])

    # ------------------------------------------------------------------ emergency exit
    def test_emergency_call_ends_airplane_mode_and_the_requested_apply_restores_the_rest(self):
        self.turn_on("wifi"); self.turn_on("bt")
        self.assertEqual(self.flight("on").returncode, 0)
        self.assertEqual(self.ask(f"AT+FLIPECCDIAL={ECC}"), "OK\n")      # the adapter, never flip-flight, leaves it
        self.assertEqual(self.saved(), "0\n")
        self.assertIn("+FLIPRADIO: airplane mode restore requested", self.radio_events())
        self.assertEqual(self.flight("apply").returncode, 0)             # what the adapter starts after the dial
        self.assertEqual(self.radios(), (True, True))
        self.assertEqual(self.prefs(), ["autostart-bt", "autostart-wifi"])


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/python3 -I
"""flip-hotspot and flip-wifi of the Vortex V3, the real programs as processes, against a made-up NetworkManager
(nmcli), driver (/dev/wmtWifi as a pipe), wpa_supplicant (its control socket) and systemd (one unit: start waits for
READY, the teardown runs however serve ended). Not covered: the real ones; docs/platform/vortex-v3/SHARING.md says
what that leaves."""
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
OVERLAY = HERE.parent / "rootfs/overlay"
SBIN = OVERLAY / "usr/local/sbin"
MAC, OTHER = "02:00:00:00:00:01", "02:00:00:00:00:02"

NMCLI = r'''#!/usr/bin/python3 -I
import os, sys, json, time
root = os.environ["T"]
args = sys.argv[1:]
with open(root + "/calls", "a") as calls: calls.write("nmcli " + " ".join(args) + "\n")
def there(name): return os.path.exists(root + "/" + name)
line = " ".join(args)
if there("nm-dead"): sys.exit(1)
if line == "radio wifi": print("disabled" if there("wifi-off") else "enabled")
elif line == "radio wifi on": os.path.exists(root + "/wifi-off") and os.unlink(root + "/wifi-off")
elif line == "radio wifi off": open(root + "/wifi-off", "w").close()
elif line.endswith("DEVICE,STATE device"):
    print("wlan0:disconnected")
    if there("net/ap0"): print("ap0:disconnected")
elif "connection up" in line:
    if there("slow-up"): time.sleep(60)
    if there("no-up"): sys.exit(4)
    open(root + "/active", "w").close()
elif "connection delete" in line: os.path.exists(root + "/active") and os.unlink(root + "/active")
elif "GENERAL.STATE" in line and there("active"): print("activated")
'''
SYSTEMCTL = r'''#!/usr/bin/python3 -I
"""One unit, as systemd runs flip-hotspot.service."""
import os, signal, socket, subprocess, sys, time
root = os.environ["T"]
program, pid, busy = root + "/bin/flip-hotspot", root + "/unit.pid", root + "/unit.busy"
def wait_end():
    while os.path.exists(busy): time.sleep(0.02)
if sys.argv[1] == "stop":
    try: os.kill(int(open(pid).read()), signal.SIGTERM)
    except (OSError, ValueError): pass
    wait_end(); sys.exit(0)
wait_end()
open(busy, "w").close()
address = root + "/notify"
if os.path.exists(address): os.unlink(address)
ready = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM); ready.bind(address); ready.settimeout(0.05)
if os.fork() == 0:
    os.setsid()
    child = subprocess.Popen([program, "serve"], env=dict(os.environ, NOTIFY_SOCKET=address), stdin=subprocess.DEVNULL)
    open(pid, "w").write(str(child.pid))
    child.wait(); os.unlink(pid)
    subprocess.run([program, "teardown"]); os.unlink(busy); os._exit(0)
while True:
    try: sys.exit(0 if ready.recv(64) == b"READY=1" else 1)
    except TimeoutError:
        if not os.path.exists(busy): sys.exit(1)
'''
PROGRAM = r'''#!/usr/bin/python3 -I
"""NAME with the machine's paths and times replaced: its own code otherwise."""
import importlib.machinery, importlib.util, json, os, sys
root = os.environ["T"]
sys.path.insert(0, "REPO/tools/platform/hotspot")
loader = importlib.machinery.SourceFileLoader("program", "SBIN/NAME")
program = importlib.util.module_from_spec(importlib.util.spec_from_loader("program", loader))
loader.exec_module(program)
import vortex_nm
vortex_nm.RUNTIME, vortex_nm.WIFI_LOCK = root + "/nm", root + "/wifi.lock"
program.RUNTIME = root + "/nm"
if "NAME" == "flip-hotspot":
    program.WMT, program.NET, program.ROUTES = root + "/wmt", root + "/net/", root + "/routes"
    program.CONTROL, program.LEASES = root + "/control", root + "/leases"
    for name, value in json.load(open(root + "/times")).items(): setattr(program, name, value)
    program.System.modem = lambda self: {"sim": 0 if os.path.exists(root + "/no-sim") else 1}
    program.shared.LinuxSystem.wifi_station = lambda self: {"on": True, "neighbours": [(1, -40.0), (6, -40.0)]}
else:
    program.HOTSPOT_OWNER = "REPO/build/rootfs-overlay/usr/local/lib/flip/hotspot-owner"
    program.preference = lambda verb: True
sys.exit(program.main(sys.argv[1:]))
'''


class Phone(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.built = tempfile.TemporaryDirectory()
        cls.library = cls.built.name + "/libflip-atomic.so"
        subprocess.run(["cc", "-shared", "-fPIC", "-O1", "-o", cls.library, REPO / "tools/platform/atomic-file/flip_atomic.c"], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.built.cleanup()

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = root = Path(self.folder.name)
        for name in ("bin", "nm", "net/wlan0", "etc", "device"):
            (root / name).mkdir(parents=True)
        programs = {name: PROGRAM.replace("NAME", name).replace("REPO", str(REPO)).replace("SBIN", str(SBIN))
                    for name in ("flip-hotspot", "flip-wifi")}
        for name, text in {"nmcli": NMCLI, "systemctl": SYSTEMCTL, **programs}.items():
            (root / "bin" / name).write_text(text)
            (root / "bin" / name).chmod(0o755)
        (root / "calls").touch()
        (root / "times").write_text("{}")
        self.route("wwan0-1")
        self.env = dict(os.environ, T=str(root), PATH="%s:%s" % (root / "bin", os.environ["PATH"]), LC_ALL="C",
                        FLIP_HOTSPOT_RUN=str(root / "run"), FLIP_HOTSPOT_ETC=str(root / "etc"),
                        FLIP_DEVICE_DIR=str(root / "device"), FLIP_ATOMIC_LIBRARY=self.library)
        self.modes, self.peer, self.stations, self.refuse = [], None, [], False
        os.mkfifo(root / "wmt")
        self.ending = False
        threading.Thread(target=self.driver, daemon=True).start()

    def tearDown(self):
        self.run_program("flip-hotspot", "stop")
        self.ending = True
        with open(self.root / "wmt", "w") as pipe:
            pipe.write("x")
        self.folder.cleanup()

    # the machine ------------------------------------------------------------------------------------------------
    def route(self, device):
        (self.root / "routes").write_text("Iface\tDestination\tGateway\n" + (device + "\t00000000\t0\n" if device else ""))

    def driver(self):
        while not self.ending:
            with open(self.root / "wmt") as pipe:
                mode = pipe.read()
            if mode == "A" and not self.refuse:
                self.wpa()
                (self.root / "net/ap0").mkdir(exist_ok=True)
            elif mode == "1" and (self.root / "net/ap0").exists():
                (self.root / "net/ap0").rmdir()
            self.modes.append(mode)

    def wpa(self):
        path = self.root / "control"
        path.unlink(missing_ok=True)
        self.control = control = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        control.bind(str(path))

        def answer():
            while True:
                try:
                    command, peer = control.recvfrom(4096)
                except OSError:
                    return
                command = command.decode()
                if command == "ATTACH":
                    self.peer, reply = peer, "OK\n"
                    control.sendto(b"<3>CTRL-EVENT-SCAN-STARTED ", peer)       # events come between the answers
                else:
                    after = 0 if command == "STA-FIRST" else self.stations.index(command.split()[1]) + 1
                    reply = "%s\nflags=[AUTH][ASSOC][AUTHORIZED]\n" % self.stations[after] if after < len(self.stations) else ""
                control.sendto(reply.encode(), peer)
        threading.Thread(target=answer, daemon=True).start()

    def event(self, text):
        self.control.sendto(("<3>" + text).encode(), self.peer)

    # the programs -----------------------------------------------------------------------------------------------
    def run_program(self, name, *args, text=None):
        done = subprocess.run([self.root / "bin" / name, *args], input=text, capture_output=True, text=True, env=self.env, timeout=60)
        self.errors = done.stderr
        return done.returncode, done.stdout.strip()

    def hotspot(self, *args, text=None):
        return self.run_program("flip-hotspot", *args, text=text)

    def status(self):
        code, out = self.hotspot("status")
        self.assertEqual(code, 0, self.errors)
        rows = [line.split("\t") for line in out.splitlines()]
        return {**{row[0]: row[1] for row in rows if row[0] != "device"}, "list": [row[1:] for row in rows if row[0] == "device"]}

    def times(self, **values):
        (self.root / "times").write_text(json.dumps(values))

    def until(self, what, condition, seconds=15):
        end = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), end, what)
            time.sleep(0.05)

    def calls(self):
        return (self.root / "calls").read_text()

    def flag(self):
        path = self.root / "device/tether"
        return path.read_text().strip() if path.exists() else None

    def assert_given_back(self):
        self.until("the teardown", lambda: not (self.root / "unit.busy").exists())
        self.assertFalse((self.root / "net/ap0").exists())
        self.assertFalse((self.root / "active").exists())
        self.assertEqual(self.status()["state"], "off")
        self.assertIn(self.flag(), (None, "0"))
        self.assertIn("device set wlan0 managed yes", self.calls())

    def assert_started(self):
        self.assertEqual(self.hotspot("start"), (0, ""), self.errors)

    # the tests --------------------------------------------------------------------------------------------------
    def test_on_and_off(self):
        self.assert_started()
        status = self.status()
        self.assertEqual((status["state"], status["reason"], status["devices"]), ("on", "-", "0"))
        self.assertEqual(self.flag(), "1")
        profile = (self.root / "nm/flip-hotspot.nmconnection")
        self.assertEqual(profile.stat().st_mode & 0o777, 0o600)
        text = profile.read_text()
        for line in ("mode=ap", "interface-name=ap0", "autoconnect=false", "channel=11", "method=shared",
                     "address1=192.168.43.1/24", "key-mgmt=wpa-psk", "psk=" + status["password"],
                     "ssid=" + "".join("%d;" % b for b in status["ssid"].encode())):
            self.assertIn(line + "\n", text)
        self.assertNotIn(status["password"], self.calls())
        self.assertLess(self.calls().index("radio wifi off"), self.calls().index("device set wlan0 managed no"))
        self.assertLess(self.calls().index("device set wlan0 managed no"), self.calls().index("connection up"))
        self.assertEqual(self.hotspot("start"), (0, ""))           # on already
        self.assertEqual(self.modes, ["A"])
        self.assertEqual(self.hotspot("stop"), (0, ""), self.errors)
        self.assertEqual(self.modes, ["A", "1"])
        self.assertEqual(self.status()["reason"], "stopped")
        self.assert_given_back()
        self.assertNotIn("device disconnect", self.calls())        # NetworkManager would never join that network again
        self.assert_started()                                      # and again
        self.assertEqual(self.status()["reason"], "-")

    def test_devices(self):
        self.stations = [MAC]                                      # joined before the program listened
        (self.root / "leases").write_text("1 %s 192.168.43.20 Phone *\n1 %s 192.168.43.21 * *\n" % (MAC, OTHER))
        self.assert_started()
        self.assertEqual(self.status()["list"], [[MAC, "192.168.43.20", "Phone"]])
        self.event("AP-STA-CONNECTED %s keyid=0" % OTHER)
        self.until("the second device", lambda: self.status()["devices"] == "2")
        self.event("AP-STA-DISCONNECTED " + MAC)
        self.until("the first one gone", lambda: self.status()["devices"] == "1")
        self.assertEqual(self.status()["list"][0][:2], [OTHER, "192.168.43.21"])

    def test_refusals_change_nothing(self):
        (self.root / "etc/flight_mode").write_text("1")
        self.assertEqual(self.hotspot("start"), (1, "airplane"))
        (self.root / "etc/flight_mode").unlink()
        self.route("wlan0")                                        # Wi-Fi's internet is not the mobile network's
        self.assertEqual(self.hotspot("start"), (1, "no-data"))
        (self.root / "no-sim").touch()
        self.assertEqual(self.hotspot("start"), (1, "no-sim"))
        self.route("wwan0-1")
        (self.root / "net/wlan0").rmdir()
        self.assertEqual(self.hotspot("start"), (1, "radio"))
        self.assertEqual(self.status()["reason"], "radio")
        self.assertEqual(self.modes, [])
        self.assertNotIn("wlan0 managed no", self.calls())

    def test_a_failed_start_gives_everything_back(self):
        (self.root / "no-up").touch()
        self.assertEqual(self.hotspot("start"), (1, "failed"))
        self.assertEqual(self.modes, ["A", "1"])
        self.assert_given_back()
        self.refuse = True
        (self.root / "no-up").unlink()
        self.times()
        self.assertEqual(self.hotspot("start"), (1, "failed"))     # the driver makes no ap0
        self.assert_given_back()

    def test_turns_off_when_idle(self):
        config = json.dumps(dict(ssid="A", security="wpa2", password="12345678", max_devices=10, auto_off=5))
        (self.root / "etc/hotspot.json").write_text(config)
        self.times(CHECK_S=0.2, MINUTE_S=0.3)
        self.stations = [MAC]
        self.assert_started()
        time.sleep(2.5)                                            # past the limit: a device is there
        self.assertEqual(self.status()["state"], "on")
        self.event("AP-STA-DISCONNECTED " + MAC)
        self.until("off", lambda: self.flag() == "0")
        self.assertEqual(self.status()["reason"], "idle")
        self.assert_given_back()

    def test_the_mobile_network_is_lost(self):
        self.times(CHECK_S=0.1, NO_UPSTREAM_S=1.5)
        self.assert_started()
        self.route(None)
        time.sleep(0.5)
        self.route("wwan0-1")                                      # a tunnel
        time.sleep(1.5)
        self.assertEqual(self.status()["state"], "on")
        self.route(None)
        self.until("off", lambda: self.flag() == "0")
        self.assertEqual(self.status()["reason"], "no-internet")
        self.assert_given_back()

    def test_killed(self):
        self.assert_started()
        os.kill(int((self.root / "unit.pid").read_text()), signal.SIGKILL)
        self.until("off", lambda: self.flag() == "0")
        self.assertEqual(self.status()["reason"], "failed")
        self.assert_given_back()
        self.assertEqual(self.modes, ["A", "1"])

    def test_the_access_point_ends_under_it(self):
        self.assert_started()
        self.event("CTRL-EVENT-TERMINATING ")
        self.until("off", lambda: self.flag() == "0")
        self.assertEqual(self.status()["reason"], "failed")
        self.assert_given_back()
        self.times(CHECK_S=0.1)
        self.assert_started()
        (self.root / "active").unlink()                            # NetworkManager let it go without an event
        self.until("off", lambda: self.flag() == "0")
        self.assert_given_back()

    def test_stopped_while_it_starts(self):
        (self.root / "slow-up").touch()
        starting = subprocess.Popen([self.root / "bin/flip-hotspot", "start"], stdout=subprocess.PIPE, text=True, env=self.env)
        self.until("the start", lambda: "connection up" in self.calls())
        self.assertEqual(self.status()["state"], "starting")
        self.assertEqual(self.hotspot("stop"), (0, ""), self.errors)
        self.assertEqual(starting.communicate(timeout=20)[0].strip(), "stopped")
        self.assertEqual(starting.returncode, 1)
        self.assert_given_back()

    def test_wifi_that_was_off_is_off_again(self):
        (self.root / "wifi-off").touch()
        self.assert_started()
        self.assertFalse((self.root / "wifi-off").exists())
        self.assertTrue((self.root / "etc/hotspot-wifi-was-off").exists())   # on flash: a power cut now is finished at boot
        self.assertEqual(self.hotspot("stop"), (0, ""), self.errors)
        self.assertTrue((self.root / "wifi-off").exists())
        self.assertFalse((self.root / "etc/hotspot-wifi-was-off").exists())
        (self.root / "wifi-off").unlink()                          # the start after a power cut: only the mark is left
        (self.root / "etc/hotspot-wifi-was-off").touch()
        self.assertEqual(self.hotspot("teardown"), (0, ""), self.errors)
        self.assertTrue((self.root / "wifi-off").exists())

    def test_settings(self):
        self.assertEqual(self.hotspot("set", "name", text="Caf\u00e9 \\ one\n"), (0, ""))
        self.assertEqual(self.hotspot("set", "password", text="pass word\\1\n"), (0, ""))
        self.assertEqual(self.hotspot("set", "auto-off", "10"), (0, ""))
        for refused, text in ((("name",), "\n"), (("password",), "short\n"), (("security", "wep"), None), (("auto-off", "7"), None)):
            self.assertEqual(self.hotspot("set", *refused, text=text), (1, "invalid"))
        self.assertEqual(self.hotspot("set", "max-devices", "3")[0], 2)      # nothing here would keep to it
        self.assert_started()
        text = (self.root / "nm/flip-hotspot.nmconnection").read_text()
        self.assertIn("psk=pass\\sword\\\\1\n", text)
        ups = self.calls().count("connection up")
        self.assertEqual(self.hotspot("set", "auto-off", "0"), (0, ""))
        time.sleep(1)
        self.assertEqual(self.calls().count("connection up"), ups)           # the devices stay
        self.stations = []
        self.assertEqual(self.hotspot("set", "security", "open"), (0, ""))
        self.until("the new settings", lambda: self.calls().count("connection up") == ups + 1)
        self.assertNotIn("wifi-security", (self.root / "nm/flip-hotspot.nmconnection").read_text())
        self.event("AP-STA-CONNECTED " + MAC) if self.wait_listening() else None
        self.until("a device after the change", lambda: self.status()["devices"] == "1")
        self.assertEqual(self.status()["state"], "on")

    def wait_listening(self):
        time.sleep(1)
        return True

    def test_wifi_and_the_hotspot_are_one_radio(self):
        self.assert_started()
        self.assertEqual(self.run_program("flip-wifi", "scan")[0], 1)
        self.assertEqual(self.run_program("flip-wifi", "nonsense")[0], 2)
        self.assertEqual(self.status()["state"], "on")             # neither turned it off
        self.assertEqual(self.run_program("flip-wifi", "up")[0], 0, self.errors)
        self.assert_given_back()
        self.assertEqual(self.status()["reason"], "stopped")
        self.assertEqual(self.run_program("flip-wifi", "scan")[0], 0, self.errors)

    def test_airplane_mode_ends_it(self):
        self.assert_started()
        owner = REPO / "build/rootfs-overlay/usr/local/lib/flip/hotspot-owner"
        subprocess.run(["sh", "-c", ". '%s'; hotspot_active && hotspot_release && ! hotspot_active" % owner], env=self.env, check=True)
        self.assert_given_back()

    def test_the_interface_sees_it(self):
        self.assert_started()
        info = REPO / "build/rootfs-overlay/usr/local/sbin/flip-settings-info"
        out = subprocess.run([sys.executable, "-I", info], capture_output=True, text=True, env=self.env).stdout
        self.assertIn("hotspot_on\t1\n", out)


if __name__ == "__main__":
    unittest.main()

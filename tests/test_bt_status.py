#!/usr/bin/python3
"""The status bar's Bluetooth state (build/gui/bt_status.c) against a real dbus-daemon and a BlueZ of its interfaces:
on, connected, scanning, pairing, a file, BlueZ killed in the middle of a scan and back, and the bus itself lost."""
import ast
import os
import queue
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAIRING = HERE.parent / "tools/platform/bt-pairing-agent"
SOURCE = {"State": "idle", "UUID": "0000110a-0000-1000-8000-00805f9b34fb"}
ADAPTER, HEADSET, WATCH = "/org/bluez/hci0", "/org/bluez/hci0/dev_02_00_00_00_00_01", "/org/bluez/hci0/dev_02_00_00_00_00_02"
BLUEZ = r'''
import sys, dbus, dbus.service, dbus.mainloop.glib
from gi.repository import GLib
dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
bus = dbus.bus.BusConnection(sys.argv[1]); PROPS = "org.freedesktop.DBus.Properties"; MANAGER = "org.freedesktop.DBus.ObjectManager"
def interface_of(path, values):
    return "org.bluez." + ("Adapter1" if path.endswith("hci0") else "MediaTransport1" if "/fd" in path else "Battery1" if "Percentage" in values else "Device1")
def variants(values): return dbus.Dictionary({k: dbus.Byte(v) if k == "Percentage" else v for k, v in values.items()}, signature="sv")
objects = {path: {interface_of(path, values): variants(values)} for path, values in eval(sys.argv[2]).items()}
class Root(dbus.service.Object):
    @dbus.service.method(MANAGER, out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self): return dbus.Dictionary(objects, signature="oa{sa{sv}}")
    @dbus.service.signal(MANAGER, signature="oa{sa{sv}}")
    def InterfacesAdded(self, path, interfaces): pass
    @dbus.service.signal(MANAGER, signature="oas")
    def InterfacesRemoved(self, path, interfaces): pass
class Object(dbus.service.Object):
    @dbus.service.signal(PROPS, signature="sa{sv}as")
    def PropertiesChanged(self, interface, changed, gone): pass
class Media(Object):
    @dbus.service.method("org.bluez.Media1", in_signature="oa{sv}")
    def RegisterPlayer(self, path, properties): print("player", path, plain(properties), flush=True)
def plain(v):
    return {str(k): plain(x) for k, x in v.items()} if isinstance(v, dict) else [plain(x) for x in v] if isinstance(v, list) else \
        bool(v) if isinstance(v, dbus.Boolean) else int(v) if isinstance(v, int) else str(v)
root = Root(bus, "/"); media = Media(bus, "/org/bluez/hci0"); made = {"/org/bluez/hci0": media}
bus.add_signal_receiver(lambda interface, changed, gone: print("changed", interface, plain(changed), flush=True), "PropertiesChanged", PROPS, path="/org/flip/player")
name = dbus.service.BusName("org.bluez", bus)
def order(source, condition):
    line = sys.stdin.readline()
    if not line: loop.quit(); return False
    word, path, values = line.rstrip().split(" ", 2); values = eval(values)
    interface = interface_of(path, values)
    if word == "press":
        try: dbus.Interface(bus.get_object(values["to"], path, introspect=False), "org.mpris.MediaPlayer2.Player").get_dbus_method(values["button"])()
        except dbus.DBusException as error: print(error.get_dbus_name(), flush=True)
        else: print("pressed", flush=True)
    elif word == "set":
        if path not in made: made[path] = Object(bus, path)
        made[path].PropertiesChanged(interface, variants(values), [])
    elif word == "add": root.InterfacesAdded(path, {interface: variants(values)})
    else: root.InterfacesRemoved(path, [interface])
    return True
GLib.io_add_watch(sys.stdin, GLib.IO_IN | GLib.IO_HUP, order)
loop = GLib.MainLoop(); print("ready", flush=True); loop.run()
'''


class BluetoothStatus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory(); cls.top = Path(cls.folder.name)
        gui = HERE.parent / "build/gui"
        subprocess.run(["gcc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", "-DLV_CONF_INCLUDE_SIMPLE",
                        "-I", gui, "-isystem", gui / "lvgl", "-o", cls.top / "watcher", HERE / "bt_status_host.c", gui / "bt_player.c", PAIRING / "dbus_wire.c"], check=True)
        (cls.top / "bluez.py").write_text(BLUEZ)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def setUp(self):
        self.ended = []
        self.bus()

    def tearDown(self):
        for process in reversed(self.ended):
            process.kill(); process.wait()
        self.reader.join()                  # the watcher's output is over
        for process in self.ended:
            process.stdin.close(); process.stdout.close()
        for name in ("pairing", "file", "bus", "plays", "call", "changed", "battery"):
            (self.top / name).unlink(missing_ok=True)

    def run_(self, *command, **more):
        process = subprocess.Popen([str(c) for c in command], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, cwd=self.top, **more)
        self.ended.append(process)
        return process

    def bus(self):
        (self.top / "bus").unlink(missing_ok=True)
        self.address = "unix:path=%s/bus" % self.top
        self.daemon = self.run_("dbus-daemon", "--session", "--nofork", "--print-address", "--address=" + self.address)
        self.daemon.stdout.readline()

    def bluez(self, objects):
        service = self.run_(sys.executable, "-I", self.top / "bluez.py", self.address, repr(objects))
        self.assertEqual(service.stdout.readline(), "ready\n")
        return service

    def watch(self):
        watcher = self.watcher = self.run_(self.top / "watcher", env={**os.environ, "FLIP_BT_BUS_ADDRESS": self.address})
        self.lines = queue.Queue()
        self.reader = threading.Thread(target=lambda: [self.lines.put(line.strip()) for line in watcher.stdout], daemon=True)
        self.reader.start()

    def expect(self, *states, wait=5):
        for state in states:
            self.assertEqual(self.lines.get(timeout=wait), state)

    def quiet(self):
        with self.assertRaises(queue.Empty):
            self.lines.get(timeout=0.5)

    @staticmethod
    def tell(service, word, path, values):
        service.stdin.write("%s %s %r\n" % (word, path, values)); service.stdin.flush()

    def test_states(self):
        service = self.bluez({ADAPTER: {"Address": "02:00:00:00:00:00", "Powered": True, "Discovering": False, "Class": 7},
                              HEADSET: {"Name": "Headset", "UUIDs": ["a", "b"], "Connected": False}})
        self.watch(); self.expect("off", "on")
        self.tell(service, "set", HEADSET, {"RSSI": -40, "Connected": True}); self.expect("connected")
        self.tell(service, "add", WATCH, {"Connected": True}); self.quiet()
        self.tell(service, "set", HEADSET, {"Connected": False}); self.quiet()             # the watch is still there
        self.tell(service, "remove", WATCH, {}); self.expect("on")
        self.tell(service, "set", ADAPTER, {"Discovering": True}); self.expect("busy")
        self.tell(service, "set", ADAPTER, {"Discovering": False}); self.expect("on")
        for name in ("pairing", "file"):
            (self.top / name).touch(); self.expect("busy")
            (self.top / name).unlink(); self.expect("on")
        (self.top / "file").touch(); self.expect("busy")
        self.tell(service, "set", ADAPTER, {"Powered": False}); self.expect("off")         # off in the middle of a file
        self.quiet()

    def test_music_follows_the_headset_and_its_battery_is_known(self):
        transport = HEADSET + "/sep1/fd0"
        service = self.bluez({HEADSET + "/a": {"Percentage": 1}, ADAPTER: {"Powered": True}, HEADSET: {"Connected": True}})
        self.watch(); self.expect("off", "connected")
        (self.top / "battery").touch(); self.expect("1%")
        self.tell(service, "add", HEADSET + "/sep2/fd1", {**SOURCE, "UUID": SOURCE["UUID"].replace("110a", "110b")}); self.quiet()     # a phone that plays here
        self.tell(service, "remove", HEADSET + "/sep2/fd1", {}); self.quiet()
        self.tell(service, "add", transport, SOURCE); self.expect("media-headset")
        self.tell(service, "set", HEADSET, {"Percentage": 70})
        self.quiet(); (self.top / "battery").touch(); self.expect("70%")
        self.tell(service, "remove", transport, {}); self.expect("music paused")
        self.tell(service, "add", transport, SOURCE); self.expect("media-headset")
        self.tell(service, "set", HEADSET, {"Connected": False}); self.expect("music paused", "on")
        self.quiet()

    def test_a_headset_there_from_the_start_and_bluez_gone(self):
        service = self.bluez({HEADSET + "/fd1": SOURCE, ADAPTER: {"Powered": True}, HEADSET: {"Connected": True}})
        self.watch(); self.assertEqual({self.lines.get(timeout=5) for _ in range(3)}, {"off", "connected", "media-headset"})
        service.kill(); self.assertEqual({self.lines.get(timeout=5) for _ in range(2)}, {"off", "music paused"})

    def test_a_car_shows_what_plays_and_its_buttons_work(self):
        service = self.bluez({ADAPTER: {"Powered": True}, HEADSET: {"Connected": True}})
        (self.top / "plays").write_text("Example \u00e9tude\nExample Band\n")
        self.watch(); self.expect("off", "connected")
        word, path, properties = service.stdout.readline().split(" ", 2); properties = ast.literal_eval(properties)
        self.assertEqual((word, path), ("player", "/org/flip/player"))
        self.assertEqual(properties, {"PlaybackStatus": "Playing", "Position": 1500000, "Identity": "Music",
            "Metadata": {"xesam:title": "Example \u00e9tude", "xesam:artist": ["Example Band"], "mpris:length": 5000000000},
            **{can: True for can in ("CanPlay", "CanPause", "CanGoNext", "CanGoPrevious", "CanControl")}})
        self.tell(service, "add", HEADSET + "/fd0", SOURCE); self.expect("media-headset")
        self.assertIn("Example \u00e9tude", service.stdout.readline())
        (self.top / "plays").unlink(); (self.top / "changed").touch()
        word, interface, properties = service.stdout.readline().split(" ", 2)
        self.assertEqual((word, interface, ast.literal_eval(properties)["PlaybackStatus"]), ("changed", "org.mpris.MediaPlayer2.Player", "Stopped"))
        watcher = self.watcher_name()
        for button, does in (("Play", "play"), ("Pause", "pause"), ("Stop", "pause"), ("PlayPause", "toggle"), ("Next", "next"), ("Previous", "previous")):
            self.tell(service, "press", path, {"to": watcher, "button": button}); self.expect(does)
            self.assertEqual(service.stdout.readline(), "pressed\n")
        self.tell(service, "press", path, {"to": watcher, "button": "Raise"})
        self.assertEqual(service.stdout.readline(), "org.freedesktop.DBus.Error.NotSupported\n")
        (self.top / "call").touch()
        self.tell(service, "press", path, {"to": watcher, "button": "Play"})
        self.assertEqual(service.stdout.readline(), "org.freedesktop.DBus.Error.NotSupported\n")
        self.quiet()

    def watcher_name(self):
        names = subprocess.run([sys.executable, "-I", "-c", """if True:
            import sys, dbus
            bus = dbus.bus.BusConnection(sys.argv[1]); about = dbus.Interface(bus.get_object("org.freedesktop.DBus", "/"), "org.freedesktop.DBus")
            print(*[n for n in about.ListNames() if n[0] == ":" and about.GetConnectionUnixProcessID(n) == int(sys.argv[2])])""",
            self.address, str(self.watcher.pid)], capture_output=True, text=True, check=True).stdout.split()
        return names[0]

    def test_another_adapter_is_not_ours(self):
        service = self.bluez({"/org/bluez/other/hci0": {"Powered": True}, ADAPTER: {"Powered": False}})
        self.watch(); self.expect("off"); self.quiet()
        self.tell(service, "set", ADAPTER, {"Powered": True}); self.expect("on")

    def test_bluez_killed_and_back(self):
        self.watch(); self.expect("off"); self.quiet()                                     # not there yet
        service = self.bluez({ADAPTER: {"Powered": True, "Discovering": True}, HEADSET: {"Connected": True}})
        self.expect("busy")
        service.kill(); self.expect("off")
        self.bluez({ADAPTER: {"Powered": True, "Discovering": False}}); self.expect("on")

    def test_bus_lost_and_back(self):
        self.bluez({ADAPTER: {"Powered": True}})
        self.watch(); self.expect("off", "on")
        self.daemon.kill(); self.daemon.wait(); self.expect("off")
        self.bus(); self.bluez({ADAPTER: {"Powered": True}, HEADSET: {"Connected": True}})
        self.expect("connected", wait=20)


if __name__ == "__main__":
    unittest.main()

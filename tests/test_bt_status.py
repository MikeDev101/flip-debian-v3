#!/usr/bin/python3
"""The status bar's Bluetooth state (build/gui/bt_status.c) against a real dbus-daemon and a BlueZ of its interfaces:
on, connected, scanning, pairing, a file, BlueZ killed in the middle of a scan and back, and the bus itself lost."""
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
ADAPTER, HEADSET, WATCH = "/org/bluez/hci0", "/org/bluez/hci0/dev_02_00_00_00_00_01", "/org/bluez/hci0/dev_02_00_00_00_00_02"
BLUEZ = r'''
import sys, dbus, dbus.service, dbus.mainloop.glib
from gi.repository import GLib
dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
bus = dbus.bus.BusConnection(sys.argv[1]); PROPS = "org.freedesktop.DBus.Properties"; MANAGER = "org.freedesktop.DBus.ObjectManager"
objects = {path: {"org.bluez." + ("Adapter1" if path.endswith("hci0") else "Device1"): dbus.Dictionary(values, signature="sv")}
           for path, values in eval(sys.argv[2]).items()}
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
root = Root(bus, "/"); made = {}
name = dbus.service.BusName("org.bluez", bus)
def order(source, condition):
    line = sys.stdin.readline()
    if not line: loop.quit(); return False
    word, path, values = line.rstrip().split(" ", 2); values = eval(values)
    interface = "org.bluez." + ("Adapter1" if path.endswith("hci0") else "Device1")
    if word == "set":
        if path not in made: made[path] = Object(bus, path)
        made[path].PropertiesChanged(interface, dbus.Dictionary(values, signature="sv"), [])
    elif word == "add": root.InterfacesAdded(path, {interface: dbus.Dictionary(values, signature="sv")})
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
                        "-I", gui, "-isystem", gui / "lvgl", "-o", cls.top / "watcher", HERE / "bt_status_host.c", PAIRING / "dbus_wire.c"], check=True)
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
        for name in ("pairing", "file", "bus"):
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
        watcher = self.run_(self.top / "watcher", env={**os.environ, "FLIP_BT_BUS_ADDRESS": self.address})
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

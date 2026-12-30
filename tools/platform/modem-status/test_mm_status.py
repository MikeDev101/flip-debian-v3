#!/usr/bin/env python3
"""Host test of flip-mm-status on a private D-Bus with a stand-in for ModemManager. Touches no modem.
Needs dbus-daemon, python3-dbus, python3-gi, gcc.   test_mm_status.py [PROGRAM]"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

HERE = Path(__file__).resolve().parent
PROGRAM = Path(sys.argv.pop(1)).resolve() if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else None
MM = "org.freedesktop.ModemManager1"
MODEM, GPP = MM + ".Modem", MM + ".Modem.Modem3gpp"
PATH = "/org/freedesktop/ModemManager1/Modem/0"
LTE, HSPA, EDGE = 1 << 14, 1 << 8, 1 << 4


class Manager(dbus.service.Object):
    slow = 0
    def __init__(self, bus):
        self.modem = None
        super().__init__(bus, "/org/freedesktop/ModemManager1")

    @dbus.service.method("org.freedesktop.DBus.ObjectManager", out_signature="a{oa{sa{sv}}}")
    def GetManagedObjects(self):
        time.sleep(self.slow)
        return {PATH: self.modem} if self.modem else dbus.Dictionary({}, signature="oa{sa{sv}}")

    @dbus.service.signal("org.freedesktop.DBus.ObjectManager", signature="oa{sa{sv}}")
    def InterfacesAdded(self, path, interfaces):
        pass

    @dbus.service.signal("org.freedesktop.DBus.ObjectManager", signature="oas")
    def InterfacesRemoved(self, path, interfaces):
        pass


class Changes(dbus.service.Object):
    @dbus.service.signal(dbus.PROPERTIES_IFACE, signature="sa{sv}as")
    def PropertiesChanged(self, interface, changed, invalidated):
        pass


def modem(state=8, registration=1, technology=LTE, quality=40, failed=0):
    return {MM + ".Modem.Simple": dbus.Dictionary({}, signature="sv"),
            MODEM: {"State": dbus.Int32(state), "StateFailedReason": dbus.UInt32(failed), "Model": "x",
                    "Ports": dbus.Array([dbus.Struct(("wwan0at0", dbus.UInt32(3)))], signature="(su)"),
                    "UnlockRetries": dbus.Dictionary({dbus.UInt32(2): dbus.UInt32(3)}, signature="uu"),
                    "AccessTechnologies": dbus.UInt32(technology), "MaxBearers": dbus.UInt32(1),
                    "SignalQuality": dbus.Struct((dbus.UInt32(quality), True), signature="ub")},
            GPP: {"RegistrationState": dbus.UInt32(registration), "OperatorCode": "00101",
                  "Pco": dbus.Array([], signature="(ubay)")}}


class Status(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.program = PROGRAM or Path(cls.build.name) / "flip-mm-status"
        if not PROGRAM:
            subprocess.run(["gcc", "-std=c11", "-g", "-fsanitize=address,undefined", "-Wall", "-Wextra", "-Werror", "-o",
                            cls.program, HERE / "flip_mm_status.c", HERE.parent / "bt-pairing-agent/dbus_wire.c"], check=True)
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        cls.loop = GLib.MainLoop()
        threading.Thread(target=cls.loop.run, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.loop.quit()
        cls.build.cleanup()

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        (self.root / "run/vortex-modem").mkdir(parents=True)
        (self.root / "etc/flip").mkdir(parents=True)
        self.daemon = subprocess.Popen(["dbus-daemon", "--session", "--nofork", "--print-address=1"], stdout=subprocess.PIPE, text=True)
        self.address = self.daemon.stdout.readline().strip()
        self.bus = dbus.bus.BusConnection(self.address)
        self.bus.set_exit_on_disconnect(False)
        self.manager, self.changes = Manager(self.bus), Changes(self.bus, PATH)
        self.program_ = None

    def tearDown(self):
        if self.program_ and self.program_.poll() is None:
            self.program_.terminate()
            self.assertEqual(self.program_.wait(5), 0)
            self.assertFalse(self.file.exists(), "a stopped service leaves no state")
        self.manager.remove_from_connection()
        self.changes.remove_from_connection()
        self.daemon.kill()
        self.daemon.wait()
        self.daemon.stdout.close()
        self.folder.cleanup()

    def start(self, running=True):
        if running:
            self.bus.request_name(MM)
        self.program_ = subprocess.Popen([self.program, self.root], env={**os.environ, "FLIP_BT_BUS_ADDRESS": self.address.split(",guid")[0]})

    @property
    def file(self):
        return self.root / "run/flip-modem.sock.status"

    def expect(self, *fields):
        wanted, seen = " ".join(map(str, fields)), None
        for _ in range(100):
            if self.file.exists():
                pid, _, seen = self.file.read_text().strip().partition(" ")
                self.assertEqual(int(pid), self.program_.pid)
                if seen == wanted:
                    self.assertEqual(self.file.stat().st_mode & 0o777, 0o644)
                    return
            time.sleep(0.03)
        self.fail(f"{seen!r}, not {wanted!r}")

    def change(self, interface=MODEM, **values):
        self.manager.modem = modem(**values)
        GLib.idle_add(lambda: self.changes.PropertiesChanged(interface, {"State": dbus.Int32(0)}, []) and False)

    def test_life_of_a_modem(self):
        self.start()
        self.expect(-1, -1, -1, 99)                                 # ModemManager without a modem yet
        self.manager.modem = modem(state=7, registration=2)
        GLib.idle_add(lambda: self.manager.InterfacesAdded(PATH, self.manager.modem) and False)
        self.expect(1, 2, -1, 99)
        for values, fields in ((dict(), (1, 1, 7, 12)), (dict(quality=100), (1, 1, 7, 31)), (dict(quality=0), (1, 1, 7, 0)),
                               (dict(registration=5, technology=HSPA), (1, 5, 2, 12)), (dict(technology=EDGE), (1, 1, 0, 12)),
                               (dict(registration=3), (1, 3, -1, 99)), (dict(registration=9), (1, 1, 7, 12)),
                               (dict(state=3, registration=1), (1, 0, -1, 99)),         # radio off: what it says is old
                               (dict(state=2, registration=0), (-1, -1, -1, 99)),       # wants its PIN
                               (dict(state=-1, failed=2), (0, -1, -1, 99)), (dict(state=-1, failed=1), (-1, -1, -1, 99))):
            with self.subTest(values):
                self.change(GPP if "registration" in values else MODEM, **values)
                self.expect(*fields)
        self.manager.modem = None
        GLib.idle_add(lambda: self.manager.InterfacesRemoved(PATH, [MODEM]) and False)
        self.expect(-1, -1, -1, 99)

    def test_modem_manager_comes_and_goes(self):
        self.manager.modem = modem()
        self.start(running=False)
        self.expect(-1, -1, -1, 99)
        self.bus.request_name(MM)
        self.expect(1, 1, 7, 12)
        self.bus.release_name(MM)
        self.expect(-1, -1, -1, 99)

    def test_no_sim(self):
        (self.root / "run/vortex-modem/no-sim").touch()
        self.start()
        self.expect(0, -1, -1, 99)

    def test_no_sim_found_later(self):
        folder = self.root / "run/vortex-modem"
        folder.rmdir()                                              # at a boot this service is the first
        self.start()
        self.expect(-1, -1, -1, 99)
        (folder / "starting").touch()
        self.expect(-1, 2, -1, 99)                                  # "Searching"
        (folder / "no-sim").touch()
        self.expect(0, -1, -1, 99)
        (folder / "starting").unlink()
        self.expect(0, -1, -1, 99)
        (folder / "no-sim").unlink()
        self.expect(-1, -1, -1, 99)

    def test_sim_locked(self):
        locked = self.root / "run/vortex-modem/sim-locked"
        self.start()
        self.expect(-1, -1, -1, 99)
        locked.touch()
        self.expect(2, -1, -1, 99)
        locked.unlink()
        self.expect(-1, -1, -1, 99)

    def test_sim_locked_by_wrong_pins_later(self):
        self.manager.modem = modem()
        self.start()
        self.expect(1, 1, 7, 12)
        (self.root / "run/vortex-modem/sim-locked").touch()
        self.expect(2, -1, -1, 99)

    def test_said_before_modem_manager_answers(self):
        (self.root / "run/vortex-modem/starting").touch()
        self.manager.slow = 2                                       # the interface draws meanwhile
        started = time.monotonic()
        self.start()
        self.expect(-1, 2, -1, 99)
        self.assertLess(time.monotonic() - started, 1.5)

    def test_data_that_came_after_all(self):
        failed = self.root / "run/flip-mobile-data"
        failed.write_text("unavailable\n")
        self.manager.modem = modem()
        self.start()
        self.expect(1, 1, 7, 12)
        self.assertTrue(failed.exists())
        self.change(state=11)
        for _ in range(100):
            if not failed.exists():
                break
            time.sleep(0.03)
        self.assertFalse(failed.exists())

    def test_a_switch_moved(self):
        flag, etc = self.root / "run/vortex-modem/data-changed", self.root / "etc/flip"
        (etc / "mobile_data").write_text("0\n")
        self.start()
        self.expect(-1, -1, -1, 99)
        self.assertFalse(flag.exists())
        for name, told in (("mobile_data", True), ("volume", False), ("data_roaming", True), ("mobile_data", True)):
            with self.subTest(name):                                # as the interface writes: a rename over the old file
                (etc / ".new").write_text("1\n")
                (etc / ".new").rename(etc / name)
                time.sleep(0.2)
                self.assertEqual(flag.exists(), told)
                flag.unlink(missing_ok=True)
        (self.root / "run/vortex-modem").rmdir()                    # no modem in this boot
        (etc / "mobile_data").unlink()
        time.sleep(0.2)
        self.assertIsNone(self.program_.poll())

    def test_ends_with_the_bus(self):
        self.start()
        self.expect(-1, -1, -1, 99)
        self.daemon.kill()
        self.assertEqual(self.program_.wait(5), 1)                  # systemd starts it again


if __name__ == "__main__":
    unittest.main()

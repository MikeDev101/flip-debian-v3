#!/usr/bin/env python3
"""Host test of "flip-bt-receive send" on a private D-Bus. BlueZ's obexd reaches another device by radio only, so a
stand-in answers with its Client1, ObjectPush1 and Transfer1 (doc/org.bluez.obex.*.rst); the real obexd is asked once,
for the refusal it gives without a radio. Not covered: the radio, the bus policy, the interface (ui/ has its own test).
  test_bt_send.py [PROGRAM]         a built flip-bt-receive instead of a fresh build"""
import os
from pathlib import Path
import socket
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
ADDRESS = "02:00:00:00:00:01"
OBEX = "org.bluez.obex"
SESSION = "/org/bluez/obex/client/session0"


class Session(dbus.service.Object):
    def __init__(self, bus, script):
        super().__init__(bus, SESSION)
        self.bus, self.script, self.files = bus, script, []

    @dbus.service.method(OBEX + ".ObjectPush1", in_signature="s", out_signature="oa{sv}")
    def SendFile(self, path):
        if self.script == "refuse":
            raise dbus.DBusException("no", name=OBEX + ".Error.Failed")
        self.files.append(str(path))
        transfer = Transfer(self.bus, f"{SESSION}/transfer{len(self.files) - 1}")
        steps = [{"Status": "active"}, {"Transferred": dbus.UInt64(2 ** 32 + 5)}]
        if self.script != "silent":
            steps.append({"Status": "error" if self.script == "error" else "complete"})
        for step, change in enumerate(steps):
            GLib.timeout_add(30 * (step + 1), lambda c=change: transfer.PropertiesChanged(OBEX + ".Transfer1", c, []))
        return transfer.path, dbus.Dictionary({"Status": "queued", "Size": dbus.UInt64(7)}, signature="sv")


class Transfer(dbus.service.Object):
    def __init__(self, bus, path):
        super().__init__(bus, path)
        self.path = dbus.ObjectPath(path)

    @dbus.service.signal(dbus.PROPERTIES_IFACE, signature="sa{sv}as")
    def PropertiesChanged(self, interface, changed, gone):
        pass


class Client(dbus.service.Object):
    def __init__(self, bus, script):
        super().__init__(bus, "/org/bluez/obex")
        self.asked, self.owner, self.script, self.session = [], None, script, Session(bus, script)

    @dbus.service.method(OBEX + ".Client1", in_signature="sa{sv}", out_signature="o", sender_keyword="sender")
    def CreateSession(self, destination, options, sender=None):
        self.asked.append((str(destination), {str(k): str(v) for k, v in options.items()}))
        self.owner = sender
        if self.script == "away":
            raise dbus.DBusException("away", name=OBEX + ".Error.Failed")
        return dbus.ObjectPath(SESSION)


class SendTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        dbus.mainloop.glib.threads_init()
        cls.build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.build.cleanup)
        cls.program = PROGRAM or Path(cls.build.name) / "flip-bt-receive"
        if not PROGRAM:
            subprocess.run(["cc", "-std=c11", "-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover", "-Wall", "-Wextra",
                            "-Werror", "-o", cls.program, HERE / "flip_bt_receive.c", HERE.parent / "bt-pairing-agent/dbus_wire.c"], check=True)

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        (self.work / "bus.conf").write_text(f"""<busconfig><type>system</type><listen>unix:path={self.work}/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow user="*"/><allow own="*"/><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/>
</policy></busconfig>""")
        daemon = subprocess.Popen(["dbus-daemon", "--nofork", f"--config-file={self.work}/bus.conf"])
        self.addCleanup(lambda: (daemon.terminate(), daemon.wait(10)))
        self.wait(lambda: (self.work / "bus").exists())
        self.address = f"unix:path={self.work}/bus"
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(self.listener.close)
        self.listener.bind(str(self.work / "ui"))
        self.listener.listen(4)
        self.listener.settimeout(8)
        self.files = [self.work / name for name in ("photo.jpg", "a\tb.vcf")]
        for file in self.files:
            file.write_text("content")

    def wait(self, condition, seconds=8):
        end = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), end, "nothing happened")
            time.sleep(0.02)

    def obexd(self, script):
        self.bus = dbus.bus.BusConnection(self.address)
        self.name = dbus.service.BusName(OBEX, self.bus)
        client, loop = Client(self.bus, script), GLib.MainLoop()
        thread = threading.Thread(target=loop.run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (loop.quit(), thread.join(5), self.bus.close()))
        return client

    def test_minimal_mode_sends_contact_cards_only(self):
        (self.work / "minimal").write_text("1\n")
        photo, false_card = self.files                                         # the second is a .vcf, but no card inside
        card = self.work / "Ann.vcf"
        card.write_text("BEGIN:VCARD\nEND:VCARD\n")
        client = self.obexd("send")
        for files in ((photo,), (false_card,), (card, photo)):
            self.assertEqual(self.send(ADDRESS, *files), 1)
        self.assertEqual(client.asked, [])
        self.assertEqual(self.send(ADDRESS, card), 0)
        self.assertEqual(list(self.said()[1])[-1], "sent\t1")

    def send(self, *arguments):
        """Its exit status: it has gone on behind when that is 0"""
        return subprocess.run([self.program, "send", *map(str, arguments)], timeout=10, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env={**os.environ, "FLIP_BT_BUS_ADDRESS": self.address, "FLIP_BT_RECEIVE_SOCK": str(self.work / "ui"),
                                   "FLIP_MINIMAL_MODE": str(self.work / "minimal")}).returncode

    def said(self):
        ui, _ = self.listener.accept()
        self.addCleanup(ui.close)
        ui.settimeout(8)
        return ui, iter(lambda: ui.recv(1024).decode(), "")

    def test_files_one_after_another(self):
        client = self.obexd("send")
        self.assertEqual(self.send(ADDRESS, *self.files), 0)
        _, said = self.said()
        self.assertEqual(list(said), ["send\t0\tphoto.jpg", "send\t7\tphoto.jpg", "got\t4294967301", "send\t7\ta b.vcf", "got\t4294967301", "sent\t2"])
        self.assertEqual(client.asked, [(ADDRESS, {"Target": "opp"})])
        self.assertEqual(client.session.files, [str(f) for f in self.files])
        self.wait(lambda: not self.bus.name_has_owner(client.owner))           # gone, and its session with it

    def test_not_sent(self):
        for script in ("away", "refuse", "error"):
            with self.subTest(script):
                client = self.obexd(script)
                self.assertEqual(self.send(ADDRESS, *self.files), 0)
                self.assertEqual(list(self.said()[1])[-1], "failed")
                self.assertLess(len(client.session.files), 2)                  # the rest is not tried
                client.session.remove_from_connection(); client.remove_from_connection()

    def test_stopped_by_the_person(self):
        client = self.obexd("silent")
        self.assertEqual(self.send(ADDRESS, self.files[0]), 0)
        ui, said = self.said()
        while not next(said).startswith("got\t"):
            pass
        self.assertTrue(self.bus.name_has_owner(client.owner))
        ui.close()
        self.wait(lambda: not self.bus.name_has_owner(client.owner))

    def test_obexd_goes_in_the_middle(self):
        self.obexd("silent")
        self.assertEqual(self.send(ADDRESS, self.files[0]), 0)
        _, said = self.said()
        while not next(said).startswith("got\t"):
            pass
        self.bus.release_name(OBEX)
        self.assertEqual(list(said), ["failed"])

    def test_without_obexd_or_without_a_radio(self):
        self.assertEqual(self.send(ADDRESS, self.files[0]), 0)
        self.assertEqual(list(self.said()[1]), ["send\t0\tphoto.jpg", "failed"])
        real = subprocess.Popen(["/usr/libexec/bluetooth/obexd", "--nodetach", "--system-bus", "--plugin=bluetooth,filesystem,opp", "--root", self.work],
                                env={**os.environ, "DBUS_SYSTEM_BUS_ADDRESS": self.address, "XDG_CACHE_HOME": str(self.work)}, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: (real.terminate(), real.wait(10)))
        bus = dbus.bus.BusConnection(self.address)
        self.addCleanup(bus.close)
        self.wait(lambda: bus.name_has_owner(OBEX))
        self.assertEqual(self.send(ADDRESS, self.files[0]), 0)
        self.listener.settimeout(30)
        self.assertEqual(list(self.said()[1]), ["send\t0\tphoto.jpg", "failed"])

    def test_refused_at_once(self):
        self.obexd("send")
        for arguments in ((ADDRESS,), ("nonsense", self.files[0]), (ADDRESS, "relative"), (ADDRESS, self.work), (ADDRESS, self.work / "gone"),
                          (ADDRESS, self.files[0], self.work / "gone")):
            with self.subTest(arguments):
                self.assertNotEqual(self.send(*arguments), 0)
        self.listener.close()
        self.assertNotEqual(self.send(ADDRESS, self.files[0]), 0)              # no interface to show it


if __name__ == "__main__":
    unittest.main()

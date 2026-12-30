#!/usr/bin/env python3
"""Host test of flip-bt-receive with BlueZ's real obexd, the real flip-media and a real private D-Bus; bluetoothd is a
stand-in that hands obexd one end of a socket pair (rfcomm_shim.c), and the sending phone is a small OBEX client on the other end.
Touches no radio and no phone. Not covered: the radio, the bus policy, the service's confinement, the interface
(ui/ has its own test). Needs bluez-obexd, dbus-daemon, python3-dbus, python3-gi.
  test_bt_receive.py [PROGRAM]      a built flip-bt-receive instead of a fresh build"""
import os
from pathlib import Path
import socket
import struct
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
REPO = HERE.parents[2]
PROGRAM = Path(sys.argv.pop(1)).resolve() if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else None
ADDRESS = "02:00:00:00:00:01"
DEVICE = "/org/bluez/hci0/dev_02_00_00_00_00_01"
OPP = "00001105-0000-1000-8000-00805f9b34fb"


PBAP_CLIENT = "0000112e-0000-1000-8000-00805f9b34fb"     # obexd's own, for reading another phone: serves nothing


class Bluez(dbus.service.Object):
    def __init__(self, bus):
        self.profiles = {}
        super().__init__(bus, "/org/bluez")

    @dbus.service.method("org.bluez.ProfileManager1", in_signature="osa{sv}", sender_keyword="sender")
    def RegisterProfile(self, path, uuid, options, sender=None):
        self.profiles[str(uuid)] = (sender, str(path))

    @dbus.service.method("org.bluez.ProfileManager1", in_signature="o")
    def UnregisterProfile(self, path):
        pass


class Device(dbus.service.Object):
    @dbus.service.method(dbus.PROPERTIES_IFACE, in_signature="ss", out_signature="v")
    def Get(self, interface, name):
        return "Test phone"


class Sender:
    """A phone sending files: OBEX over the stream."""
    def __init__(self, stream):
        self.stream = stream
        stream.settimeout(8)
        assert self.request(0x80, b"\x10\x00\x20\x00")[0] == 0xA0      # CONNECT, 8 KiB packets

    def request(self, code, body):
        self.stream.sendall(struct.pack(">BH", code, len(body) + 3) + body)
        return self.reply()

    def reply(self):
        head = self.exactly(3)
        return head[0], self.exactly(struct.unpack(">H", head[1:])[0] - 3)

    def exactly(self, count):
        data = b""
        while len(data) < count:
            part = self.stream.recv(count - len(data))
            if not part:
                raise ConnectionError
            data += part
        return data

    @staticmethod
    def head(name, size):
        text = (name + "\0").encode("utf-16-be")
        length = b"" if size is None else struct.pack(">BI", 0xC3, size)
        return struct.pack(">BH", 0x01, len(text) + 3) + text + length

    def put(self, name, data, size=-1, stop_after=None):
        """The final response code; STOP_AFTER: packets sent before the connection is cut."""
        first, chunks = self.head(name, len(data) if size == -1 else size), [data[i:i + 4000] for i in range(0, len(data), 4000)] or [b""]
        for index, chunk in enumerate(chunks):
            last = index == len(chunks) - 1
            body = (first if not index else b"") + struct.pack(">BH", 0x49 if last else 0x48, len(chunk) + 3) + chunk
            code, _ = self.request(0x82 if last else 0x02, body)
            if stop_after is not None and index + 1 >= stop_after:
                self.stream.close()
                return None
            if code != 0x90 or last:
                return code


class ReceiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        dbus.mainloop.glib.threads_init()
        cls.build = tempfile.TemporaryDirectory()
        cls.program = PROGRAM or Path(cls.build.name) / "flip-bt-receive"
        subprocess.run(["cc", "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-o", Path(cls.build.name) / "shim.so",
                        HERE / "rfcomm_shim.c"], check=True)
        cls.obexd = Path(cls.build.name) / "obexd"
        cls.obexd.write_text(f'#!/bin/sh\nLD_PRELOAD={cls.build.name}/shim.so exec /usr/libexec/bluetooth/obexd "$@"\n')
        cls.obexd.chmod(0o755)
        if not PROGRAM:
            subprocess.run(["cc", "-std=c11", "-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover", "-Wall", "-Wextra",
                            "-Werror", "-o", cls.program, HERE / "flip_bt_receive.c",
                            HERE.parent / "bt-pairing-agent/dbus_wire.c"], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        config = self.work / "bus.conf"
        config.write_text(f"""<busconfig><type>system</type><listen>unix:path={self.work}/bus</listen><auth>EXTERNAL</auth>
<policy context="default"><allow user="*"/><allow own="*"/><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/>
</policy></busconfig>""")
        self.daemon = self.start(["dbus-daemon", "--nofork", f"--config-file={config}"])
        self.wait(lambda: (self.work / "bus").exists())
        address = f"unix:path={self.work}/bus"
        bus = dbus.bus.BusConnection(address)
        self.name = dbus.service.BusName("org.bluez", bus)
        self.bus, self.bluez, self.device = bus, Bluez(bus), Device(bus, DEVICE)
        loop = GLib.MainLoop()
        thread = threading.Thread(target=loop.run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (loop.quit(), thread.join(5), bus.close()))
        self.downloads = self.work / "media/Downloads"
        self.downloads.mkdir(parents=True)
        (self.downloads / ".flip-bt-0123456789abcdef").write_text("left by a loss of power")
        self.listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(self.listener.close)
        self.listener.bind(str(self.work / "ui"))
        self.listener.listen(4)
        self.listener.settimeout(8)
        self.address = address
        self.run_agent()
        self.wait(lambda: not (self.downloads / ".flip-bt-0123456789abcdef").exists())

    def run_agent(self, **more):
        address = self.address
        self.agent = self.start([self.program], env={
            **os.environ, **more, "FLIP_BT_BUS_ADDRESS": address, "DBUS_SYSTEM_BUS_ADDRESS": address, "XDG_CACHE_HOME": str(self.work),
            "FLIP_BT_RECEIVE_SOCK": str(self.work / "ui"), "FLIP_MEDIA_ROOT": str(self.work / "media"), "PYTHONDONTWRITEBYTECODE": "1", "FLIP_OBEXD": str(self.obexd),
            "FLIP_MEDIA_HELPER": str(REPO / "build/rootfs-overlay/usr/local/sbin/flip-media")})
        self.wait(lambda: OPP in self.bluez.profiles and self.bus.name_has_owner("org.bluez.obex"))
        time.sleep(0.3)                                                  # its agent registered, its watches set

    def start(self, command, **more):
        process = subprocess.Popen(command, **more)
        self.addCleanup(lambda: (process.poll() is None and process.terminate(), process.wait(10)))
        return process

    def wait(self, condition, seconds=8):
        end = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), end, "nothing happened")
            time.sleep(0.02)

    def phone(self):
        ours, theirs = socket.socketpair()
        self.addCleanup(ours.close)
        owner, path = self.bluez.profiles[OPP]
        with theirs:
            self.bus.get_object(owner, path, introspect=False).NewConnection(
                dbus.ObjectPath(DEVICE), dbus.types.UnixFd(theirs), dbus.Dictionary({}, signature="sv"),
                dbus_interface="org.bluez.Profile1")
        return Sender(ours)

    def sending(self, *arguments, phone=None, **more):
        """Sends in the background; ([result], the interface's end of the question, the question)"""
        phone, result = phone or self.phone(), []

        def work():
            try:
                result.append(phone.put(*arguments, **more))
            except OSError as error:
                result.append(error)
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        ui, _ = self.listener.accept()
        self.addCleanup(ui.close)
        ui.settimeout(8)
        return result, ui, ui.recv(1024).decode().split("\t")

    def last(self, ui):
        while (text := ui.recv(1024).decode()).startswith("got\t"):
            pass
        return text

    def files(self):
        return sorted(p.name for p in self.downloads.iterdir())

    def test_only_object_push_is_offered(self):
        time.sleep(0.5)
        self.assertEqual(set(self.bluez.profiles) - {PBAP_CLIENT}, {OPP})    # no file browsing, messages or contacts

    def test_accepted(self):
        data = os.urandom(60000)
        result, ui, asked = self.sending("photo.jpg", data)
        self.assertEqual(asked, ["ask", "60000", "Test phone", "photo.jpg"])
        self.assertEqual(self.files(), [])                               # nothing is written before the answer
        ui.send(b"yes")
        self.assertEqual(self.last(ui), f"saved\t{self.downloads}/photo.jpg")
        self.wait(lambda: result)
        self.assertEqual((result, self.files()), ([0xA0], ["photo.jpg"]))
        self.assertEqual((self.downloads / "photo.jpg").read_bytes(), data)
        self.assertEqual((self.downloads / "photo.jpg").stat().st_mode & 0o777, 0o600)

    def test_two_files_on_one_connection_and_a_name_in_use(self):
        phone = self.phone()
        for data, name in ((b"first", "a.txt"), (b"second", "a (1).txt")):
            result, ui, _ = self.sending("a.txt", data, phone=phone)
            ui.send(b"yes")
            self.assertEqual(self.last(ui), f"saved\t{self.downloads}/{name}")
            self.wait(lambda: result)
            self.assertEqual((self.downloads / name).read_bytes(), data)

    def test_declined_closed_or_nonsense_saves_nothing(self):
        for reply in (b"no", b"", b"yes please", b"YES"):
            with self.subTest(reply=reply):
                result, ui, _ = self.sending("photo.jpg", b"x" * 9000)
                ui.send(reply) if reply else ui.close()
                self.wait(lambda: result)
                self.assertNotEqual(result, [0xA0])
                self.assertEqual(self.files(), [])

    def test_hostile_names_stay_in_downloads(self):
        for sent in ("../../escape.txt", "/etc/passwd", ".."):           # obexd's own refusal
            self.assertNotEqual(self.phone().put(sent, b"data"), 0xA0)
        for sent in (".hidden", "a\tb\nc", "...", "-rf", "x" * 200):
            with self.subTest(name=sent):
                result, ui, asked = self.sending(sent, b"data")
                self.assertEqual(len(asked), 4)
                ui.send(b"yes")
                self.assertTrue(self.last(ui).startswith(f"saved\t{self.downloads}/"))
                self.wait(lambda: result)
        names = self.files()
        self.assertEqual(len(names), 5)
        self.assertFalse([n for n in names if n.startswith(".") or "\n" in n or "\t" in n])
        self.assertEqual(sorted(p.name for p in (self.work / "media").iterdir() if p.is_file()), [])

    def test_the_sender_leaves_during_the_question(self):
        phone = self.phone()
        phone.stream.sendall(struct.pack(">BH", 0x02, 3 + len(phone.head("a", 9000)) + 7) + phone.head("a", 9000) + b"\x48\0\x07data")
        ui, _ = self.listener.accept()
        ui.settimeout(8)
        ui.recv(1024)
        phone.stream.close()
        ui.send(b"yes")
        self.assertIn(self.last(ui), ("", "failed"))
        ui.close()
        self.wait(lambda: self.files() == [])
        self.still_works()

    def test_the_sender_leaves_in_the_middle(self):
        result, ui, _ = self.sending("photo.jpg", os.urandom(40000), stop_after=4)
        ui.send(b"yes")
        self.assertEqual(self.last(ui), "failed")
        self.assertEqual(self.files(), [])
        self.still_works()

    def test_stopped_by_the_person(self):
        phone = self.phone()
        result, ui, _ = self.sending("photo.jpg", os.urandom(4000 * 2000), phone=phone)
        ui.send(b"yes")
        self.assertTrue(ui.recv(1024).startswith(b"got\t"))
        ui.close()
        self.wait(lambda: result)
        self.assertNotEqual(result, [0xA0])
        self.wait(lambda: self.files() == [])
        self.still_works()

    def test_no_room(self):
        self.agent.terminate()
        self.agent.wait(8)
        self.bluez.profiles.clear()
        self.run_agent(FLIP_BT_RECEIVE_SPARE=str(2 ** 62))
        self.listener.settimeout(0.5)
        self.assertNotEqual(self.phone().put("photo.jpg", b"x" * 100), 0xA0)
        self.assertRaises(TimeoutError, self.listener.accept)            # not even asked
        self.assertEqual(self.files(), [])

    def test_a_short_file_and_no_interface(self):
        result, ui, _ = self.sending("short.bin", b"x" * 100, size=5000)
        ui.send(b"yes")
        self.assertEqual(self.last(ui), "failed")
        self.wait(lambda: self.files() == [])
        self.listener.close()
        (self.work / "ui").unlink()
        self.assertNotEqual(self.phone().put("photo.jpg", b"x" * 100), 0xA0)
        self.assertEqual(self.files(), [])

    def test_minimal_mode_takes_contact_cards_only(self):
        self.agent.terminate()
        self.agent.wait(8)
        self.bluez.profiles.clear()
        (self.work / "minimal").write_text("1\n")
        self.run_agent(FLIP_MINIMAL_MODE=str(self.work / "minimal"))
        self.listener.settimeout(0.5)
        for name in ("photo.jpg", "card.vcf.exe", "vcf", "File"):
            self.assertNotEqual(self.phone().put(name, b"BEGIN:VCARD\r\n"), 0xA0)
            self.assertRaises(TimeoutError, self.listener.accept)        # not even asked
        self.listener.settimeout(8)
        for data, kept in ((b"BEGIN:VCARD\r\nEND:VCARD\r\n", True), (b"\xef\xbb\xbfbegin:vcard\n", True), (b"\xff\xd8\xff" * 50, False), (b"BEGIN", False)):
            with self.subTest(data=data[:12]):
                result, ui, _ = self.sending("Ann.VCF", data)
                ui.send(b"yes")
                said = self.last(ui)
                self.assertEqual(said, f"saved\t{self.downloads}/{Path(said).name}" if kept else "failed")
        self.wait(lambda: len(self.files()) == 2)                        # what was no card is not kept, under any name
        (self.work / "minimal").write_text("0\n")                        # read for every file: no restart
        result, ui, _ = self.sending("photo.jpg", b"x")
        ui.send(b"yes")
        self.assertEqual(self.last(ui), f"saved\t{self.downloads}/photo.jpg")

    def test_a_second_sender_meanwhile_is_refused(self):
        result, ui, _ = self.sending("one.txt", b"one")
        self.assertNotEqual(self.phone().put("two.txt", b"two"), 0xA0)
        ui.send(b"yes")
        self.assertEqual(self.last(ui), f"saved\t{self.downloads}/one.txt")
        self.assertEqual(self.files(), ["one.txt"])

    def test_it_ends_with_obexd_and_obexd_with_it(self):
        children = Path(f"/proc/{self.agent.pid}/task/{self.agent.pid}/children")
        obexd = int(children.read_text().split()[0])
        os.kill(obexd, 9)
        self.assertEqual(self.agent.wait(8), 1)

    def still_works(self):
        result, ui, _ = self.sending("after.txt", b"after")
        ui.send(b"yes")
        self.assertEqual(self.last(ui), f"saved\t{self.downloads}/after.txt")


if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Host test of flip-hfp: the real program on a real private D-Bus. BlueZ is a stand-in that hands it one end of a socket
pair, the headset is this file on the other end; the voice link, the audio service and the interface are sockets here too.
Not covered: a radio, the kernel's SCO sockets, the bus policy, the service's confinement, any sound.
Needs dbus-daemon, python3-dbus, python3-gi.
  test_flip_hfp.py [-k NAME]"""
from pathlib import Path
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

HERE = Path(__file__).resolve().parent
DEVICE = "/org/bluez/hci0/dev_02_00_00_00_00_01"
ADDRESS = "02:00:00:00:00:01"
RING, ACTIVE, DIALING = 4, 0, 2


class Bluez(dbus.service.Object):
    def __init__(self, bus):
        self.registered = threading.Event()
        super().__init__(bus, "/org/bluez")

    @dbus.service.method("org.bluez.ProfileManager1", in_signature="osa{sv}", sender_keyword="sender")
    def RegisterProfile(self, path, uuid, options, sender=None):
        self.profile, self.uuid, self.options, self.sender = str(path), str(uuid), dict(options), sender
        self.registered.set()


class Device(dbus.service.Object):
    alias, device_class = "Test Headset", 0x240404

    @dbus.service.method(dbus.PROPERTIES_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        return {"Alias": self.alias, "Class": dbus.UInt32(self.device_class), "Paired": True, "UUIDs": dbus.Array(["x"], "s")}


class AudioService(threading.Thread):
    """flip-audiod's socket: what it is told, and the answer it gives."""
    def __init__(self, path):
        super().__init__(daemon=True)
        self.told, self.answer = [], "OK\n"
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(path))
        self.server.listen(4)

    def run(self):
        while True:
            try:
                peer, _ = self.server.accept()
            except OSError:
                return
            with peer:
                self.told.append(peer.recv(600).decode().strip())
                peer.sendall(self.answer.encode())


class Hfp(unittest.TestCase):
    wide = False

    @classmethod
    def setUpClass(cls):
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        dbus.mainloop.glib.threads_init()
        cls.build = tempfile.TemporaryDirectory()
        cls.program = Path(cls.build.name) / "flip-hfp"
        subprocess.run(["cc", "-std=c11", "-O1", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover", "-Wall", "-Wextra", "-Werror",
                        "-DFLIP_HFP_HOST_TEST", "-o", cls.program, HERE / "flip_hfp.c", HERE / "hfp_ag.c",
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
        self.start(["dbus-daemon", "--nofork", f"--config-file={config}"])
        self.wait(lambda: (self.work / "bus").exists())
        self.loop = GLib.MainLoop()
        thread = threading.Thread(target=self.loop.run, daemon=True)
        thread.start()
        self.addCleanup(lambda: (self.loop.quit(), thread.join(5)))
        self.audio = AudioService(self.work / "audio")
        self.audio.start()
        self.addCleanup(self.audio.server.close)
        self.interface = self.listener("ui")
        self.log = self.work / "log"
        self.logging = self.log.open("w")
        self.addCleanup(self.logging.close)
        (self.work / "wide").write_text("1\n" if self.wide else "0\n")
        self.bluez_up()
        self.program_process = self.start([self.program], stderr=self.logging, env=dict(
            os.environ, FLIP_BT_BUS_ADDRESS=f"unix:path={self.work}/bus", FLIP_HFP_UI_SOCK=str(self.work / "ui"),
            FLIP_AUDIO_SOCK=str(self.work / "audio"), FLIP_HFP_SCO_DIR=str(self.work), FLIP_HFP_WIDEBAND=str(self.work / "wide"),
            FLIP_HFP_TRACE="1"))
        self.assertTrue(self.bluez.registered.wait(10))
        self.addCleanup(self.no_faults)

    def no_faults(self):
        self.assertIsNone(self.program_process.poll(), self.log.read_text())
        self.assertNotIn("Sanitizer", self.log.read_text())
        said = [line for line in self.log.read_text().splitlines() if line.startswith(("flip-hfp: phone:", "flip-hfp: headset:"))]
        self.assertNotRegex("\n".join(said).replace('""', ""), r'[0-9]{5}|"|ATD.|VTS=.')       # a trace says nothing of the caller

    def bluez_up(self):
        self.bus = dbus.bus.BusConnection(f"unix:path={self.work}/bus")
        self.bluez, self.device = Bluez(self.bus), Device(self.bus, DEVICE)
        self.bus.request_name("org.bluez")

    def start(self, command, **options):
        process = subprocess.Popen(command, **options)
        self.addCleanup(lambda: (process.kill(), process.wait()))
        return process

    def wait(self, test, seconds=8):
        end = time.monotonic() + seconds
        while not test():
            self.assertLess(time.monotonic(), end, "nothing happened")
            time.sleep(0.01)

    def listener(self, name):
        server = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        server.bind(str(self.work / name))
        server.listen(2)
        server.settimeout(8)
        self.addCleanup(server.close)
        return server

    def accept(self, server):
        peer, _ = server.accept()
        peer.settimeout(8)
        self.addCleanup(peer.close)
        return peer

    # ---- the headset
    def connect(self):
        self.headset, theirs = socket.socketpair()
        self.headset.settimeout(8)
        self.addCleanup(self.headset.close)
        profile = dbus.Interface(self.bus.get_object(self.bluez.sender, self.bluez.profile, introspect=False), "org.bluez.Profile1")
        def taken():                 # refused until this BlueZ's answer to RegisterProfile has been read
            try:
                profile.NewConnection(dbus.ObjectPath(DEVICE), dbus.types.UnixFd(theirs), dbus.Dictionary({}, "sv"))
                return True
            except dbus.DBusException as error:
                if "AccessDenied" not in error.get_dbus_name():
                    raise
        with theirs:
            self.wait(taken)

    def heard(self, until):
        text = b""
        while until.encode() not in text:
            part = self.headset.recv(500)
            self.assertTrue(part, f"closed after {text}")
            text += part
        return text.decode()

    def at(self, command, until="OK\r\n"):
        self.headset.sendall(command.encode() + b"\r")
        return self.heard(until)

    def service_level(self, codecs=None):
        self.connect()
        self.at("AT+BRSF=191")
        if codecs:
            self.at("AT+BAC=" + codecs)
        for command in ("AT+CIND=?", "AT+CIND?", "AT+CMER=3,0,0,1", "AT+CHLD=?"):
            self.at(command)
        self.ui = self.accept(self.interface)
        said = self.said()
        if said.split("\t")[2:] != ["headset", ADDRESS, "Test Headset"]:         # BlueZ's word on the name came after it
            said = self.said()
        self.assertEqual(said, f"headset\t-1\theadset\t{ADDRESS}\tTest Headset")
        for command in ("AT+CLIP=1", "AT+CCWA=1"):
            self.at(command)

    # ---- the interface
    def said(self):
        return self.ui.recv(2048).decode()

    def say(self, text):
        self.ui.send(text.encode())

    def calls(self, *calls):
        self.say("calls\n" + "\n".join("\t".join(map(str, c)) for c in calls))

    def quiet(self, peer):
        peer.settimeout(0.3)
        self.assertRaises(TimeoutError, peer.recv, 100)
        peer.settimeout(8)


class Calls(Hfp):
    def test_the_profile_is_registered_again_when_bluez_comes_back(self):
        self.assertEqual(self.bluez.uuid, "0000111f-0000-1000-8000-00805f9b34fb")
        self.assertEqual((int(self.bluez.options["Version"]), int(self.bluez.options["Features"])), (0x107, 3))
        self.service_level()
        self.bus.close()
        self.assertEqual(self.headset.recv(100), b"")            # its channel died with bluetoothd
        self.assertEqual(self.ui.recv(100), b"")
        self.bluez_up()
        self.assertTrue(self.bluez.registered.wait(5))

    def test_an_incoming_call_rings_with_its_name_and_is_answered_from_the_headset(self):
        self.service_level()
        self.calls((1, 0, RING, "+15550100123", "Zoë"))
        self.assertIn('RING\r\n\r\n+CLIP: "+15550100123",145,,,"Zoë"', self.heard('"Zoë"'))
        begin = time.monotonic()
        self.heard("RING")                                      # and again
        self.assertGreater(time.monotonic() - begin, 2.5)
        self.headset.sendall(b"ATA\r")
        self.assertEqual(self.said(), "do\tanswer")
        self.quiet(self.headset)                                 # no word before the interface's
        self.say("done\t0")
        self.assertIn("OK", self.heard("OK"))
        self.calls((1, 0, ACTIVE, "+15550100123", "Zoë"))
        self.assertIn("+CIEV: 1,1", self.heard("+CIEV: 2,0"))
        self.headset.settimeout(3.5)
        self.assertRaises(TimeoutError, self.headset.recv, 100)  # answered: no more rings

    def test_a_refusal_and_silence_are_errors(self):
        self.service_level()
        self.headset.sendall(b"ATD5550100;\r")
        self.assertEqual(self.said(), "do\tdial\t5550100")
        self.say("done\t3")
        self.assertIn("ERROR", self.heard("ERROR"))
        self.headset.sendall(b"AT+BLDN\r")
        self.assertEqual(self.said(), "do\tredial")
        self.assertIn("ERROR", self.heard("ERROR"))               # nobody answered it
        self.headset.sendall(b"AT+BLDN\r")
        self.assertEqual(self.said(), "do\tredial")
        self.ui.close()                                          # the interface ended meanwhile
        self.assertIn("ERROR", self.heard("ERROR"))
        self.ui = self.accept(self.interface)                    # asked for again, and told anew
        self.assertIn(ADDRESS, self.said())

    def test_volume_network_and_battery_both_ways(self):
        self.service_level()
        self.at("AT+VGS=9")
        self.assertEqual(self.said(), "volume\t9")
        self.say("volume\t12")
        self.assertIn("+VGS: 12", self.heard("+VGS"))
        self.say("phone\t1\t4\t0\t3\tTest net")
        self.assertIn("+CIEV: 4,4", self.heard("+CIEV: 6,3"))
        self.assertIn('"Test net"', self.at("AT+COPS?"))
        self.at("AT+IPHONEACCEV=1,1,6")
        self.assertEqual(self.said().split("\t")[:2], ["headset", "70"])
        self.at("AT+IPHONEACCEV=1,1,6")                          # the same: not told twice
        self.quiet(self.ui)

    def test_one_headset_and_only_bluez_brings_it(self):
        self.service_level()
        first = self.headset
        with self.assertRaises(dbus.DBusException) as refused:
            self.connect()
        self.assertIn("Rejected", refused.exception.get_dbus_name())
        self.headset = first
        self.at("AT+CLCC")                                       # still there
        stranger = dbus.bus.BusConnection(f"unix:path={self.work}/bus")
        self.addCleanup(stranger.close)
        with self.assertRaises(dbus.DBusException) as refused:
            dbus.Interface(stranger.get_object(self.bluez.sender, self.bluez.profile, introspect=False),
                           "org.bluez.Profile1").RequestDisconnection(dbus.ObjectPath(DEVICE))
        self.assertIn("AccessDenied", refused.exception.get_dbus_name())
        self.at("AT+CLCC")

    def test_bluez_can_disconnect_it_and_another_may_follow(self):
        self.service_level()
        dbus.Interface(self.bus.get_object(self.bluez.sender, self.bluez.profile, introspect=False),
                       "org.bluez.Profile1").RequestDisconnection(dbus.ObjectPath(DEVICE))
        self.assertEqual(self.headset.recv(100), b"")
        self.assertEqual(self.ui.recv(100), b"")
        self.service_level()


class Voice(Hfp):
    def setUp(self):
        super().setUp()
        self.narrow = self.listener("headset-nb")

    def talk(self):
        self.service_level()
        self.calls((1, 0, ACTIVE, "+15550100123", ""))
        self.say("audio\ton")
        link = self.accept(self.narrow)
        self.assertEqual(self.said(), "audio\ton")
        self.assertEqual(self.audio.told[-1], "sco headset nb nrec Test Headset")
        return link

    def test_the_link_is_up_before_the_audio_service_hears_of_it_and_down_after(self):
        self.assertEqual(self.audio.told, ["sco off"])           # what a crash may have left
        link = self.talk()
        self.say("audio\toff")
        self.assertEqual(self.said(), "audio\toff")
        self.assertEqual(link.recv(10), b"")
        self.assertEqual(self.audio.told[-1], "sco off")

    def test_the_headset_lets_go_of_the_link(self):
        self.talk().close()
        self.assertEqual(self.said(), "audio\toff")
        self.assertEqual(self.audio.told[-1], "sco off")
        self.at("AT+CLCC")                                       # the headset itself is still there

    def test_the_headset_goes_in_a_call(self):
        link = self.talk()
        self.headset.close()
        self.assertEqual(self.ui.recv(100), b"")
        self.assertEqual(link.recv(10), b"")
        self.assertEqual(self.audio.told[-1], "sco off")

    def test_no_link_or_no_route_is_said(self):
        self.service_level()
        self.calls((1, 1, DIALING, "5550100", ""))
        self.audio.answer = "ERROR bluetooth audio failed\n"
        self.say("audio\ton")
        link = self.accept(self.narrow)
        self.assertEqual(self.said(), "audio\tfailed")
        self.assertEqual(link.recv(10), b"")
        self.narrow.close()
        self.say("audio\ton")
        self.assertEqual(self.said(), "audio\tfailed")

    def test_the_headset_makes_the_link_only_in_a_call(self):
        self.service_level()

        def dial():
            link = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            self.addCleanup(link.close)
            link.settimeout(8)
            link.connect(str(self.work / "phone"))
            return link
        self.assertEqual(dial().recv(10), b"")
        self.calls((1, 0, ACTIVE, "+15550100123", ""))
        self.at("AT+CLCC", "+15550100123")
        link = dial()
        link.send(b"\0")                                        # a deferred link waits for the phone's read
        self.assertEqual(self.said(), "audio\ton")
        self.assertIn("sco headset nb nrec Test Headset", self.audio.told)

    def test_voice_that_comes_here_is_dropped_and_told_in_the_log(self):
        link = self.talk()
        for _ in range(50):
            link.send(bytes(48))
        link.close()
        self.assertEqual(self.said(), "audio\toff")
        self.assertIn("2400 bytes of voice came to the processor", self.log.read_text())

    def test_the_headsets_own_noise_reduction_is_passed_on(self):
        self.service_level()
        self.at("AT+NREC=0")
        self.calls((1, 0, ACTIVE, "", ""))
        self.say("audio\ton")
        self.accept(self.narrow)
        self.assertEqual(self.said(), "audio\ton")
        self.assertEqual(self.audio.told[-1], "sco headset nb no-nrec Test Headset")


class WideBand(Hfp):
    wide = True

    def setUp(self):
        super().setUp()
        self.narrow = self.listener("headset-nb")

    def test_agreed_and_used(self):
        wide = self.listener("headset-wb")
        self.service_level("1,2")
        self.calls((1, 0, ACTIVE, "", ""))
        self.say("audio\ton")
        self.heard("+BCS: 2")
        self.at("AT+BCS=2")
        self.accept(wide)
        self.assertEqual(self.said(), "audio\ton")
        self.assertEqual(self.audio.told[-1], "sco headset wb nrec Test Headset")

    def test_refused_by_the_chip_the_call_is_in_narrow_band(self):
        self.service_level("1,2")
        self.calls((1, 0, ACTIVE, "", ""))
        self.say("audio\ton")
        self.heard("+BCS: 2")
        self.headset.sendall(b"AT+BCS=2\r")
        self.heard("+BCS: 1")
        self.at("AT+BCS=1")
        self.accept(self.narrow)
        self.assertEqual(self.said(), "audio\ton")
        self.assertEqual(self.audio.told[-1], "sco headset nb nrec Test Headset")


del Hfp
if __name__ == "__main__":
    unittest.main()

#!/usr/bin/env python3
"""Texts, the SIM's codes and the call list on the Vortex V3, on the host: the part of the ModemManager plugin that has no ModemManager in it
(modemmanager/vortex-service.c) with the phone's own flip-sms and message store, and a modem played here. Nothing is
sent anywhere. All numbers are fictional (555-01xx)."""
import os
import pty
import queue
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
import tty
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
SBIN, LIB = ROOT / "build/rootfs-overlay/usr/local/sbin", ROOT / "build/rootfs-overlay/usr/local/lib/flip"
sys.path[:0] = [str(LIB), str(ROOT / "tools/platform/sqlite-durability/inbound-dedup")]
import pdus                                              # noqa: E402
from message_store import MessageStore                   # noqa: E402

PEER = "+15555550123"


class Harness:
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.top = Path(cls.folder.name)
        cls.program = cls.top / "host"
        flags = subprocess.run(["pkg-config", "--cflags", "--libs", "gio-unix-2.0"], check=True, text=True,
                               stdout=subprocess.PIPE).stdout.split()
        for program, source in (("host", HERE / "vortex-texts-host.c"), ("sim-lock", HERE / "../modemmanager/vortex-sim-lock.c")):
            subprocess.run(["gcc", "-std=gnu11", "-Wall", "-Wextra", "-Wno-unused-parameter", "-Werror", "-fsanitize=address,undefined",
                            f'-DFLIP_DIAL_GUARD_PATH="{cls.top}/guard"', f'-DFLIP_HOOK_SOCKET="{cls.top}/hookd"',
                            f'-DVORTEX_SIM_LOCKED="{cls.top}/sim-locked"', f'-DVORTEX_CALLS="{cls.top}/calls"',
                            f'-DVORTEX_EVENTS="{cls.top}/call-events"', "-o", str(cls.top / program), str(source),
                            str(HERE / "../modemmanager/vortex-service.c"),
                            str(HERE / "../modemmanager/vortex-parse.c"),
                            str(ROOT / "tools/telephony/dial-guard/dial_guard.c"),
                            str(ROOT / "tools/telephony/emergency/ecc.c"), *flags], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def setUp(self):
        self.store = Path(tempfile.mkdtemp(dir=self.top))
        self.spool, self.socket = self.store / "messages", str(self.store / "modem")
        self.env = {**os.environ, "FLIP_SMS_INBOX": str(self.spool), "FLIP_SMS_STORE": str(self.store),
                    "FLIP_MODEM_SOCK": self.socket, "FLIP_SMS_EVENTS": str(self.store / "events")}
        self.start()

    def start(self):
        self.host = subprocess.Popen([self.program, self.socket], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     text=True, env=self.env)
        self.lines = queue.Queue()
        threading.Thread(target=lambda out, to: [to.put(line.rstrip("\n")) for line in out],
                         args=(self.host.stdout, self.lines), daemon=True).start()
        self.assertEqual(self.lines.get(timeout=10), "ready")

    def stop(self):
        self.host.stdin.close()
        self.assertEqual(self.host.wait(10), 0)          # the sanitizers had nothing to say
        self.host.stdout.close()

    def tearDown(self):
        for name in ("guard", "sim-locked"):
            (self.top / name).unlink(missing_ok=True)
        self.stop()

    def tell(self, line):
        self.host.stdin.write(line + "\n")
        self.host.stdin.flush()

    def expect(self, line):
        self.assertEqual(self.lines.get(timeout=10), line)

    def save(self, pdu):
        self.tell("save " + pdu)
        return self.lines.get(timeout=10)

    def ask(self, data, answer=None):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(10)
            s.connect(self.socket)
            s.sendall(data)
            s.shutdown(socket.SHUT_WR)
            ran = self.lines.get(timeout=10) if answer else None
            if answer:
                self.tell("answer " + answer)
            reply = b""
            while part := s.recv(4096):
                reply += part
        return ran, reply.decode()

    def messages(self):
        store = MessageStore(self.store)
        try:
            store.ingest()
            return [(m["peer"], m["body"], m["direction"], m["status"]) for m in store.list()]
        finally:
            store.close()


class Texts(Harness, unittest.TestCase):
    # --- commands ---

    def test_answers(self):
        self.assertEqual(self.ask(b"AT+CSQ\n", "OK|+CSQ: 20,99||"), ("run 30 AT+CSQ", "+CSQ: 20,99\nOK\n"))
        self.assertEqual(self.ask(b"AT+CPIN?", "+CME ERROR: 10"), ("run 30 AT+CPIN?", "+CME ERROR: 10\n"))
        self.assertEqual(self.ask(b'AT+CMGS=1,"00"\r\n', "TIMEOUT"), ('run 60 AT+CMGS=1,"00"', "TIMEOUT\n"))
        self.assertEqual(stat.S_IMODE(os.stat(self.socket).st_mode), 0o600)

    def test_refused_before_the_modem(self):
        for line in (b"", b"\n", b"hello\n", b"AT\nAT+CSQ\n", b"AT+CSQ\0\n", b"AT+CSQ\r\nATD112;\n"):
            self.assertEqual(self.ask(line)[1], "ERROR not a command\n", line[:20])
        for line in (b"AT+COPS=?\n", b"at+cops=?\n", b"AT+CSQ;+COPS=?\n"):
            self.assertEqual(self.ask(line)[1], "ERROR not supported by this modem\n")
        try:
            self.assertEqual(self.ask(b"AT" + b"1" * 5000)[1], "ERROR not a command\n")
        except ConnectionResetError:
            pass                                          # closed with the rest of it unread
        self.assertTrue(self.lines.empty())

    def test_guard_stops_calls_and_texts(self):
        (self.top / "guard").write_text("flip-dial-guard 1\nend\n")
        for line in (b"ATD5550123;\n", b'AT+CMGS=1,"00"\n', b'AT+CUSD=1,"*100#",15\n'):
            self.assertEqual(self.ask(line)[1], "ERROR not allowed\n", line)
        self.assertTrue(self.lines.empty())

    def test_two_clients_at_once(self):
        with socket.socket(socket.AF_UNIX) as idle:
            idle.connect(self.socket)                     # says nothing: it holds nobody up
            self.assertEqual(self.ask(b"AT\n", "OK"), ("run 30 AT", "OK\n"))

    # --- the SIM's codes (made up) ---

    def steps(self, line, *steps):
        """The commands that LINE became, each answered by the next of STEPS, and the client's answer."""
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(10)
            s.connect(self.socket)
            s.sendall(line)
            ran = []
            for answer in steps:
                ran.append(self.lines.get(timeout=10).removeprefix("run 30 "))
                self.tell("answer " + answer)
            reply = b"".join(iter(lambda: s.recv(4096), b""))
        self.assertTrue(self.lines.empty())
        return ran, reply.decode()

    def test_codes_become_the_modems_commands(self):
        for line, command in ((b"AT+FLIPPIN=1234\n", 'AT+CPIN="1234"'), (b"AT+FLIPPUK=12345678,4321\n", 'AT+EPIN1="12345678","4321"'),
                              (b"AT+FLIPPINCHANGE=1234,87654321\n", 'AT+CPWD="SC","1234","87654321"'),
                              (b"AT+FLIPPINLOCK=1,1234\n", 'AT+CLCK="SC",1,"1234"'), (b"AT+FLIPPINLOCK=0,1234\n", 'AT+CLCK="SC",0,"1234"')):
            self.assertEqual(self.steps(line, "OK"), ([command], "OK\n"))

    def test_what_is_no_code_costs_no_try(self):
        for line in (b"=123", b"=123456789", b"=12a4", b"=", b"", b"UK=1234567,1234", b"UK=12345678", b"UK=12345678,123", b"CHANGE=1234",
                     b"LOCK=2,1234", b"LOCK=1", b"LOCK=1,1234,1", b'=1234";+CFUN=0', b"=\xd9\xa1\xd9\xa2\xd9\xa3\xd9\xa4"):
            self.assertIn(self.ask(b"AT+FLIPPIN" + line + b"\n")[1], ("ERROR invalid sim code\n", "ERROR not a command\n"), line)
        self.assertTrue(self.lines.empty())

    def test_wrong_code(self):
        locked = self.top / "sim-locked"
        self.assertEqual(self.steps(b"AT+FLIPPIN=1234\n", "+CME ERROR: 16", "OK|+EPINC: 2, 8, 10, 10"),
                         (['AT+CPIN="1234"', "AT+EPINC"], "+FLIPPIN: 2\nERROR sim code 3\n"))
        self.assertEqual(self.steps(b"AT+FLIPPUK=12345678,1234\n", "+CME ERROR: 16", "OK|+EPINC: 0, 8, 9, 10")[1],
                         "+FLIPPIN: 9\nERROR sim code 3\n")
        locked.unlink()
        self.assertEqual(self.steps(b"AT+FLIPPINCHANGE=1234,4321\n", "+CME ERROR: 16", "ERROR")[1], "+FLIPPIN: -1\nERROR sim code 3\n")
        self.assertFalse(locked.exists())
        # the last try: the SIM wants its PUK from now on, and opening it says that it is over
        self.assertEqual(self.steps(b"AT+FLIPPINLOCK=1,1234\n", "+CME ERROR: 12", "OK|+EPINC: 0, 8, 10, 10")[1],
                         "+FLIPPIN: 0\nERROR sim code 3\n")
        self.assertTrue(locked.exists())
        self.assertEqual(self.steps(b"AT+FLIPPUK=12345678,1234\n", "OK")[1], "OK\n")
        self.assertFalse(locked.exists())

    def test_other_failures_do_not_say_wrong_code(self):
        for final in ("+CME ERROR: 14", "ERROR", "TIMEOUT"):
            self.assertEqual(self.steps(b"AT+FLIPPIN=1234\n", final)[1], "+FLIPPIN: -1\nERROR sim code 2\n")

    def test_is_the_lock_on(self):
        self.assertEqual(self.steps(b"AT+FLIPPINLOCK?\n", "OK|+CLCK: 1"), (['AT+CLCK="SC",2'], "+FLIPPINLOCK: 1\nOK\n"))
        self.assertEqual(self.steps(b"AT+FLIPPINLOCK?\n", "OK|+CLCK: 0")[1], "+FLIPPINLOCK: 0\nOK\n")
        for answer in ("ERROR", "OK", "OK|+CLCK: 7"):
            self.assertEqual(self.steps(b"AT+FLIPPINLOCK?\n", answer)[1], "+FLIPPIN: -1\nERROR sim code 2\n")

    def test_a_locked_sim_before_modem_manager(self):
        master, slave = pty.openpty()
        tty.setraw(slave)
        sim, sent = {"pin": "SIM PIN", "left": 3}, []

        def modem():
            text = b""
            while True:
                try:
                    text += os.read(master, 100)
                except OSError:
                    return
                while b"\r" in text:
                    line, text = text.split(b"\r", 1)
                    line = line.decode()
                    answer = "OK"
                    if line == "AT+CPIN?":
                        answer = f"+CPIN: {sim['pin']}\r\n\r\nOK"
                    elif line == "AT+EPINC":
                        answer = f"+EPINC: {sim['left']}, 8, 10, 10\r\n\r\nOK"
                    elif line == 'AT+CPIN="1234"':
                        sim["pin"] = "READY"
                    else:
                        sim["left"] -= 1
                        answer = "+CME ERROR: 16"
                    if line != "AT+CPIN?":
                        sent.append(line)
                    os.write(master, b"\r\n+EIND: 128\r\n")          # said by itself, between question and answer
                    os.write(master, f"\r\n{answer}\r\n".encode())

        threading.Thread(target=modem, daemon=True).start()
        (self.top / "sim-locked").touch()
        path = str(self.store / "locked")
        program = subprocess.Popen([self.top / "sim-lock", os.ttyname(slave), self.store / "lock"], env={**self.env, "FLIP_MODEM_SOCK": path})
        self.addCleanup(program.kill)
        while not os.path.exists(path):
            time.sleep(0.05)

        def ask(line):
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(10)
                s.connect(path)
                s.sendall(line)
                return b"".join(iter(lambda: s.recv(4096), b"")).decode().splitlines()

        self.assertIn("+CPIN: SIM PIN", ask(b"AT+CPIN?\n"))
        self.assertIn("+EPINC: 3, 8, 10, 10", ask(b"AT+EPINC\n"))
        self.assertEqual(ask(b"AT+FLIPPIN=0000\n"), ["+FLIPPIN: 2", "ERROR sim code 3"])
        self.assertEqual(ask(b"AT+CSQ\n"), ["ERROR the SIM is locked"])
        self.assertEqual(ask(b'AT+CMGS=1,"00"\n'), ["ERROR the SIM is locked"])
        self.assertIsNone(program.poll())
        self.assertEqual(ask(b"AT+FLIPPIN=1234\n"), ["OK"])
        self.assertEqual(program.wait(10), 0)
        self.assertFalse((self.top / "sim-locked").exists() or os.path.exists(path))
        self.assertEqual(sent, ["AT+EPINC", 'AT+CPIN="0000"', "AT+EPINC", 'AT+CPIN="1234"'])

    # --- sending, with the phone's flip-sms ---

    def flip_sms(self, *arguments, answers):
        process = subprocess.Popen([sys.executable, "-B", SBIN / "flip-sms", *arguments], env=self.env, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        ran = []
        for answer in answers:
            ran.append(self.lines.get(timeout=20))
            self.tell("answer " + answer)
        out, error = process.communicate(timeout=20)
        return process.returncode, out, error, ran

    @unittest.skipUnless(os.access("/run/lock", os.W_OK), "flip-sms locks /run/lock")
    def test_send(self):
        code, out, _, ran = self.flip_sms("send", PEER, "Hello", answers=["OK", "OK|+CMGS: 7"])
        self.assertEqual((code, out), (0, "+CMGS: 7\nOK\n"))
        self.assertEqual(ran[0], "run 30 AT+CMGF=0")
        self.assertRegex(ran[1], r'^run 60 AT\+CMGS=\d+,"[0-9A-F]+"$')
        self.assertEqual(self.messages(), [(PEER, "Hello", "outgoing", "Sent")])

    @unittest.skipUnless(os.access("/run/lock", os.W_OK), "flip-sms locks /run/lock")
    def test_send_failures(self):
        self.assertEqual(self.flip_sms("send", PEER, "No", answers=["OK", "+CMS ERROR: 38"])[0], 1)
        self.assertEqual(self.messages(), [(PEER, "No", "outgoing", "Failed")])
        # it may have gone: never said to have failed
        for final in ("TIMEOUT", "ERROR", "ERROR Operation was cancelled"):
            self.assertEqual(self.flip_sms("send", PEER, "Who knows", answers=["OK", final])[0], 3, final)
        self.assertEqual({status for *_, status in self.messages()}, {"Failed", "Unconfirmed"})

    # --- receiving ---

    def test_received(self):
        self.assertEqual(self.save(pdus.deliver("First")), "saved 1")
        self.assertEqual(self.save(pdus.deliver("Второе", ucs2=True)), "saved 1")
        self.assertEqual(len(list(self.spool.iterdir())), 2)
        self.assertEqual(sorted(self.messages()), sorted([(pdus.SENDER, "First", "incoming", "Unread"),
                                                          (pdus.SENDER, "Второе", "incoming", "Unread")]))
        self.assertEqual(list(self.spool.iterdir()), [])

    def test_sent_again_is_one_message(self):
        pdu = pdus.deliver("Once")
        self.assertEqual([self.save(pdu), self.save(pdu)], ["saved 1", "saved 1"])
        self.assertEqual(len(self.messages()), 1)

    def test_not_saved(self):
        for pdu in ("", "ABC", "00XY", "00" * 4097):
            self.assertEqual(self.save(pdu), "saved 0")
        self.spool.write_text("")                         # no folder can be made: as on a failing disk
        self.assertEqual(self.save(pdus.deliver()), "saved 0")

    def test_crash_while_saving(self):
        self.spool.mkdir(0o700)
        (self.spool / ".incoming-abc123").write_text(pdus.deliver("Whole") + "\n")
        (self.spool / ".incoming-def456").write_text(pdus.deliver("Cut")[:-9])
        self.assertEqual(self.save(pdus.deliver("Later")), "saved 1")    # the first one settles the rest
        self.assertEqual(sorted(body for _, body, *_ in self.messages()), ["Later", "Whole"])
        self.assertEqual(list(self.spool.iterdir()), [])

    # --- the message store is asked ---

    def hookd(self):
        server = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        server.bind(str(self.top / "hookd"))
        server.listen(4)
        server.settimeout(10)
        self.addCleanup((self.top / "hookd").unlink)
        self.addCleanup(server.close)
        return server

    def request(self, server):
        connection = server.accept()[0]
        self.addCleanup(connection.close)
        self.assertEqual(connection.recv(1024), b"/usr/local/sbin/flip-sms-event\0")
        return connection

    def test_announced_once_more_for_what_came_meanwhile(self):
        server = self.hookd()
        self.tell("announce")
        first = self.request(server)
        for _ in range(3):
            self.tell("announce")
        time.sleep(0.3)
        first.send(struct.pack("i", 0))
        self.request(server).send(struct.pack("i", 256))  # a run that fails is said, and does not repeat by itself
        server.settimeout(1)
        with self.assertRaises(TimeoutError):
            server.accept()

    def test_announced_when_hookd_comes_later(self):
        self.tell("announce")
        time.sleep(0.5)
        self.request(self.hookd()).send(struct.pack("i", 0))


class Calls(Harness, unittest.TestCase):
    """The call list the interface reads (flip-rild's form) from made-up call progress; every change runs flip-call-event."""

    def setUp(self):
        for name in ("calls", "call-events"):
            (self.top / name).unlink(missing_ok=True)
        self.hooks = queue.Queue()
        self.hookd = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        (self.top / "hookd").unlink(missing_ok=True)
        self.hookd.bind(str(self.top / "hookd"))
        self.hookd.listen(8)
        threading.Thread(target=self.serve_hooks, daemon=True).start()
        self.device = tempfile.mkdtemp(dir=self.top)
        os.environ["FLIP_DEVICE_DIR"] = self.device
        super().setUp()

    def tearDown(self):
        super().tearDown()
        self.hookd.close()
        del os.environ["FLIP_DEVICE_DIR"]

    def serve_hooks(self):
        while True:
            try:
                connection, _ = self.hookd.accept()
            except OSError:
                return
            with connection:
                self.hooks.put(connection.recv(1024).split(b"\0")[:-1])
                connection.send(struct.pack("i", 0))

    def progress(self, *fields):
        self.tell("progress " + " ".join(map(str, fields)))
        self.expect("progressed")

    def snapshot(self):
        lines = (self.top / "calls").read_text().splitlines()
        self.assertEqual(lines[0], str(self.host.pid))
        self.assertEqual(stat.S_IMODE((self.top / "calls").stat().st_mode), 0o640)
        return lines[1:]

    def records(self):
        return [line.split(" ", 1)[1] for line in (self.top / "call-events").read_text().splitlines()]

    def ringback(self):
        return (Path(self.device) / "ringback").read_text()

    def owner_ran(self):
        self.assertEqual(self.hooks.get(timeout=10), [b"/usr/local/sbin/flip-call-event"])

    def test_outgoing_call(self):
        self.progress(1, 130, 0, 0, "5555550123")
        self.assertEqual(self.snapshot(), ['+FLIPCALL: 2,0,1,"5555550123"'])
        self.owner_ran()
        named = self.records()[0]
        self.assertRegex(named, r"^\+FLIPCALLID: 1,[0-9a-f]{16}\.1$")
        self.progress(1, 2, 0, 0, "5555550123")                  # no tone from the network: the phone plays it
        self.assertEqual(self.ringback(), "1\n")
        self.owner_ran()
        self.progress(1, 132, 0, 0, "5555550123")
        self.progress(1, 6, 0, 0, "5555550123")                  # the same list again: nothing new is published
        self.assertEqual(self.snapshot(), ['+FLIPCALL: 0,0,1,"5555550123"'])
        self.assertEqual(self.ringback(), "0\n")
        self.owner_ran()
        self.progress(1, 133, 0, 0, "5555550123")
        self.assertEqual(self.snapshot(), ["+FLIPCALL: idle"])
        self.owner_ran()
        self.assertTrue(self.hooks.empty())
        identity = named.split(",")[1]
        self.assertEqual(self.records(), [named, '+FLIPCALL: 2,0,1,"5555550123"', named, '+FLIPCALL: 3,0,1,"5555550123"',
                                          named, '+FLIPCALL: 0,0,1,"5555550123"', "+FLIPCALL: idle"])
        self.assertEqual(self.ask(f"AT+FLIPEND={identity}\n".encode())[1], "ERROR call ended\n")

    def test_network_tone_and_unknown_progress(self):
        self.progress(1, 130, 0, 0, "5555550123")
        self.progress(1, 2, 1, 0, "5555550123")                  # the network sends its own tone
        self.assertEqual(self.ringback(), "0\n")
        self.progress(1, 4, 0, 0)                                # a message that changes nothing
        self.assertEqual(self.snapshot(), ['+FLIPCALL: 3,0,1,"5555550123"'])
        self.progress(1, 130, 0, 0, "555;0123")                  # not a number: never written
        self.assertEqual(self.snapshot(), ['+FLIPCALL: 2,0,1,"5555550123"'])

    def test_incoming_and_waiting(self):
        self.progress(1, 0, 0, 1, "5555550123")
        self.assertEqual(self.snapshot(), ['+FLIPCALL: 4,1,1,"5555550123"'])
        identity = self.records()[0].split(",")[1]
        self.assertEqual(self.ask(f"AT+FLIPANSWER={identity}\n".encode(), "OK"), ("run 30 ATA", "OK\n"))
        self.progress(1, 132, 0, 1)
        self.progress(2, 0, 0, 1, "5555550188")                  # a second caller while the first is up
        self.assertEqual(self.snapshot(), ['+FLIPCALL: 0,1,1,"5555550123"', '+FLIPCALL: 5,1,2,"5555550188"'])
        second = self.records()[-2].split(",")[1]
        self.assertNotEqual(second, identity)
        self.assertEqual(self.ask(f"AT+FLIPANSWER={identity}\n".encode())[1], "ERROR call ended\n")   # not ringing
        self.assertEqual(self.ask(f"AT+FLIPEND={second}\n".encode(), "OK"), ("run 30 AT+CHLD=12", "OK\n"))
        self.assertEqual(self.ask(f"AT+FLIPHOLD={identity}\n".encode(), "OK"), ("run 30 AT+CHLD=2", "OK\n"))
        self.assertEqual(self.ask(f"AT+FLIPRESUME={identity}\n".encode())[1], "ERROR\n")   # it is not held
        self.progress(1, 131, 0, 1)
        self.assertEqual(self.ask(f"AT+FLIPRESUME={identity}\n".encode(), "OK"), ("run 30 AT+CHLD=2", "OK\n"))

    def test_network_caller_name(self):
        self.progress(1, 0, 0, 1, "5555550123", "EXAMPLE NAME")    # the network names the caller (CNAP)
        self.assertEqual(self.snapshot(), ['+FLIPCALL: 4,1,1,"5555550123","EXAMPLE NAME"'])
        self.assertEqual(self.records()[1], '+FLIPCALL: 4,1,1,"5555550123","EXAMPLE NAME"')
        self.progress(1, 132, 0, 1)                                  # later messages without it: the name stays
        self.assertEqual(self.snapshot(), ['+FLIPCALL: 0,1,1,"5555550123","EXAMPLE NAME"'])
        self.progress(1, 133, 0, 1)
        self.progress(2, 0, 0, 1, "5555550188", 'BAD"NAME')         # a quote would break the line: never written
        self.assertEqual(self.snapshot(), ['+FLIPCALL: 4,1,2,"5555550188"'])

    def test_only_its_own_commands(self):
        for number, candidate in (("911", "true"), ("112", "true"), ("2125550123", "false"), ("*911", "false")):
            self.assertEqual(self.ask(f"AT+FLIPECC={number}\n".encode())[1],      # never reaches the modem
                             '{"candidate":%s,"category":0,"routing":0,"radio_count":-1,"property_count":0,"connected":0,'
                             '"admission":0}\nOK\n' % candidate, number)
        self.assertEqual(self.ask(b"AT+FLIPECC=12a\n")[1], "ERROR invalid emergency candidate\n")
        self.assertEqual(self.ask(b"AT+FLIPECCDIAL=911\n")[1], "ERROR not supported\n")
        self.assertEqual(self.ask(b"AT+FLIPEND=0123456789abcdef.9\n")[1], "ERROR call ended\n")
        self.assertEqual(self.ask(b"ATD5550123;\n", "OK"), ("run 30 ATD5550123;", "OK\n"))
        self.assertTrue(self.lines.empty())

    def test_volte_flag(self):
        for registered, ext, flag in ((1, 7, "1"), (1, 4, "0"), (1, -1, "1"), (0, 7, "0"), (2, 1, "0")):
            self.tell(f"ims {registered} {ext}")                      # 7: voice, video, texts; 4: texts only
            self.expect("progressed")
            self.assertEqual((Path(self.device) / "volte").read_text(), flag + "\n", (registered, ext))

    def test_volte_state(self):
        """Settings' HD Calling row: connecting after a radio start (until when, CLOCK_BOOTTIME s), a refusal, both ended by
        the registration; a radio stop ends the wait."""
        device = Path(self.device)
        self.tell("expected"); self.expect("progressed")
        until = int((device / "volte-activating").read_text())
        now = time.clock_gettime(time.CLOCK_BOOTTIME)
        self.assertTrue(now + 110 < until <= now + 121, (now, until))
        self.tell("refused"); self.expect("progressed")
        self.assertEqual((device / "volte-problem").read_text(), "1\n")
        self.tell("ims 0 0"); self.expect("progressed")                 # not registered: both stay
        self.assertEqual((device / "volte-problem").read_text(), "1\n")
        self.assertNotEqual((device / "volte-activating").read_text(), "0\n")
        self.tell("ims 1 7"); self.expect("progressed")
        self.assertEqual(((device / "volte-activating").read_text(), (device / "volte-problem").read_text()), ("0\n", "0\n"))
        self.tell("expected"); self.expect("progressed")
        self.tell("unexpected"); self.expect("progressed")
        self.assertEqual((device / "volte-activating").read_text(), "0\n")

    def test_calling_moves(self):
        """HD Calling's "Switching": the radio's off or on while calls are registered (nothing without), a handover."""
        def ahead(key):
            until = int((Path(self.device) / key).read_text())
            return until - time.clock_gettime(time.CLOCK_BOOTTIME) > 110

        (Path(self.device) / "calling-switching").unlink(missing_ok=True)
        for line in ("ims 0 0", "moving"):
            self.tell(line); self.expect("progressed")
        self.assertFalse((Path(self.device) / "calling-switching").exists())
        for line in ("ims 1 7", "moving", "handover 1"):
            self.tell(line); self.expect("progressed")
        self.assertTrue(ahead("calling-switching") and ahead("calling-handover"))
        self.tell("handover 0"); self.expect("progressed")
        self.assertEqual((Path(self.device) / "calling-handover").read_text(), "0\n")

    def test_wifi_calling_state(self):
        """The VoWiFi mark: calls registered and IMS's connection over Wi-Fi, told separately and in either order (in
        airplane mode +EWFC: 1 comes before the registration and no handover is reported); a deregistration in between
        keeps the connection's state, and a failure shown is over once Wi-Fi calling is on."""
        device = Path(self.device)

        def mark():
            return (device / "vowifi").read_text()

        for line, expected in (("wifi-failed", None), ("wifi 1", "0\n"), ("ims 1 7", "1\n"), ("ims 0 0", "0\n"),
                               ("ims 1 4", "0\n"), ("ims 1 7", "1\n"), ("wifi 0", "0\n"), ("wifi 1", "1\n"),
                               ("ims 1 -1", "1\n")):
            self.tell(line); self.expect("progressed")
            if expected is not None:
                self.assertEqual(mark(), expected, line)
            if line == "wifi 1" and expected == "0\n":
                self.assertEqual((device / "wifi-calling-problem").read_text(), "1\n")   # not on yet: shown
        self.assertEqual((device / "wifi-calling-problem").read_text(), "0\n")
        self.assertEqual((device / "volte").read_text(), "1\n")

    def test_reset_ends_every_call(self):
        self.progress(1, 130, 0, 0, "5555550123")
        self.tell("reset")
        self.expect("progressed")
        self.assertEqual(self.snapshot(), ["+FLIPCALL: idle"])
        self.assertEqual(self.records()[-2:], ["+FLIPRADIO: stock backend ready", "+FLIPCALL: idle"])
        self.progress(1, 130, 0, 0, "5555550123")
        self.assertRegex(self.records()[-2], r"\.2$")              # a new identity, never the old one again


if __name__ == "__main__":
    unittest.main()

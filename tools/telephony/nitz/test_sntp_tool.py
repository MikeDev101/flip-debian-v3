#!/usr/bin/python3 -B
"""flip-nitz --sntp against a time server on this host's loopback: the answer believed and brought to the clock
path, telephony first, the automatic switch, a silent server, a forged answer before the real one. A fixture root
never reaches the system clock; "the time reached the hardware clock path" is shown by a device that is not a clock
(rtc=failed, exit 1), "it did not" by rtc=-.

    python3 -B tools/telephony/nitz/test_sntp_tool.py"""
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import threading
import time
import unittest

HERE = Path(__file__).resolve().parent
NTP_EPOCH = 2208988800


def stamp(unix):
    return struct.pack(">II", (int(unix) + NTP_EPOCH) & 0xffffffff, int((unix % 1) * 2**32))


class Server:
    """One UDP socket on 127.0.0.1 that answers each question with ANSWER(question bytes, now) -> list of packets."""
    def __init__(self, answer):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0)); self.sock.settimeout(0.1)
        self.port = self.sock.getsockname()[1]
        self.answer, self.asked, self.stop = answer, [], False
        self.thread = threading.Thread(target=self.run); self.thread.start()

    def run(self):
        while not self.stop:
            try:
                question, client = self.sock.recvfrom(512)
            except socket.timeout:
                continue
            self.asked.append(question)
            for packet in self.answer(question, time.time()):
                self.sock.sendto(packet, client)

    def close(self):
        self.stop = True; self.thread.join(); self.sock.close()


def reply(question, now, offset=0.0, mode=4, stratum=2, nonce=None):
    """A server's packet: its clock is OFFSET seconds ahead of this host's."""
    first = bytes([(4 << 3) | mode, stratum, 0, 0]) + bytes(20)
    return first + (nonce if nonce is not None else question[40:48]) + stamp(now + offset) + stamp(now + offset)


class Tool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-sntp-")
        cls.binary = Path(cls.build.name) / "flip-nitz"
        subprocess.run(["cc", "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", "-o", str(cls.binary),
                        str(HERE / "flip-nitz.c"), str(HERE / "nitz.c"), str(HERE / "sntp.c")], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-sntp-root-"); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); (self.root / "etc/flip").mkdir(parents=True)
        os.symlink("/usr/share/zoneinfo/Etc/UTC", self.root / "etc/localtime")

    def serve(self, answer):
        server = Server(answer); self.addCleanup(server.close)
        return server

    def ask(self, server, *more, address="127.0.0.1"):
        port = ["--sntp-port", str(server.port)] if server else []
        done = subprocess.run([str(self.binary), "--root", str(self.root), "--boot-ms", "600000", "--sntp", address, *port, *more],
                              capture_output=True, text=True, timeout=30)
        fields = dict(part.split("=", 1) for part in done.stdout.split()) if done.stdout.strip() else {}
        return done.returncode, fields, done.stderr

    def test_a_believed_answer_reaches_the_clocks_only_when_it_may(self):
        server = self.serve(lambda q, now: [reply(q, now, offset=90)])
        code, out, _ = self.ask(server)                                      # asked only: nothing applied
        self.assertEqual(code, 0); self.assertEqual((out["clock"], out["rtc"], out["zone"], out["tz"]), ("kept", "-", "-", "kept"))
        self.assertAlmostEqual(int(out["time"]), time.time() + 90, delta=2)  # the server's time, not ours
        question = server.asked[0]
        self.assertEqual(len(question), 48); self.assertEqual(question[0], 0x23); self.assertEqual(question[1:40], bytes(39))
        code, out, err = self.ask(server, "--apply", "--rtc", "/dev/null")   # applied: it reaches the hardware clock path
        self.assertEqual((code, out["rtc"]), (1, "failed")); self.assertIn("/dev/null", err)
        self.assertNotEqual(server.asked[0][40:48], server.asked[1][40:48])  # a new random number each time

    def test_telephony_time_comes_first(self):
        server = self.serve(lambda q, now: [reply(q, now, offset=90)])
        given = subprocess.run([str(self.binary), "--apply", "--root", str(self.root), "--boot-ms", "590000", "--mcc", "311", "26/11/20,20:04:05-20,0"],
                               capture_output=True, text=True)
        self.assertEqual(given.returncode, 0, given.stderr)
        code, out, _ = self.ask(server, "--apply", "--rtc", "/dev/null")
        self.assertEqual((code, out["clock"], out["rtc"]), (0, "telephony", "-"))          # never reached the clocks
        (self.root / "run/flip/nitz-last").write_text("590000 311 -\n")                    # a country only: no telephony time
        code, out, _ = self.ask(server, "--apply", "--rtc", "/dev/null")
        self.assertEqual((code, out["rtc"]), (1, "failed"))
        (self.root / "run/flip/nitz-last").write_text("590000 311 26/11/20,20:04:05-20,0\n")
        done = subprocess.run([str(self.binary), "--root", str(self.root), "--boot-ms", str(590000 + 25 * 3600000), "--apply", "--rtc", "/dev/null",
                               "--sntp", "127.0.0.1", "--sntp-port", str(server.port)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 1, done.stdout)                                  # a telephony time older than a day no longer counts

    def test_automatic_time_off(self):
        server = self.serve(lambda q, now: [reply(q, now, offset=90)])
        (self.root / "etc/flip/auto_time").write_text("0\n")
        code, out, _ = self.ask(server, "--apply", "--rtc", "/dev/null")
        self.assertEqual((code, out["clock"], out["rtc"]), (0, "off", "-"))

    def test_no_believable_answer(self):
        silent = self.serve(lambda q, now: [])
        started = time.monotonic()
        code, out, err = self.ask(silent, "--apply", "--rtc", "/dev/null")
        self.assertEqual((code, out["time"], out["rtc"]), (3, "-", "-")); self.assertIn("no network time server answered", err)
        self.assertTrue(2.5 < time.monotonic() - started < 6)                              # it waited its three seconds, no more
        for bad in (lambda q, now: [reply(q, now, mode=3)], lambda q, now: [reply(q, now, stratum=0)],
                    lambda q, now: [reply(q, now, nonce=bytes(8))], lambda q, now: [reply(q, now, offset=-10 * 365 * 86400)],
                    lambda q, now: [b"short"]):
            code, out, _ = self.ask(self.serve(bad), "--apply", "--rtc", "/dev/null")
            self.assertEqual((code, out["rtc"]), (3, "-"))

    def test_a_forged_answer_does_not_end_the_wait_and_the_next_server_is_asked(self):
        server = self.serve(lambda q, now: [reply(q, now, offset=5000, nonce=bytes(8)), reply(q, now, offset=42)])
        code, out, _ = self.ask(server)
        self.assertEqual(code, 0); self.assertAlmostEqual(int(out["time"]), time.time() + 42, delta=2)
        silent, good = self.serve(lambda q, now: []), self.serve(lambda q, now: [reply(q, now, offset=7)])
        # two servers on one fixture port are not possible; the second address is asked when the first is not one
        code, out, err = self.ask(good, "--sntp", "127.0.0.1", address="::1")              # nobody on ::1: refused or silent, then 127.0.0.1
        self.assertEqual(code, 0, err); self.assertAlmostEqual(int(out["time"]), time.time() + 7, delta=2)
        self.assertEqual(silent.asked, [])

    def test_refused_input(self):
        server = self.serve(lambda q, now: [reply(q, now)])
        self.assertEqual(self.ask(server, address="pool.ntp.org")[0], 2)                   # names are the caller's to resolve
        self.assertEqual(self.ask(server, "--mcc", "311")[0], 2)
        self.assertEqual(self.ask(server, "--replay")[0], 2)
        done = subprocess.run([str(self.binary), "--sntp", "127.0.0.1", "--sntp-port", "5"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 2); self.assertIn("fixtures", done.stderr)       # the port is for fixtures only


if __name__ == "__main__":
    unittest.main()

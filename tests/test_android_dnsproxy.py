"""android-shim's dnsproxyd (build/tools/android-dnsproxy.h): name lookups for stock (bionic) programs, answered as
stock netd's DnsProxyListener does. android-shim built for the host, run on temporary folders; a client speaks
bionic's side of the protocol. Offline: localhost and numeric addresses only."""
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
AF_INET, SOCK_STREAM, AI_NUMERICHOST, B_EAI_NONAME, B_EAI_FAIL = 2, 1, 4, 8, 4


class DnsProxy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="dnsproxy-")
        d = Path(cls.tmp.name)
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter", "-Wno-sign-compare",
                        "-o", str(d / "shim"), str(ROOT / "build/tools/android-shim.c"), "-pthread"], check=True)
        (d / "props").write_text("")
        cls.shim = subprocess.Popen([str(d / "shim"), str(d / "sock"), str(d / "props")], stdout=subprocess.DEVNULL)
        cls.path = d / "sock" / "dnsproxyd"
        deadline = time.time() + 10
        while not cls.path.exists() and time.time() < deadline:
            time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        cls.shim.terminate(); cls.shim.wait(timeout=10)
        cls.tmp.cleanup()

    def ask(self, request):
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(10)
            s.connect(str(self.path))
            s.sendall(request.encode() + b"\0")
            data = b""
            while chunk := s.recv(4096):
                data += chunk
        code, rest = data[:4], data[4:]
        self.assertEqual(code[3:], b"\0")
        return int(code[:3]), rest

    def addresses(self, rest):
        out = []
        while True:
            more, = struct.unpack(">I", rest[:4]); rest = rest[4:]
            if not more:
                self.assertEqual(rest, b""); return out
            flags, family, socktype, protocol, length = struct.unpack(">5I", rest[:20]); rest = rest[20:]
            addr, rest = rest[:length], rest[length:]
            name_length, = struct.unpack(">I", rest[:4]); rest = rest[4 + name_length:]
            out.append((family, socktype, addr))

    def test_localhost(self):
        code, rest = self.ask(f"getaddrinfo localhost ^ 0 {AF_INET} {SOCK_STREAM} 0 0")
        self.assertEqual(code, 222)
        found = self.addresses(rest)
        self.assertTrue(found)
        family, socktype, addr = found[0]
        self.assertEqual((family, socktype), (AF_INET, SOCK_STREAM))
        self.assertEqual(socket.inet_ntoa(addr[4:8]), "127.0.0.1")

    def test_numeric_with_service(self):
        code, rest = self.ask(f"getaddrinfo 192.0.2.7 443 {AI_NUMERICHOST} {AF_INET} {SOCK_STREAM} 0 0")
        self.assertEqual(code, 222)
        family, socktype, addr = self.addresses(rest)[0]
        self.assertEqual(struct.unpack(">H", addr[2:4])[0], 443)
        self.assertEqual(socket.inet_ntoa(addr[4:8]), "192.0.2.7")

    def test_a_failure_carries_bionics_error_number(self):
        code, rest = self.ask(f"getaddrinfo not-a-number ^ {AI_NUMERICHOST} {AF_INET} 0 0 0")
        self.assertEqual(code, 401)
        self.assertEqual(struct.unpack(">I", rest)[0], B_EAI_NONAME)          # glibc's would be -2

    def test_other_commands_fail_at_once(self):
        code, rest = self.ask("gethostbyaddr 1 2 3")
        self.assertEqual((code, struct.unpack(">I", rest)[0]), (500, B_EAI_FAIL))

    def test_a_stalled_caller_does_not_hold_the_others(self):
        with socket.socket(socket.AF_UNIX) as stalled:
            stalled.connect(str(self.path))
            stalled.sendall(b"getaddrinfo local")                        # never finished
            started = time.time()
            code, _ = self.ask(f"getaddrinfo localhost ^ 0 {AF_INET} {SOCK_STREAM} 0 0")
            self.assertEqual(code, 222)
            self.assertLess(time.time() - started, 1.5)
            stalled.settimeout(5)
            self.assertEqual(stalled.recv(16), b"")                       # dropped after its 2 s


if __name__ == "__main__":
    unittest.main()

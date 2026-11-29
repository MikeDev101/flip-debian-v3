#!/usr/bin/env python3
"""Real rescue Busybox producer deadlines, under ARM emulation, host only."""
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import socket
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[3]
BUSYBOX = ROOT / "build/busybox.static"


class BusyboxProducerDeadline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qemu = shutil.which("qemu-arm")
        if not cls.qemu or not BUSYBOX.is_file():
            raise unittest.SkipTest("actual rescue Busybox and qemu-arm required")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="flip-busybox-deadline-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        for applet in ("timeout", "nc", "head", "dd"):
            wrapper = self.bin / applet
            wrapper.write_text("#!/bin/sh\nexec " + shlex.join(
                [self.qemu, str(BUSYBOX), applet]) + ' "$@"\n')
            wrapper.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.bin) + os.pathsep + os.defpath)
        self.output = self.root / "received"
        self.result = self.root / "result"
        with socket.socket() as reservation:
            reservation.bind(("127.0.0.1", 0))
            self.port = reservation.getsockname()[1]

    @staticmethod
    def live_members(group):
        members = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                stat = (entry / "stat").read_text()
                fields = stat[stat.rfind(")") + 2:].split()
                if fields[0] != "Z" and int(fields[2]) == group and int(fields[3]) == group:
                    members.append(int(entry.name))
            except (OSError, ValueError, IndexError):
                continue
        return members

    def start(self, expected, deadline=1, hello=None):
        action = 'rc=$?; printf "%s\\n" "$rc" > ' + shlex.quote(str(self.result))
        source = Path(os.environ.get("FLIP_STAGE1_PIPELINE_SOURCE",
                                     ROOT / "tools/install-stage1-android.sh"))
        lines = [line for line in source.read_text().splitlines()
                 if "nc -l -p 5555 | head" in line]
        self.assertEqual(len(lines), 1, "production producer pipeline is not uniquely identifiable")
        # The installer stores this line in a Bash double-quoted body string.
        # Only $, `, ", backslash and newline are escaped within that context.
        pipeline = re.sub(r'\\([$`"\\\n])', lambda match: "" if match[1] == "\n" else match[1], lines[0])
        greeting = b"control" if hello is None else hello
        self.assertRegex(greeting, rb"^[A-Za-z0-9._:-]*$")
        for variable, value in (("$hello", greeting.decode("ascii")),
                                ("$sz", str(expected)), ("$seek", "0"),
                                ("$target", shlex.quote(str(self.output)))):
            self.assertIn(variable, pipeline)
            pipeline = pipeline.replace(variable, value)
        pipeline = pipeline.replace("-p 5555", f"-p {self.port}")
        # Preserve the production timeout's presence/absence. In particular,
        # do not silently add it back when exercising a broken candidate.
        pipeline = re.sub(r"\btimeout -k [0-9]+ (?:[0-9]+|\$receive_s) (?=nc\b)",
                          f"timeout -k 1 {deadline} ", pipeline)
        self.assertNotIn("$", pipeline, "unsubstituted installer variable in the producer pipeline")
        body = ("set -eu\nset -o pipefail\n"
                "trap " + shlex.quote(action) + " EXIT\n" +
                pipeline + "\n")
        self.process = subprocess.Popen(
            [self.qemu, str(BUSYBOX), "sh", "-c", body], env=self.env,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, start_new_session=True)
        self.addCleanup(self.stop)
        return self.process

    def stop(self):
        if self.process.poll() is None or self.live_members(self.process.pid):
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.process.communicate(timeout=5)

    def connect(self):
        deadline = time.monotonic() + 2
        while True:
            try:
                client = socket.create_connection(("127.0.0.1", self.port), timeout=1)
                self.addCleanup(client.close)
                return client
            except ConnectionRefusedError:
                if self.process.poll() is not None or time.monotonic() >= deadline:
                    self.fail("actual Busybox listener did not start")
                time.sleep(.01)

    def finished(self):
        try:
            stdout, stderr = self.process.communicate(timeout=7)
        except subprocess.TimeoutExpired:
            self.fail("production producer pipeline did not reach its shortened deadline")
        self.assertTrue(self.result.exists(), (stdout, stderr))
        # Busybox timeout has its own watcher. Give it one tick to observe
        # the producer's normal exit, then prove no live pipeline is orphaned.
        deadline = time.monotonic() + 2
        while self.live_members(self.process.pid) and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertEqual(self.live_members(self.process.pid), [],
                         "deadline left live processes in the writer session")
        return int(self.result.read_text())

    def test_no_peer_deadline_reaps_pipeline_and_reports_failure(self):
        self.start(32)
        self.assertNotEqual(self.finished(), 0)
        self.assertNotEqual(self.process.returncode, 0)

    def test_stalled_partial_peer_deadline_reaps_pipeline(self):
        self.start(32)
        client = self.connect()
        client.sendall(b"prefix")
        self.assertNotEqual(self.finished(), 0)
        self.assertEqual(self.output.read_bytes(), b"prefix")

    def test_successful_exact_transfer_control(self):
        data = bytes(range(256)) * 256
        self.start(len(data), deadline=4)
        client = self.connect()
        client.sendall(data)
        client.shutdown(socket.SHUT_WR)
        while client.recv(4096):
            pass
        self.assertEqual(self.finished(), 0)
        self.assertEqual(self.process.returncode, 0)
        self.assertEqual(self.output.read_bytes(), data)

    def test_greeting_pipe_eof_keeps_input_open_for_exact_transfer(self):
        data = bytes(range(256)) * 256
        hello = b"FLIP-STAGE1-proof:super:65536"
        self.start(len(data), deadline=4, hello=hello)
        client = self.connect()
        greeting = b""
        while not greeting.endswith(b"\n"):
            byte = client.recv(1)
            self.assertTrue(byte, "Busybox nc closed before the transfer greeting")
            greeting += byte
        self.assertEqual(greeting, hello + b"\n")
        # printf has finished and closed nc's stdin. Its socket must still
        # accept the image in the other direction after that half-close.
        client.sendall(data)
        client.shutdown(socket.SHUT_WR)
        while client.recv(4096):
            pass
        self.assertEqual(self.finished(), 0)
        self.assertEqual(self.process.returncode, 0)
        self.assertEqual(self.output.read_bytes(), data)


if __name__ == "__main__":
    unittest.main(verbosity=2)

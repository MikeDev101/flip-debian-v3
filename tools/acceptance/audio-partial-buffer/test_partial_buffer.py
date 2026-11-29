#!/usr/bin/env python3
"""Host-only contract checks against the real daemon and its fake HAL.

Nonzero means a contract failed, including on the known-broken baseline.
No handset access, deployed binaries, or production sources are changed.
"""
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent


def wait_for(predicate, timeout=1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(.005)
    return bool(predicate())


class PartialBuffer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-partial-build-")
        cls.addClassCleanup(cls.build.cleanup)
        build = Path(cls.build.name)
        # Copy source plus its relative header so later integration edits cannot
        # alter the binary this run is exercising.
        source = build / "build/tools/flip-audiod.c"
        source.parent.mkdir(parents=True)
        shutil.copy2(os.environ.get("FLIP_AUDIO_REVIEW_SOURCE",
                                  ROOT / "build/tools/flip-audiod.c"), source)
        for header in (ROOT / "build/tools").glob("*.h"):
            shutil.copy2(header, source.parent / header.name)
        includes = build / "tools/platform/settings"
        shutil.copytree(ROOT / "tools/platform/settings", includes)
        nitz = build / "tools/telephony/nitz"      # the ringback's country table (flip-audiod-ringback.h)
        nitz.mkdir(parents=True)
        shutil.copy2(ROOT / "tools/telephony/nitz/mcc_iso.h", nitz)
        cls.binary = build / "flip-audiod"
        subprocess.run([
            "cc", "-DFLIP_AUDIO_HOST_TEST", "-O2", "-Wall", "-Wextra",
            "-Werror", "-pthread", str(source), str(HERE / "read_marker.c"),
            "-Wl,--wrap=read,--wrap=__read_chk", "-o", str(cls.binary),
        ], check=True)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-partial-")
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.path = self.root / "audio.sock"
        self.marker = self.root / "read.marker"
        self.standby = self.root / "standby"
        self.pcm = self.root / "pcm"
        (self.root / "volume").write_text("100\n")
        env = dict(os.environ,
                   FLIP_AUDIO_SOCK=str(self.path),
                   FLIP_DEVICE_DIR=str(self.root / "state"),
                   FLIP_AUDIO_TEST_PCM=str(self.pcm),
                   FLIP_AUDIO_TEST_HAL=str(self.root / "hal"),
                   FLIP_AUDIO_TEST_STANDBY=str(self.standby),
                   FLIP_AUDIO_PCM_READ_MARKER=str(self.marker),
                   FLIP_AUDIO_QUIET=str(self.root / "quiet"),
                   FLIP_AUDIO_VOLUME_CONFIG=str(self.root / "volume"),
                   FLIP_AUDIO_PAUSE_MS="300")
        self.process = subprocess.Popen([str(self.binary)], env=env,
                                        stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL)
        self.addCleanup(self.stop_daemon)
        self.assertTrue(wait_for(self.path.exists, 3), "daemon did not start")
        self.assertIsNone(self.process.poll())

    def stop_daemon(self):
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)
                self.fail("daemon would not terminate")

    def connect(self):
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(1)
        self.addCleanup(client.close)
        client.connect(str(self.path))
        return client

    def request(self, command):
        client = self.connect()
        client.sendall(command.encode() + b"\n")
        client.shutdown(socket.SHUT_WR)
        return self.finished(client)

    @staticmethod
    def finished(client):
        chunks = []
        while True:
            chunk = client.recv(4096)
            if not chunk:
                return b"".join(chunks)
            chunks.append(chunk)

    def stream(self):
        client = self.connect()
        client.sendall(b"G:0 stream 48000 2\n")
        ready = b""
        while not ready.endswith(b"\n"):
            chunk = client.recv(1)
            self.assertTrue(chunk, "stream closed before READY")
            ready += chunk
        self.assertRegex(ready, rb"^READY [1-9][0-9]*\n$")
        return client, ready.split()[1].decode()

    def paused(self, prefix=b""):
        client, generation = self.stream()
        if prefix:
            client.sendall(prefix)
            self.assertTrue(wait_for(self.marker.exists), "PCM prefix not read")
        self.assertEqual(self.request(f"G:{generation} stream-pause"), b"OK\n")
        return client

    def test_pause_before_pcm_enters_standby_and_expires(self):
        client = self.paused()
        self.assertTrue(wait_for(self.standby.exists), "HAL did not enter standby")
        self.assertEqual(self.finished(client), b"ERROR pause timeout\n")

    def test_pause_after_prefix_enters_standby(self):
        self.paused(b"\x01\x02\x03\x04")
        self.assertTrue(wait_for(self.standby.exists),
                        "accepted Pause never put HAL in standby after partial PCM")

    def test_pause_after_prefix_honors_deadline(self):
        client = self.paused(b"\x01\x02\x03\x04")
        try:
            answer = self.finished(client)
        except socket.timeout:
            self.fail("300 ms pause deadline ignored after partial PCM (waited 1 s)")
        self.assertEqual(answer, b"ERROR pause timeout\n")

    def test_aligned_short_eof_control(self):
        client, _ = self.stream()
        data = b"\x01\x02\x03\x04"
        client.sendall(data)
        client.shutdown(socket.SHUT_WR)
        answer = self.finished(client).splitlines()
        self.assertRegex(answer[0], rb"^PLAYING [0-9]+$")
        self.assertEqual(answer[1:], [b"OK"])
        self.assertEqual(self.pcm.read_bytes(), data)

    def test_resume_preserves_prefix_and_following_pcm(self):
        client, generation = self.stream()
        prefix = b"\x01\x02\x03\x04"
        client.sendall(prefix)
        self.assertTrue(wait_for(self.marker.exists), "PCM prefix not read")
        self.assertEqual(self.request(f"G:{generation} stream-pause"), b"OK\n")
        self.assertEqual(self.request(f"G:{generation} stream-resume"), b"OK\n")
        following = bytes(range(256)) * 7 + bytes(range(124))
        self.assertEqual(len(prefix + following), 1920)
        client.sendall(following)
        client.shutdown(socket.SHUT_WR)
        answer = self.finished(client).splitlines()
        self.assertRegex(answer[0], rb"^PLAYING [0-9]+$")
        self.assertEqual(answer[1:], [b"OK"])
        self.assertEqual(self.pcm.read_bytes(), prefix + following)

    def test_incomplete_frame_eof_is_not_success(self):
        client, _ = self.stream()
        client.sendall(b"\x01\x02\x03\x04\x05")
        client.shutdown(socket.SHUT_WR)
        answer = self.finished(client).splitlines()
        self.assertTrue(answer and answer[-1].startswith(b"ERROR "),
                        "daemon reported success after dropping a trailing PCM byte")


if __name__ == "__main__":
    unittest.main(verbosity=2)

#!/usr/bin/python3 -B
"""Host tests of the audio service's incoming ring and its ownership against every other sound. Builds
build/tools/flip-audiod.c with its fake HAL. SPS_AUDIOD=<file.c> tests that file instead (run_mutations.py passes
mutated copies)."""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import runpy
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import wave

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SEND = runpy.run_path(str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-audio-native"))["send"]   # the real client: it passes the file a request names
CLIENT = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-audio-native"
BOUND_MS = 400                       # the host build's ring bound (production: 120 s, checked in the source)


def source(work):
    return Path(os.environ.get("SPS_AUDIOD") or ROOT / "build/tools/flip-audiod.c")


def copy_with_headers(path, tree):
    """Copy a C source and the local headers it includes (relative to it) into TREE at the same paths."""
    (tree / path).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / path, tree / path)
    for header in re.findall(r'^#include "([^"]+)"', (ROOT / path).read_text(), re.M):
        relative = os.path.normpath(Path(path).parent / header)
        copy_with_headers(relative, tree)


def wav(path, seconds, rate=48000):
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1); file.setsampwidth(2); file.setframerate(rate)
        file.writeframes(b"\x10\x00" * int(rate * seconds))
    return path


def drain(s, timeout=3):
    s.settimeout(timeout); reply = b""
    while part := s.recv(4096):
        reply += part
    return reply


class Ring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="sps-")
        cls.source = source(cls.build.name)
        cls.binary = Path(cls.build.name) / "flip-audiod"
        subprocess.run(["cc", "-DFLIP_AUDIO_HOST_TEST", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        "-I", str(cls.source.parent), "-o", str(cls.binary), str(cls.source)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="sps-run-")
        d = Path(self.directory.name)
        self.path = d / "audio.sock"; self.hal = d / "hal.log"; self.quiet = d / "quiet"; self.silenced = d / "silenced"
        self.env = dict(os.environ, FLIP_AUDIO_SOCK=str(self.path), FLIP_DEVICE_DIR=str(d / "state"),
                        FLIP_AUDIO_TEST_STANDBY=str(d / "standby"), FLIP_AUDIO_TEST_HAL=str(self.hal),
                        FLIP_AUDIO_QUIET=str(self.quiet), FLIP_AUDIO_TEST_SILENCED=str(self.silenced),
                        FLIP_AUDIO_VOLUME_CONFIG=str(d / "volume"), FLIP_AUDIO_RING_MS=str(BOUND_MS))
        self.process = subprocess.Popen([self.binary], env=self.env)
        deadline = time.monotonic() + 5
        while not self.path.exists():
            self.assertIsNone(self.process.poll()); self.assertLess(time.monotonic(), deadline); time.sleep(.01)
        self.tone = wav(d / "ring.wav", .05)         # far shorter than every wait below: still busy means looping
        self.short = wav(d / "short.wav", .05)
        self.long = wav(d / "long.wav", 4, 16000)

    def tearDown(self):
        self.process.terminate(); self.process.wait(timeout=5)
        self.assertEqual(self.process.returncode, 0)
        self.directory.cleanup()

    def connect(self):
        s = socket.socket(socket.AF_UNIX); s.settimeout(5); s.connect(str(self.path)); return s

    def request(self, command):
        with self.connect() as s:
            SEND(s, command); s.shutdown(socket.SHUT_WR)
            return drain(s, 5)

    def background(self, command):
        s = self.connect(); SEND(s, command); time.sleep(.08); return s

    def trace(self):
        return self.hal.read_text().splitlines() if self.hal.exists() else []

    def ring(self):
        self.assertEqual(self.request(f"ring {self.tone}"), b"OK\n")

    def ringing(self):
        """The ring worker is alive: a preview is skipped as busy and the ring's stream is still open."""
        streams = self.trace()
        return streams.count("open_stream 2") > streams.count("close_stream 2") and \
            self.request(f"preview {self.short}") == b"SKIPPED audio busy\n"

    def wait_ended(self, limit, closed=None):
        """The ring's stream closes within LIMIT seconds (CLOSED: the loudspeaker closes counted before)."""
        deadline = time.monotonic() + limit
        while time.monotonic() < deadline:
            streams = self.trace()
            if streams.count("close_stream 2") > closed if closed is not None else \
                    streams.count("open_stream 2") == streams.count("close_stream 2"):
                return True
            time.sleep(.02)
        return False

    # Ring alone: loops, and each stop trigger ends it.
    def test_ring_loops_until_each_stop_trigger(self):
        for trigger in ("stop", "ring-stop", "idle", "call-idle", "call receiver", "call speaker"):
            with self.subTest(trigger=trigger):
                self.ring()
                time.sleep(.25)                       # five times the file: only a loop is still playing
                self.assertTrue(self.ringing())
                closed = self.trace().count("close_stream 2")
                self.assertEqual(self.request(trigger), b"OK\n")
                self.assertTrue(self.wait_ended(.5, closed), self.trace())
                if trigger.startswith("call "):
                    self.assertEqual(self.request(f"notify {self.short}"), b"SKIPPED call in progress\n")
                    self.assertEqual(self.request("idle"), b"OK\n")
                self.assertEqual(self.request(f"notify {self.short}"), b"OK\n")    # nothing left holding audio

    def test_ring_ends_by_itself_at_the_bound_and_can_ring_again(self):
        self.ring()
        time.sleep(BOUND_MS / 2000)
        self.assertTrue(self.ringing())
        self.assertTrue(self.wait_ended(BOUND_MS / 1000 + 1), self.trace())        # no command: the bound ended it
        self.assertEqual(self.request(f"play {self.short}"), b"OK\n")              # the ring no longer holds audio
        self.ring()
        self.assertTrue(self.ringing())
        self.assertEqual(self.request("ring-stop"), b"OK\n")

    def test_production_bound_is_120_seconds(self):
        text = self.source.read_text()
        start = text.index("static long long ring_limit_ms(void)")
        body = text[start:text.index("}", text.index("#endif", start))]
        self.assertIn("return 120000;", body)
        self.assertIn("now_ms() + ring_limit_ms()", text)

    def test_ring_refused_without_opening_audio(self):
        cases = ((self.quiet, b"SKIPPED quiet\n"), (self.silenced, b"SKIPPED silenced\n"))
        for marker, expected in cases:
            with self.subTest(marker=marker.name):
                marker.touch()
                self.assertEqual(self.request(f"ring {self.tone}"), expected)
                marker.unlink()
        self.assertEqual(self.request("volume 0"), b"OK\n")
        self.assertEqual(self.request(f"ring {self.tone}"), b"SKIPPED volume muted\n")
        self.assertEqual(self.request("ring"), b"SKIPPED volume muted\n")
        self.assertNotIn("open_stream 2", self.trace())
        self.assertEqual(self.request("volume 40"), b"OK\n")
        self.assertEqual(self.request("call receiver"), b"OK\n")
        opened = self.trace().count("open_stream 2")
        self.assertEqual(self.request(f"ring {self.tone}"), b"ERROR call in progress\n")
        self.assertEqual(self.trace().count("open_stream 2"), opened)

    def test_bad_ring_file_falls_back_to_the_tone_and_still_loops(self):
        bad = Path(self.directory.name) / "bad.wav"; bad.write_bytes(b"nope")
        self.assertEqual(self.request(f"ring {bad}"), b"OK\n")
        time.sleep(.3)
        self.assertTrue(self.ringing())
        self.assertEqual(self.request("ring-stop"), b"OK\n")

    # Ring active, then a later request: who is refused, who is skipped, who ends it.
    def test_later_sounds_and_recorder_are_refused_and_the_ring_continues(self):
        recording = Path(self.directory.name) / "voice.wav"
        self.ring()
        for command in (f"play {self.long}", f"playat 0 {self.long}", f"alert {self.long}", "tone",
                        f"record {recording}"):
            with self.subTest(command=command.split()[0]):
                self.assertEqual(self.request(command), b"ERROR ringing\n")
                self.assertTrue(self.ringing())
        self.assertEqual(recording.stat().st_size, 0)          # nothing recorded (the client removes a refused one)
        for command in (f"preview {self.short}", "preview", f"notify {self.short}"):
            with self.subTest(command=command.split()[0]):
                self.assertEqual(self.request(command), b"SKIPPED audio busy\n")
                self.assertTrue(self.ringing())
        self.assertEqual(self.trace().count("open_stream 2"), 1)                    # nothing else ever opened

    def test_routes_volume_and_media_controls_leave_the_ring(self):
        self.ring()
        for command, expected in (("route headphone", b"OK\n"), ("route receiver", b"OK\n"), ("route speaker", b"OK\n"),
                                  ("volume 30", b"OK\n"), ("pause", b"ERROR no playback\n"),
                                  ("resume", b"ERROR no playback\n"), ("media-stop", b"OK\n"),
                                  (f"ring {self.tone}", b"OK\n"), ("ring", b"OK\n")):
            with self.subTest(command=command):
                self.assertEqual(self.request(command), expected)
                self.assertTrue(self.ringing())
        self.assertIn(b"output=2 volume=30", self.request("status"))                 # the route was still stored
        self.assertEqual([line for line in self.trace() if "_stream" in line], ["open_stream 2"])   # never reopened
        self.quiet.touch()
        self.assertEqual(self.request("route speaker"), b"ERROR quiet mode\n")
        self.assertTrue(self.ringing())

    # Something else active, then the ring: the ring always starts and ends it.
    def test_ring_interrupts_media_voice_notes_alerts_previews_and_notify(self):
        for command in (f"play {self.long}", f"playat 0 {self.long}", f"alert {self.long}", f"preview {self.long}",
                        f"notify {self.long}", "tone"):
            with self.subTest(command=command.split()[0]), self.background(command) as earlier:
                if command.startswith("playat"):
                    self.assertTrue(earlier.recv(64).startswith(b"PLAYING "))
                self.ring()
                self.assertTrue(drain(earlier).endswith(b"ERROR playback cancelled\n"))
                self.assertTrue(self.ringing())
                self.assertEqual(self.request("ring-stop"), b"OK\n")

    def test_ring_interrupts_paused_media(self):
        with self.background(f"play {self.long}") as music:
            self.assertEqual(self.request("pause"), b"OK\n")
            self.ring()
            self.assertEqual(drain(music), b"ERROR playback cancelled\n")
            self.assertTrue(self.ringing())
            self.assertEqual(self.request("resume"), b"ERROR no playback\n")
            self.assertEqual(self.request("ring-stop"), b"OK\n")

    def test_ring_ends_a_recording_and_the_recording_is_kept(self):
        recording = Path(self.directory.name) / "voice.wav"
        with self.background(f"record {recording}") as recorder:
            self.assertTrue(recorder.recv(64).startswith(b"RECORDING "))
            time.sleep(.1)
            self.ring()
            self.assertTrue(drain(recorder).endswith(b"OK\n"))
            with wave.open(str(recording)) as saved:
                self.assertGreater(saved.getnframes(), 0)
            self.assertTrue(self.ringing())
            self.assertEqual(self.request("ring-stop"), b"OK\n")

    def test_notify_after_the_ring_and_ring_after_volume_returns(self):
        self.ring()
        self.assertEqual(self.request("ring-stop"), b"OK\n")
        self.assertEqual(self.request(f"notify {self.short}"), b"OK\n")
        self.assertEqual(self.request("volume 0"), b"OK\n")
        self.assertEqual(self.request(f"notify {self.short}"), b"SKIPPED quiet\n")
        self.assertEqual(self.request("volume 5"), b"OK\n")
        self.ring()
        self.assertTrue(self.ringing())
        self.assertEqual(self.request("stop"), b"OK\n")

    # Resources: 100 rings ended every way leave no thread, descriptor or memory behind.
    def test_no_thread_descriptor_or_memory_growth_over_100_rings(self):
        proc = Path(f"/proc/{self.process.pid}")
        def usage():
            rss = next(int(line.split()[1]) for line in (proc / "status").read_text().splitlines()
                       if line.startswith("VmRSS:"))
            return len(list((proc / "fd").iterdir())), len(list((proc / "task").iterdir())), rss
        self.ring(); self.assertEqual(self.request("stop"), b"OK\n")                   # warm up allocations
        fds, tasks, rss = usage()
        self.assertEqual(tasks, 1)
        for n in range(100):
            self.ring()
            if n % 4 == 3:
                self.assertTrue(self.wait_ended(BOUND_MS / 1000 + 1))                  # ended by the bound
            else:
                self.assertEqual(self.request(("stop", "ring-stop", "idle")[n % 4]), b"OK\n")
        self.assertEqual(self.request("stop"), b"OK\n")                                # joins a bound-ended worker
        after = usage()
        self.assertEqual(after[:2], (fds, tasks), after)
        self.assertLess(after[2] - rss, 512, after)                                    # KiB
        self.assertEqual(self.trace().count("open_stream 2"), 101)
        self.assertEqual(self.trace().count("close_stream 2"), 101)

    def test_client_reports_a_muted_ring_as_skipped(self):
        loader = importlib.machinery.SourceFileLoader("flip_audio_native", str(CLIENT))
        module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(module)
        module.SOCKET = str(self.path)
        def run(*arguments):
            saved = sys.argv; sys.argv = ["flip-audio-native", *arguments]
            try:
                with contextlib.redirect_stdout(io.StringIO()):
                    return module.main()
            finally:
                sys.argv = saved
        self.assertEqual(self.request("volume 0"), b"OK\n")
        self.assertEqual(run("ring", str(self.tone)), 2)
        self.assertEqual(self.request("volume 50"), b"OK\n")
        self.assertEqual(run("ring", str(self.tone)), 0)
        self.assertEqual(run("play", str(self.short)), 1)                              # refused while ringing
        self.assertEqual(run("ring-stop"), 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)

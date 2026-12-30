#!/usr/bin/env python3
"""Host test of the audio service's dial pad tones (`key`, build/tools/flip-audiod-keytone.h) with its fake HAL, which
keeps the samples: their frequencies are measured. Touches no phone. Not covered: the sound itself."""
import math
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile
import time
import unittest

SOURCE = Path(__file__).resolve().parents[3] / "build/tools/flip-audiod.c"
ROWS, COLUMNS = (697, 770, 852, 941), (1209, 1336, 1477)
KEYS = "123456789*0#"
RATE = 48000


def power(samples, hz):
    """Goertzel, as an amplitude."""
    w = 2 * math.pi * hz / RATE
    re, im = (sum(s * f(w * i) for i, s in enumerate(samples)) for f in (math.cos, math.sin))
    return 2 * math.hypot(re, im) / len(samples)


class KeyTones(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.build.cleanup)
        cls.binary = Path(cls.build.name) / "flip-audiod"
        subprocess.run(["cc", "-DFLIP_AUDIO_HOST_TEST", "-O1", "-g", "-fsanitize=address,undefined", "-Wall", "-Wextra", "-Werror",
                        "-pthread", "-o", cls.binary, SOURCE], check=True)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        d = self.d = Path(folder.name)
        self.path, self.hal, self.pcm = d / "sock", d / "hal", d / "pcm"
        self.start()

    def start(self):
        d = self.d
        self.process = subprocess.Popen([self.binary], stdout=subprocess.DEVNULL, env=dict(
            os.environ, FLIP_AUDIO_SOCK=str(self.path), FLIP_DEVICE_DIR=str(d / "state"), FLIP_AUDIO_TEST_HAL=str(self.hal),
            FLIP_AUDIO_TEST_PCM=str(self.pcm), FLIP_AUDIO_QUIET=str(d / "quiet"), FLIP_AUDIO_VOLUME_CONFIG=str(d / "volume")))
        for _ in range(500):
            if self.path.exists():
                break
            time.sleep(0.01)
        self.assertEqual(self.request("volume 50"), "OK\n")

    def tearDown(self):
        self.process.terminate()
        self.assertEqual(self.process.wait(5), 0)

    def request(self, command, wait=True):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(5)
        s.connect(str(self.path))
        s.sendall(command.encode() + b"\n")
        s.shutdown(socket.SHUT_WR)
        if not wait:
            self.addCleanup(s.close)
            return s
        with s:
            return b"".join(iter(lambda: s.recv(4096), b"")).decode()

    def opened(self):
        return self.hal.read_text().count("open_stream") if self.hal.exists() else 0

    def samples(self):
        data = self.pcm.read_bytes()
        return struct.unpack(f"<{len(data) // 2}h", data)

    def test_every_key_has_its_two_frequencies(self):
        for index, key in enumerate(KEYS):
            with self.subTest(key):
                self.pcm.unlink(missing_ok=True)
                self.assertEqual(self.request("key " + key), "OK\n")
                time.sleep(0.45)
                sound = self.samples()
                self.assertEqual(len(sound), 250 * 48)
                tone = sound[960:4800]
                loud = {hz for hz in ROWS + COLUMNS if power(tone, hz) > 1500}
                self.assertEqual(loud, {ROWS[index // 3], COLUMNS[index % 3]})
                self.assertFalse(any(sound[120 * 48:]), "silence behind the tone")
                self.assertLess(abs(sound[0]) + abs(sound[120 * 48 - 1]), 60, "no click")
        self.assertEqual(self.opened(), 1, "typed on, the output stays open")

    def test_a_key_press_clicks(self):
        self.assertEqual(self.request("key tick"), "OK\n")
        time.sleep(0.45)
        sound = self.samples()
        self.assertGreater(power(sound[:480], 1900), 1000)
        self.assertFalse(any(sound[10 * 48:]), "10 ms, then silence")
        self.pcm.unlink()
        self.request("key tick")
        self.request("key 5")                                     # the dial pad: its tone, not the click
        time.sleep(0.45)
        self.assertGreater(power(self.samples()[-250 * 48:][960:4800], COLUMNS[1]), 1500)
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.assertEqual(self.request("key tick"), "SKIPPED call in progress\n")

    def test_a_call_ends_with_its_tone(self):
        for how, waves in (("ended", ((0, 200, (400, 1200)),)), ("dropped", ((0, 100, (1400,)), (200, 300, (1200,))))):
            with self.subTest(how):
                self.assertEqual(self.request("call receiver"), "OK\n")
                self.pcm.unlink(missing_ok=True)
                self.assertEqual(self.request("call-idle " + how), "OK\n")
                left = self.samples()[::2]                       # it was heard to its end before the answer
                self.assertEqual(len(left), (waves[-1][1] + 140) * 48)
                for start, end, frequencies in waves:
                    for hz in (400, 1200, 1400):
                        (self.assertGreater if hz in frequencies else self.assertLess)(power(left[start * 48:end * 48], hz), 1000)
                self.assertFalse(any(left[waves[-1][1] * 48:]))
                self.assertIn("call=0", self.request("status"))
        self.pcm.unlink()
        self.assertEqual(self.request("call-idle ended"), "OK\n")
        self.assertFalse(self.pcm.exists(), "no call: nothing to say")
        self.assertEqual(self.request("call speaker"), "OK\n")
        (self.d / "quiet").touch()
        self.assertEqual(self.request("call-idle ended"), "OK\n")
        self.assertFalse(self.pcm.exists(), "nothing on the loudspeaker in quiet mode")

    def test_a_quick_next_key_takes_over(self):
        self.request("key 1")
        time.sleep(0.05)
        self.assertEqual(self.request("key 9"), "OK\n")
        time.sleep(0.45)
        self.assertLess(len(self.samples()), 400 * 48)
        self.assertGreater(power(self.samples()[-250 * 48:][960:4800], 1477), 1500)

    def test_the_output_stays_open_after_quick_typing(self):
        for key in "12345":
            self.request("key " + key)
            time.sleep(0.05)
        time.sleep(0.7)
        self.request("key 6")
        time.sleep(0.1)
        self.assertEqual(self.opened(), 1)

    def test_the_output_is_closed_and_opened_again(self):
        self.request("key 1")
        time.sleep(1.6)
        self.assertEqual(self.opened(), 1)
        self.assertIn("close_stream", self.hal.read_text())
        self.assertEqual(self.request("key 2"), "OK\n")
        time.sleep(0.1)
        self.assertEqual(self.opened(), 2)

    def test_keys_around_the_moment_it_closes(self):
        for wait in (1.02, 1.04, 1.05, 1.06, 1.08):
            self.pcm.unlink(missing_ok=True)
            self.assertEqual(self.request("key 5"), "OK\n")
            time.sleep(wait)
            self.assertEqual(self.request("key 6"), "OK\n")
            time.sleep(0.4)
            self.assertGreater(power(self.samples()[-250 * 48:][960:4800], 1477), 1500, wait)

    def test_what_plays_or_records_is_not_interrupted(self):
        with self.request("ring", wait=False):
            time.sleep(0.1)
            self.assertEqual(self.request("key 1"), "SKIPPED audio busy\n")
        self.request("ring-stop")
        self.assertEqual(self.request("key 1"), "OK\n")

    def test_anything_else_plays_over_an_open_key_output(self):
        self.request("key 1")
        started = time.monotonic()
        self.assertTrue(self.request("tone").endswith("OK\n"))
        self.assertLess(time.monotonic() - started, 1.6)

    def test_silent_when_it_must_be(self):
        (self.d / "quiet").touch()
        self.assertEqual(self.request("key 1"), "SKIPPED quiet\n")
        (self.d / "quiet").unlink()
        self.request("volume 0")
        self.assertEqual(self.request("key 1"), "SKIPPED volume muted\n")
        self.request("volume 50")

    def test_in_a_call_the_key_sounds_on_the_call_until_released(self):
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.pcm.unlink(missing_ok=True)
        self.assertEqual(self.request("key 5"), "OK\n")
        time.sleep(0.4)
        self.assertEqual(self.request("key off"), "OK\n")
        sound = self.samples()
        tone = sound[960:9600:2]                                  # stereo at 48 kHz: one channel
        loud = {hz for hz in ROWS + COLUMNS if power(tone, hz) > 1500}
        self.assertEqual(loud, {ROWS[4 // 3], COLUMNS[4 % 3]})
        self.assertGreater(len(sound), 2 * 300 * 48, "held, not a 120 ms beep")
        held = len(sound)
        time.sleep(0.3)
        self.assertLess(len(self.samples()) - held, 2 * 200 * 48, "it stops with the release")
        self.assertEqual(self.request("key off"), "OK\n", "a second release is harmless")

    def test_in_a_call_a_key_never_released_ends_by_itself(self):
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.pcm.unlink(missing_ok=True)
        self.assertEqual(self.request("key 1"), "OK\n")
        time.sleep(5.6)
        ended = len(self.samples())
        self.assertLess(ended, 2 * 5300 * 48)
        time.sleep(0.3)
        self.assertEqual(len(self.samples()), ended)

    def test_in_a_call_the_ringback_is_not_interrupted(self):
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.assertEqual(self.request("ringback 310"), "OK\n")
        self.assertEqual(self.request("key 1"), "SKIPPED call tone playing\n")
        self.assertEqual(self.request("key off"), "OK\n")
        self.request("ringback-stop")
        self.assertEqual(self.request("key 1"), "OK\n")

    def test_released_out_of_a_call_is_harmless(self):
        self.assertEqual(self.request("key off"), "OK\n")

    def test_a_stop_just_before_the_wait_is_not_missed(self):
        # poll() with the signal raised at its door: the moment that a real one hits now and then
        shim, plain = self.d / "shim.so", self.d / "plain"
        source = """#define _GNU_SOURCE
            #include <dlfcn.h>
            #include <poll.h>
            #include <signal.h>
            int poll(struct pollfd *f, nfds_t n, int t) {
                if (t == -1) raise(SIGTERM);
                return ((int (*)(struct pollfd *, nfds_t, int))dlsym(RTLD_NEXT, "poll"))(f, n, t);
            }"""
        subprocess.run(["cc", "-shared", "-fPIC", "-o", shim, "-xc", "-"], input=source, text=True, check=True)
        subprocess.run(["cc", "-DFLIP_AUDIO_HOST_TEST", "-pthread", "-o", plain, SOURCE], check=True)
        done = subprocess.Popen([plain], env=dict(os.environ, LD_PRELOAD=str(shim), FLIP_AUDIO_SOCK=str(self.d / "other"),
                                                  FLIP_DEVICE_DIR=str(self.d / "state2"), FLIP_AUDIO_QUIET=str(self.d / "quiet")))
        self.addCleanup(done.kill)
        self.assertEqual(done.wait(5), 0)

    def test_not_a_key(self):
        for bad in ("key A", "key 12", "key "):
            self.assertTrue(self.request(bad).startswith("ERROR"), bad)


if __name__ == "__main__":
    unittest.main()

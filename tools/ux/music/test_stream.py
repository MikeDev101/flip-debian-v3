#!/usr/bin/python3 -B
"""Music playback on the host: the daemon's `stream` owner (fake HAL) and flip-music
decoding synthetic files with the phone's own ARM flip-ffmpeg (qemu-user via binfmt).

    python3 -B tools/ux/music/test_stream.py [-v]          MUSIC_AUDIOD=<another flip-audiod.c>
What reaches the "speaker" is captured (FLIP_AUDIO_TEST_PCM) and compared with the file decoded on the host."""
import array
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import math
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import music_test_support as support

SECOND = 48000 * 4
STATIONS = str(support.ROOT / "tools/ux/radio/flip-stations")
LIVE_FFMPEG = os.environ.get("LIVE_FFMPEG") or shutil.which("ffmpeg")


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = support.temporary("music-stream-build-")
        cls.daemon_binary = support.build_daemon(cls.build.name)
        cls.helper = support.build_helper(cls.build.name)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.tmp = support.temporary("music-stream-")
        self.dir = Path(self.tmp.name)
        (self.dir / "volume").write_text("100\n")          # full gain: the captured samples are the decoded ones
        self.pcm = self.dir / "speaker.pcm"
        self.daemon = support.Daemon(self.daemon_binary, self.dir, {"FLIP_AUDIO_TEST_PCM": str(self.pcm),
                                                                    "FLIP_AUDIO_TEST_FAIL": str(self.dir / "fail")})

    def tearDown(self):
        self.assertEqual(self.daemon.close(), 0)
        self.tmp.cleanup()

    def stream(self, header=b"stream 48000 2\n"):
        s = self.daemon.connect()
        s.sendall(header)
        return s, support.read_line(s)

    def finish(self, s, timeout=10):
        s.settimeout(timeout)
        reply = b""
        try:
            while part := s.recv(4096):
                reply += part
        except ConnectionResetError:
            pass        # the daemon closed with our unread PCM still queued: its reply came first, then the reset
        s.close()
        return reply

    def wait_for(self, condition, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(.02)
        return condition()


class DaemonStream(Base):
    def test_plays_every_byte_then_reports(self):
        s, ready = self.stream()
        self.assertEqual(ready, b"READY\n")
        data = bytes(range(256)) * (SECOND // 256)
        started = time.monotonic()
        s.sendall(data); s.shutdown(socket.SHUT_WR)
        reply = self.finish(s)
        self.assertRegex(reply, rb"^PLAYING [0-9]+\nOK\n$")
        self.assertGreaterEqual(time.monotonic() - started, 0.9)       # paced by the output, not dumped
        self.assertEqual(self.pcm.read_bytes(), data)
        self.assertEqual(self.daemon.hal_lines(), ["open_stream 2", "close_stream 2"])

    def test_invalid_formats_open_nothing(self):
        self.assertEqual(self.daemon.request("stream"), b"ERROR invalid audio command\n")
        for header in ("stream 48000", "stream 7999 2", "stream 48001 2", "stream 48000 3", "stream 48000 0",
                       "stream 48000 2 x", "stream 48000 2x", "stream -1 2", "stream 48000 /tmp/x"):
            self.assertEqual(self.daemon.request(header), b"ERROR invalid stream format\n", header)
        self.assertEqual(self.daemon.hal_lines(), [])
        for header in (b"stream 8000 1\n", b"stream 48000 1\n", b"stream 44100 2\n"):
            s, ready = self.stream(header)
            self.assertEqual(ready, b"READY\n")
            s.shutdown(socket.SHUT_WR)
            self.assertEqual(self.finish(s), b"OK\n")            # nothing sent: nothing played, nothing broken

    def test_a_torn_last_frame_is_an_error_not_a_shift(self):
        """f9a9169: a stream that ends inside a frame is refused as an error, never shifted or called played."""
        s, _ = self.stream()
        s.sendall(b"\x01\x02\x03\x04" * 480 + b"\x05\x06\x07"); s.shutdown(socket.SHUT_WR)
        self.assertTrue(self.finish(s).endswith(b"ERROR playback failed\n"))
        self.assertEqual(self.pcm.read_bytes(), b"\x01\x02\x03\x04" * 480)   # the whole frames before it, unshifted

    def test_stream_controls_are_its_own(self):
        s, _ = self.stream()
        s.sendall(b"\0" * SECOND)
        self.assertTrue(support.read_line(s).startswith(b"PLAYING "))
        self.assertEqual(self.daemon.request("pause"), b"ERROR no playback\n")       # a voice-note pause
        self.assertEqual(self.daemon.request("resume"), b"ERROR no playback\n")
        self.assertEqual(self.daemon.request("media-stop"), b"OK\n")                 # a late voice-note stop
        self.assertEqual(self.daemon.request("alert-stop"), b"OK\n")
        self.assertEqual(self.daemon.request("ring-stop"), b"OK\n")
        self.assertIn(b"recording=0", self.daemon.request("status"))
        self.assertEqual(self.daemon.request("stream-pause"), b"OK\n")
        self.assertIn(b"paused=1", self.daemon.request("status"))
        self.assertTrue(self.wait_for(lambda: self.daemon.standby.exists()))         # the output idles while paused
        self.assertEqual(self.daemon.request("stream-resume"), b"OK\n")
        s.sendall(b"\0" * 1920)
        started = time.monotonic()
        self.assertEqual(self.daemon.request("stream-stop"), b"OK\n")
        self.assertEqual(self.finish(s), b"ERROR playback cancelled\n")
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(self.daemon.open_streams(), 0)
        self.assertEqual(self.daemon.request("stream-pause"), b"ERROR no playback\n")

    def test_a_client_that_sends_nothing_cannot_hold_the_speaker(self):
        s, _ = self.stream()                               # READY, then silence on a connection kept open
        time.sleep(.3)
        started = time.monotonic()
        self.assertEqual(self.daemon.request("call receiver"), b"OK\n")              # speech is never kept waiting
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(self.finish(s), b"ERROR playback cancelled\n")
        self.assertEqual(self.daemon.request("idle"), b"OK\n")
        s, _ = self.stream()
        started = time.monotonic()
        self.assertEqual(self.daemon.request("stop"), b"OK\n")
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(self.finish(s), b"ERROR playback cancelled\n")
        self.assertEqual(self.daemon.open_streams(), 0)

    def test_ring_and_call_win(self):
        s, _ = self.stream()
        s.sendall(b"\0" * SECOND)
        self.assertTrue(support.read_line(s).startswith(b"PLAYING "))
        self.assertEqual(self.daemon.request("ring"), b"OK\n")                       # the ring interrupts music
        self.assertEqual(self.finish(s), b"ERROR playback cancelled\n")
        s, ready = self.stream()
        self.assertEqual(ready, b"ERROR ringing\n")                                  # music cannot start over a ring
        self.assertEqual(self.daemon.request("call receiver"), b"OK\n")
        s, ready = self.stream()
        self.assertEqual(ready, b"ERROR call in progress\n")
        self.assertEqual(self.daemon.request("call-idle"), b"OK\n")
        s, ready = self.stream()
        self.assertEqual(ready, b"READY\n")                                          # after the call: music again
        s.shutdown(socket.SHUT_WR); self.finish(s)

    def test_voice_notes_and_music_replace_each_other(self):
        wav = support.synth(self.dir, "note.wav", 2, ["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"])
        s, _ = self.stream()
        s.sendall(b"\0" * SECOND)
        support.read_line(s)
        note = self.daemon.connect(); support.send(note, "playat 0 %s" % wav)
        self.assertTrue(support.read_line(note).startswith(b"PLAYING "))
        self.assertEqual(self.finish(s), b"ERROR playback cancelled\n")              # the newer sound wins
        s, ready = self.stream()
        self.assertEqual(ready, b"READY\n")
        self.assertEqual(self.finish(note), b"ERROR playback cancelled\n")
        self.assertEqual(self.daemon.request("notify %s" % wav), b"SKIPPED audio busy\n")   # never cuts music
        s.shutdown(socket.SHUT_WR); self.finish(s)

    def test_a_client_gone_ends_the_stream_and_frees_everything(self):
        start_fds, start_threads = self.daemon.descriptors(), self.daemon.threads()
        for i in range(30):
            s, _ = self.stream()
            s.sendall(b"\0" * 19200)
            if i % 3 == 0:
                s.close()                                  # the decoder and helper vanished
            elif i % 3 == 1:
                self.daemon.request("stream-stop"); s.close()
            else:
                self.daemon.request("stream-pause"); self.daemon.request("stop"); s.close()
        self.assertTrue(self.wait_for(lambda: self.daemon.open_streams() == 0))
        self.assertEqual(self.daemon.request("status")[-3:], b"OK\n")
        self.assertTrue(self.wait_for(lambda: self.daemon.threads() <= start_threads + 1))   # at most the last worker, finished
        self.assertLessEqual(self.daemon.descriptors(), start_fds)


def pcm(data):
    samples = array.array("h"); samples.frombytes(data[: len(data) // 2 * 2]); return samples


def reference(path, offset_ms=0):
    """The same file decoded on the host (x86 FFmpeg), 48 kHz stereo 16-bit: what the phone's decoder must match."""
    arguments = ["ffmpeg", "-v", "error", "-nostdin"] + (["-ss", "%.3f" % (offset_ms / 1000)] if offset_ms else []) + \
                ["-i", str(path), "-map", "0:a:0", "-ac", "2", "-ar", "48000", "-f", "s16le", "-c:a", "pcm_s16le", "-"]
    return subprocess.run(arguments, capture_output=True, check=True).stdout


def lag_ms(full, part, window=4800, search_ms=400, expected_ms=0):
    """Where `part` (left channel) starts inside `full`, in ms, found by normalised cross-correlation."""
    a, b = pcm(full)[::2], pcm(part)[::2]
    probe = b[2400:2400 + window]
    best, best_score = None, -2.0
    centre = expected_ms * 48 + 2400
    norm_b = math.sqrt(sum(x * x for x in probe)) or 1
    for start in range(max(0, centre - search_ms * 48), min(len(a) - window, centre + search_ms * 48), 4):
        segment = a[start:start + window]
        score = sum(x * y for x, y in zip(segment, probe)) / (norm_b * (math.sqrt(sum(x * x for x in segment)) or 1))
        if score > best_score:
            best, best_score = start, score
    # refine around the best coarse position, sample by sample
    for start in range(max(0, best - 4), min(len(a) - window, best + 5)):
        segment = a[start:start + window]
        score = sum(x * y for x, y in zip(segment, probe)) / (norm_b * (math.sqrt(sum(x * x for x in segment)) or 1))
        if score > best_score:
            best, best_score = start, score
    return (best - 2400) / 48.0, best_score


class Helper(Base):
    def play(self, path, offset=0, env=None, timeout=60):
        environment = dict(os.environ, FLIP_AUDIO_SOCK=str(self.daemon.socket), FLIP_FFMPEG=support.decoder(), FLIP_AUDIO_NATIVE="/bin/false")
        environment.update(env or {})
        done = subprocess.run([self.helper, "play", str(offset), str(path)], env=environment, capture_output=True,
                              text=True, timeout=timeout)
        lines = done.stdout.splitlines(keepends=True)
        if lines and lines[0].startswith("SESSION "):          # the daemon's generation, for correlation only
            done.stdout = "".join(lines[1:])
        return done

    def test_every_format_plays_whole_and_matches_the_host_decoder(self):
        results = {}
        for name, (extension, codec) in support.FORMATS.items():
            with self.subTest(format=name):
                path = support.synth(self.dir, "tone-" + name + extension, 3, codec, {"title": "Synthetic " + name})
                self.pcm.unlink(missing_ok=True)
                done = self.play(path)
                self.assertEqual(done.returncode, 0, done.stdout)
                self.assertRegex(done.stdout, r"^PLAYING [0-9]+\nOK\n$")
                heard, expected = self.pcm.read_bytes(), reference(path)
                self.assertLess(abs(len(heard) - len(expected)), SECOND // 20, (len(heard), len(expected)))   # within 50 ms
                lag, score = lag_ms(expected, heard)
                self.assertLess(abs(lag), 2, (lag, score))
                self.assertGreater(score, 0.98)
                results[name] = "%d bytes, lag %.2f ms, correlation %.4f" % (len(heard), lag, score)
        print("\n  formats: " + "; ".join("%s %s" % item for item in results.items()), file=sys.stderr)

    def test_seek_lands_where_asked(self):
        errors = {}
        for name, (extension, codec) in support.FORMATS.items():
            with self.subTest(format=name):
                path = support.synth(self.dir, "seek-" + name + extension, 6, codec)
                full = reference(path)
                for offset in (1000, 2500, 4321):
                    self.pcm.unlink(missing_ok=True)
                    done = self.play(path, offset)
                    self.assertEqual(done.returncode, 0, done.stdout)
                    lag, score = lag_ms(full, self.pcm.read_bytes(), expected_ms=offset)
                    self.assertGreater(score, 0.98)
                    errors.setdefault(name, []).append(lag - offset)
                    # docs/ui/music-player.md: ± 100 ms. A bare AC-3 file has no index: FFmpeg guesses the place from
                    # the bit rate (measured +371 ms), so only a gross error fails it here. WMA starts at a packet of its
                    # file, up to half a second early (measured -49 to -390 ms).
                    self.assertLess(abs(lag - offset), {"ac3": 1000, "wma": 500}.get(name, 100), (name, offset, lag))
        print("\n  seek error ms: " + "; ".join("%s %s" % (k, ",".join("%+.1f" % e for e in v)) for k, v in errors.items()), file=sys.stderr)

    def test_a_file_that_cannot_be_decoded(self):
        for name, content in (("garbage.mp3", b"not audio at all" * 100), ("empty.ogg", b""), ("video-only.m4a", None)):
            path = self.dir / name
            if content is None:
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=16x16:d=1", "-c:v", "mpeg4",
                                "-f", "mp4", str(path)], check=True)
            else:
                path.write_bytes(content)
            done = self.play(path, timeout=20)
            self.assertEqual((done.returncode, done.stdout), (3, "ERROR cannot decode\n"), name)
        self.assertEqual(self.daemon.open_streams(), 0)
        done = self.play(self.dir / "missing.mp3")
        self.assertEqual(done.returncode, 3)
        done = self.play(self.dir)                        # a folder
        self.assertEqual(done.returncode, 3)

    def test_a_truncated_file_plays_what_it_has(self):
        path = support.synth(self.dir, "cut.mp3", 4, support.FORMATS["mp3"][1])
        path.write_bytes(path.read_bytes()[: path.stat().st_size // 2])
        done = self.play(path)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertGreater(self.pcm.stat().st_size, SECOND)

    def test_seek_past_the_end_is_the_end(self):
        path = support.synth(self.dir, "short.ogg", 2, support.FORMATS["vorbis"][1])
        done = self.play(path, 9000)
        self.assertEqual((done.returncode, done.stdout), (0, "OK\n"))

    def start_helper(self, path, offset=0):
        environment = dict(os.environ, FLIP_AUDIO_SOCK=str(self.daemon.socket), FLIP_FFMPEG=support.decoder(), FLIP_AUDIO_NATIVE="/bin/false")
        process = subprocess.Popen([self.helper, "play", str(offset), str(path)], env=environment, stdout=subprocess.PIPE, text=True)
        line = process.stdout.readline()
        if line.startswith("SESSION "):
            line = process.stdout.readline()
        self.assertTrue(line.startswith("PLAYING "), line)
        children = Path("/proc/%d/task/%d/children" % (process.pid, process.pid)).read_text().split()
        return process, [int(c) for c in children]

    def gone(self, pid):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        status = Path("/proc/%d/stat" % pid).read_text().split()[2]
        return status == "Z"

    def test_a_ring_interrupts_and_the_decoder_goes(self):
        path = support.synth(self.dir, "long.mp3", 8, support.FORMATS["mp3"][1])
        process, decoders = self.start_helper(path)
        self.assertEqual(len(decoders), 1)
        started = time.monotonic()
        self.assertEqual(self.daemon.request("ring"), b"OK\n")
        out, _ = process.communicate(timeout=5)
        self.assertEqual((process.returncode, out), (2, "ERROR playback cancelled\n"))
        self.assertLess(time.monotonic() - started, 1.5)
        self.assertTrue(self.wait_for(lambda: self.gone(decoders[0])))
        self.assertEqual(self.daemon.request("ring-stop"), b"OK\n")

    def test_refused_during_a_call_without_decoding(self):
        path = support.synth(self.dir, "call.mp3", 2, support.FORMATS["mp3"][1])
        self.assertEqual(self.daemon.request("call receiver"), b"OK\n")
        done = self.play(path)
        self.assertEqual((done.returncode, done.stdout), (4, "ERROR call in progress\n"))
        self.assertEqual(self.daemon.request("call-idle"), b"OK\n")
        self.assertFalse(self.pcm.exists())

    def test_terminate_and_stream_stop_end_everything(self):
        path = support.synth(self.dir, "stop.ogg", 8, support.FORMATS["vorbis"][1])
        process, decoders = self.start_helper(path)
        self.assertEqual(self.daemon.request("stream-stop"), b"OK\n")    # what the interface sends, then SIGTERM
        process.send_signal(signal.SIGTERM)
        out, _ = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 2)
        self.assertTrue(self.wait_for(lambda: self.gone(decoders[0])))
        self.assertTrue(self.wait_for(lambda: self.daemon.open_streams() == 0))

    def test_a_paused_song_costs_no_decoder_time(self):
        path = support.synth(self.dir, "pause.m4a", 20, support.FORMATS["aac"][1])
        process, decoders = self.start_helper(path)
        time.sleep(1.5)                                   # the decoder fills the connection, then waits on it
        self.assertEqual(self.daemon.request("stream-pause"), b"OK\n")
        time.sleep(1.0)
        def cpu(pid):
            fields = Path("/proc/%d/stat" % pid).read_text().rsplit(")", 1)[1].split()
            return int(fields[11]) + int(fields[12])
        before = cpu(decoders[0]); time.sleep(3); after = cpu(decoders[0])
        self.assertLessEqual(after - before, 1, "decoder used CPU while paused")   # clock ticks (10 ms each)
        self.assertEqual(self.daemon.request("stream-resume"), b"OK\n")
        self.assertEqual(self.daemon.request("stream-stop"), b"OK\n")
        process.communicate(timeout=5)

    def test_no_audio_service(self):
        environment = {"FLIP_AUDIO_SOCK": str(self.dir / "nothing.sock")}
        path = support.synth(self.dir, "x.wav", 1, support.FORMATS["wav"][1])
        done = self.play(path, env=environment)
        self.assertEqual((done.returncode, done.stdout), (1, "ERROR audio unavailable\n"))

    def test_usage(self):
        for arguments in ([], ["play"], ["play", "0"], ["play", "x", "/a"], ["play", "-1", "/a"], ["play", "0", "relative.mp3"],
                          ["stop", "0", "/a"], ["play", "86400001", "/a"], ["play", "--session", "short", "0", "/a"],
                          ["play", "--identity", "1:2", "0", "/a"], ["play", "--bogus", "x", "0", "/a"]):
            done = subprocess.run([self.helper, *arguments], capture_output=True, text=True)
            self.assertEqual(done.returncode, 64, arguments)


class StreamOwnership(Base):
    """Stream ownership on the audio session protocol, and outcomes kept apart."""
    A, B = "a" * 32, "b" * 32

    def owned(self, token):
        s, ready = self.stream(("S:%s stream 48000 2\n" % token).encode())
        self.assertRegex(ready, rb"^READY [1-9][0-9]*\n$")
        return s

    def test_a_paused_stream_whose_peer_closes_frees_the_output(self):
        s = self.owned(self.A)
        s.sendall(b"\0" * SECOND); support.read_line(s)
        self.assertEqual(self.daemon.request("S:%s stream-pause" % self.A), b"OK\n")
        s.close()                                        # the helper and decoder are gone while paused
        self.assertTrue(self.wait_for(lambda: self.daemon.open_streams() == 0, 1.0))
        self.assertIn(b"generation=0", self.daemon.request("status"))

    def test_a_pause_before_the_first_byte_reaches_standby(self):
        s = self.owned(self.A)
        self.assertEqual(self.daemon.request("S:%s stream-pause" % self.A), b"OK\n")
        self.assertTrue(self.wait_for(lambda: self.daemon.standby.exists(), 1.0))
        self.assertEqual(self.daemon.request("S:%s stream-stop" % self.A), b"OK\n")
        s.close()

    def test_a_late_stop_never_reaches_the_next_stream(self):
        a = self.owned(self.A)
        self.assertEqual(self.daemon.request("S:%s stream-stop" % self.A), b"OK\n")
        a.close()
        b = self.owned(self.B)
        b.sendall(b"\0" * SECOND); self.assertTrue(support.read_line(b).startswith(b"PLAYING "))
        for control in ("stream-stop", "stream-pause", "stream-resume", "stop"):
            self.assertEqual(self.daemon.request("S:%s %s" % (self.A, control)), b"SKIPPED stale\n", control)
        self.assertNotIn(b"generation=0", self.daemon.request("status"))      # B plays on
        self.assertEqual(self.daemon.request("S:%s stream-stop" % self.B), b"OK\n")
        self.assertEqual(self.finish(b), b"ERROR playback cancelled\n")

    def test_an_alert_keeps_the_speaker_from_music(self):
        wav = support.synth(self.dir, "alert.wav", 3, ["-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le"])
        alert = self.daemon.connect(); support.send(alert, "alert %s" % wav)
        self.assertTrue(self.wait_for(lambda: b"generation=0" not in self.daemon.request("status")))
        for token in (self.A, self.B):                  # a new song, a delayed Next, a post-call resume
            s, ready = self.stream(("S:%s stream 48000 2\n" % token).encode())
            self.assertEqual(ready, b"ERROR alert in progress\n"); s.close()
        self.assertEqual(self.daemon.request("alert-stop"), b"OK\n")
        alert.close()

    def test_a_failed_last_write_is_not_reported_played(self):
        s = self.owned(self.A)
        s.sendall(b"\0" * 1920 * 5); support.read_line(s)
        (self.dir / "fail").write_text("write_short\n")
        s.sendall(b"\1\2\3\4"); s.shutdown(socket.SHUT_WR)
        self.assertEqual(self.finish(s), b"ERROR playback failed\n")


class StreamHelper(Base):
    """flip-music on the protocol: its token, and one exit status per outcome."""
    def setUp(self):
        super().setUp()
        self.daemon.close()
        self.daemon = support.Daemon(self.daemon_binary, self.dir, {"FLIP_AUDIO_TEST_PCM": str(self.pcm),
                                                                    "FLIP_AUDIO_TEST_FAIL": str(self.dir / "fail")})

    def fake_decoder(self, script):
        fake = self.dir / ("decoder-%d" % len(list(self.dir.glob("decoder-*"))))
        fake.write_text("#!/bin/sh\n" + script); fake.chmod(0o755)
        return str(fake)

    def run_helper(self, arguments, env=None, timeout=60):
        environment = dict(os.environ, FLIP_AUDIO_SOCK=str(self.daemon.socket), FLIP_FFMPEG=support.decoder(), FLIP_AUDIO_NATIVE="/bin/false")
        environment.update(env or {})
        return subprocess.run([self.helper, "play", *arguments], env=environment, capture_output=True, text=True, timeout=timeout)

    def test_the_session_is_the_callers_token(self):
        path = support.synth(self.dir, "s.ogg", 6, support.FORMATS["vorbis"][1])
        token = "c" * 32
        environment = dict(os.environ, FLIP_AUDIO_SOCK=str(self.daemon.socket), FLIP_FFMPEG=support.decoder(), FLIP_AUDIO_NATIVE="/bin/false")
        process = subprocess.Popen([self.helper, "play", "--session", token, "0", str(path)], env=environment, stdout=subprocess.PIPE, text=True)
        self.assertRegex(process.stdout.readline(), r"^SESSION [1-9][0-9]*$")
        self.assertTrue(process.stdout.readline().startswith("PLAYING "))
        self.assertEqual(self.daemon.request("S:%s stream-pause" % ("d" * 32)), b"SKIPPED stale\n")
        self.assertEqual(self.daemon.request("S:%s stream-pause" % token), b"OK\n")
        self.assertEqual(self.daemon.request("S:%s stream-stop" % token), b"OK\n")
        out, _ = process.communicate(timeout=10)
        self.assertEqual((process.returncode, out), (2, "ERROR playback cancelled\n"))

    def test_a_decoder_that_fails_after_some_audio(self):
        track = self.dir / "t.mp3"; track.write_bytes(b"x")
        fails_late = self.fake_decoder("head -c 4096 /dev/zero\nexit 7\n")
        done = self.run_helper(["0", str(track)], {"FLIP_FFMPEG": fails_late})
        self.assertEqual((done.returncode, done.stdout.splitlines()[-1]), (5, "ERROR decoder failed"))
        self.assertEqual(self.pcm.stat().st_size, 4096)          # what came was played, and is not called the song
        fails_early = self.fake_decoder("exit 7\n")
        done = self.run_helper(["0", str(track)], {"FLIP_FFMPEG": fails_early})
        self.assertEqual((done.returncode, done.stdout.splitlines()[-1]), (3, "ERROR cannot decode"))

    def test_a_failed_output_is_not_the_end_of_the_song(self):
        path = support.synth(self.dir, "w.ogg", 3, support.FORMATS["vorbis"][1])
        (self.dir / "fail").write_text("write_stream\n")
        done = self.run_helper(["0", str(path)])
        self.assertEqual((done.returncode, done.stdout.splitlines()[-1]), (6, "ERROR playback failed"))

    def test_an_alert_refuses_and_says_so(self):
        wav = support.synth(self.dir, "alert.wav", 3, ["-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le"])
        alert = self.daemon.connect(); support.send(alert, "alert %s" % wav)
        self.assertTrue(self.wait_for(lambda: b"generation=0" not in self.daemon.request("status")))
        path = support.synth(self.dir, "x.ogg", 2, support.FORMATS["vorbis"][1])
        done = self.run_helper(["--session", "e" * 32, "0", str(path)])
        self.assertEqual((done.returncode, done.stdout), (8, "ERROR alert in progress\n"))
        self.daemon.request("alert-stop"); alert.close()

    def test_a_ringing_alarm_refuses_like_an_alert(self):
        wav = support.synth(self.dir, "alarm.wav", 3, ["-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le"])
        alarm = self.daemon.connect(); support.send(alarm, "alarm %s" % wav)
        self.assertTrue(self.wait_for(lambda: b"generation=0" not in self.daemon.request("status")))
        path = support.synth(self.dir, "y.ogg", 2, support.FORMATS["vorbis"][1])
        done = self.run_helper(["--session", "9" * 32, "0", str(path)])
        self.assertEqual((done.returncode, done.stdout), (8, "ERROR alarm\n"))
        self.daemon.request("alarm-stop"); alarm.close()

    def test_a_daemon_restart_ends_the_song_and_its_controls_are_stale(self):
        path = support.synth(self.dir, "r.ogg", 8, support.FORMATS["vorbis"][1])
        token = "f" * 32
        environment = dict(os.environ, FLIP_AUDIO_SOCK=str(self.daemon.socket), FLIP_FFMPEG=support.decoder(), FLIP_AUDIO_NATIVE="/bin/false")
        process = subprocess.Popen([self.helper, "play", "--session", token, "0", str(path)], env=environment, stdout=subprocess.PIPE, text=True)
        process.stdout.readline(); process.stdout.readline()
        self.daemon.process.kill(); self.daemon.process.wait()
        out, _ = process.communicate(timeout=10)
        self.assertEqual((process.returncode, out), (7, "ERROR audio service ended\n"))
        self.daemon = support.Daemon(self.daemon_binary, self.dir, {"FLIP_AUDIO_TEST_PCM": str(self.pcm),
                                                                    "FLIP_AUDIO_TEST_FAIL": str(self.dir / "fail")})
        for control in ("stream-pause", "stream-resume", "stream-stop"):
            self.assertEqual(self.daemon.request("S:%s %s" % (token, control)), b"SKIPPED stale\n")

    def test_the_file_must_still_be_the_one_read(self):
        path = support.synth(self.dir, "i.ogg", 2, support.FORMATS["vorbis"][1])
        info = path.stat()
        done = self.run_helper(["--identity", "%d:%d:%d" % (info.st_ino, info.st_size + 1, info.st_mtime_ns), "0", str(path)])
        self.assertEqual((done.returncode, done.stdout), (3, "ERROR file changed\n"))
        self.assertFalse(self.pcm.exists())
        done = self.run_helper(["--identity", "%d:%d:%d" % (info.st_ino, info.st_size, info.st_mtime_ns), "0", str(path)])
        self.assertEqual(done.returncode, 0, done.stdout)


class Station(BaseHTTPRequestHandler):
    """A synthetic station: /live[/title...] sends the MP3 with ICY titles, the other paths fail as stations do."""
    protocol_version = "HTTP/1.0"
    TITLES = {"plain": "StreamTitle='Test Artist - First Tune';StreamUrl='http://x.example/';".encode(),
              "quote": "StreamTitle='Don't Stop - It's 5 o'clock';StreamUrl='';".encode(),
              "latin": "StreamTitle='Caf\xe9 M\xfcller - \xdcber';".encode("latin-1"),
              "utf8": "StreamTitle='Café Müller - Über';".encode(),
              "long": ("StreamTitle='" + "é" * 300 + "';").encode(),
              "hostile": b"StreamTitle='\x1b[31mRed\x07 \x01OK';"}

    LISTS = {"list.m3u": "#EXTM3U\n#EXTINF:-1,Test\nhttp://HOST/live/plain\n", "near.M3U": "live/plain\n",
             "list.pls": "[playlist]\nNumberOfEntries=1\nFile1=http://HOST/live/plain\nTitle1=Test\n",
             "list.asx": '<asx version="3.0"><entry><ref href="http://HOST/live/plain?a=1&amp;b=2" /></entry></asx>',
             "list.xspf": "<playlist><trackList><track><location>http://HOST/live/plain</location></track></trackList></playlist>",
             "empty.m3u": "#EXTM3U\n", "local.m3u": "file:///etc/passwd\n"}

    def log_message(self, *_): pass

    def do_GET(self):
        self.server.seen.append((self.path, self.headers.get("Icy-MetaData")))
        kind, _, detail = self.path.strip("/").partition("/")
        if kind == "missing": self.send_error(404); return
        if kind == "moved": self.send_response(302); self.send_header("Location", "/live/plain"); self.end_headers(); return
        if kind.partition("?")[0] in self.LISTS:
            self.send_response(200); self.end_headers()
            self.wfile.write(self.LISTS[kind.partition("?")[0]].replace("HOST", "127.0.0.1:%d" % self.server.server_port).encode()); return
        if kind == "file":                                    # what another server sends: whole, whatever its format
            self.send_response(200); self.end_headers(); self.wfile.write((self.server.files / detail).read_bytes()); return
        if kind == "page":
            self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers(); self.wfile.write(b"<html>gone</html>"); return
        self.send_response(200); self.send_header("Content-Type", "audio/mpeg"); self.send_header("icy-name", "Test Radio")
        with_titles = self.headers.get("Icy-MetaData") == "1" and detail
        if with_titles: self.send_header("icy-metaint", "8000")
        self.end_headers()
        if kind == "silent": self.server.release.wait(30); return
        if kind == "endless": self.endless(); return
        data = self.server.sound
        try:
            for at in range(0, len(data), 8000):
                part = data[at:at + 8000]; self.wfile.write(part)
                if with_titles and len(part) == 8000:
                    title = self.TITLES[detail.partition("?")[0]] if at == 0 else b""
                    blocks = (len(title) + 15) // 16
                    self.wfile.write(bytes([blocks]) + title.ljust(blocks * 16, b"\0"))
            self.wfile.flush()
            if kind == "stalls": self.server.release.wait(30)
        except (BrokenPipeError, ConnectionResetError): pass

    def endless(self):
        """In real time after 3 s at once, as stations send; silent for good, but open, once the network of it is gone."""
        number = sum(path == "/endless" for path, _ in self.server.seen); at, started = 0, time.monotonic()
        data, rate = self.server.sound, len(self.server.sound) / 4
        try:
            while not self.server.release.is_set():
                if number <= self.server.gone: self.server.release.wait(60); return
                if at < (time.monotonic() - started + 3) * rate: self.wfile.write(data[at % len(data):][:1000]); at += len(data[at % len(data):][:1000])
                else: time.sleep(.02)
        except (BrokenPipeError, ConnectionResetError): pass


class Live(Base):
    """flip-music live on a local synthetic station, received by this computer's FFmpeg (the phone's is built from the same
    source series, tools/build-media.sh; LIVE_FFMPEG=<program> tests another)."""
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sound = support.synth(cls.build.name, "station.mp3", 4, support.FORMATS["mp3"][1]).read_bytes()

    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Station); self.server.daemon_threads = True
        self.server.sound, self.server.seen, self.server.release = self.sound, [], threading.Event()
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.release.set(); self.server.shutdown(); self.server.server_close()
        super().tearDown()

    def start(self, path, env=None, arguments=()):
        environment = dict(os.environ, FLIP_AUDIO_SOCK=str(self.daemon.socket), FLIP_FFMPEG_LIVE=LIVE_FFMPEG, FLIP_STATIONS=STATIONS, FLIP_AUDIO_NATIVE="/bin/false")
        environment.update(env or {})
        url = path if "://" in path else "http://127.0.0.1:%d%s" % (self.server.server_port, path)
        return subprocess.Popen([self.helper, "live", *arguments, url], env=environment, stdout=subprocess.PIPE, text=True)

    def play(self, path, env=None, timeout=30):
        process = self.start(path, env); out, _ = process.communicate(timeout=timeout)
        return process.returncode, out.splitlines()

    def test_a_station_plays_whole_with_its_name_and_titles(self):
        status, lines = self.play("/live/plain")
        self.assertEqual(status, 0, lines)
        self.assertIn("STATION Test Radio", lines); self.assertIn("TITLE Test Artist - First Tune", lines)
        self.assertEqual(lines[-1], "OK")
        self.assertEqual(sum(line.startswith("PLAYING ") for line in lines), 1)
        self.assertGreaterEqual(self.pcm.stat().st_size, 3.9 * SECOND)
        self.assertEqual(self.server.seen[0], ("/live/plain", "1"))

    def test_titles_as_stations_send_them(self):
        for kind, wanted in (("quote", "Don't Stop - It's 5 o'clock"), ("latin", "Café Müller - Über"), ("utf8", "Café Müller - Über"),
                             ("long", "é" * 100), ("hostile", "?[31mRed? ?OK")):
            with self.subTest(kind=kind):
                titles = [line[6:] for line in self.play("/live/" + kind)[1] if line.startswith("TITLE ")]
                self.assertEqual(titles, [wanted])

    def test_redirects_and_lists_are_followed(self):
        for path in ("/moved", "/list.m3u", "/near.M3U?now=1", "/list.pls", "/list.asx", "/list.xspf"):
            with self.subTest(path=path):
                status, lines = self.play(path); self.assertEqual((status, lines[-1]), (0, "OK"), lines)

    def test_any_format_and_lists_of_pieces(self):
        """No format is refused, HLS included: 4 s of sound each, heard whole."""
        self.server.files = self.dir
        for name, (extension, codec) in support.FORMATS.items():
            if extension == ".wav" or name == "alac": continue
            support.synth(self.dir, "live-" + name + extension, 4, codec)
        subprocess.run(["ffmpeg", "-v", "error", "-i", str(self.dir / "live-aac.m4a"), "-c", "copy", "-f", "hls", "-hls_time", "1", "-hls_list_size", "0",
                        str(self.dir / "pieces.m3u8")], check=True)
        for path in sorted(p.name for p in self.dir.glob("live-*")) + ["pieces.m3u8"]:
            with self.subTest(path=path):
                self.pcm.unlink(missing_ok=True)
                status, lines = self.play("/file/" + path); self.assertEqual((status, lines[-1]), (0, "OK"), lines)
                self.assertGreaterEqual(self.pcm.stat().st_size, 3.8 * SECOND)

    def test_an_address_that_does_not_play(self):
        with socket.socket() as closed:
            closed.bind(("127.0.0.1", 0)); refused = "http://127.0.0.1:%d/" % closed.getsockname()[1]
        for path in ("/missing", "/page", "/empty.m3u", "/local.m3u", refused):
            with self.subTest(path=path):
                status, lines = self.play(path); self.assertEqual((status, lines[-1]), (3, "ERROR cannot decode"), lines)

    def test_a_silent_connection_is_given_up(self):
        started = time.monotonic(); status, lines = self.play("/silent", {"FLIP_MUSIC_STALL_MS": "1200"})
        self.assertEqual((status, lines[-1]), (3, "ERROR cannot decode"), lines); self.assertLess(time.monotonic() - started, 6)
        status, lines = self.play("/stalls", {"FLIP_MUSIC_STALL_MS": "1200"})
        self.assertEqual((status, lines[-1]), (5, "ERROR decoder failed"), lines)
        self.assertGreaterEqual(self.pcm.stat().st_size, 3 * SECOND)      # everything that came was heard first

    def test_a_station_that_was_heard_is_given_up_sooner(self):
        """Found on the phone: 20 s of silence at every change of network. 4 s of sound, then at most 5 s."""
        started = time.monotonic(); status, lines = self.play("/stalls")
        self.assertEqual((status, lines[-1]), (5, "ERROR decoder failed"), lines); self.assertLess(time.monotonic() - started, 14)

    @unittest.skipIf(subprocess.run(["unshare", "-Urn", "true"], capture_output=True).returncode, "no network namespaces here")
    def test_a_change_of_network_is_not_heard(self):
        """In a network of its own (unshare): Wi-Fi's route goes, mobile data's stays; then Wi-Fi comes back."""
        done = subprocess.run(["unshare", "-Urn", sys.executable, "-B", __file__, "--networks", self.helper, str(self.daemon.socket),
                               str(self.pcm), str(self.tmp.name)], input=self.sound, capture_output=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr.decode()[-2000:])
        seen = json.loads(done.stdout)
        self.assertEqual(seen["joined"], [1, 2, 3, 3])     # once for each change, none for a route that changes nothing
        self.assertEqual(seen["playing"], 1); self.assertEqual(seen["status"], 2)
        self.assertGreater(min(seen["seconds"]), 0.6, seen)       # sound in every second, the changes included
        self.assertEqual(self.pcm.stat().st_size % 4, 0)

    def test_a_stop_leaves_nothing_behind(self):
        for how in ("term", "stream-stop"):
            with self.subTest(how=how):
                token = ("7" if how == "term" else "8") * 32
                process = self.start("/stalls", arguments=("--session", token))
                while not process.stdout.readline().startswith("PLAYING "): self.assertIsNone(process.poll())
                receivers = [pid for pid in os.listdir("/proc") if pid.isdigit() and self.parent(pid) == process.pid]
                self.assertTrue(receivers)
                if how == "term": process.terminate()
                else: self.assertEqual(self.daemon.request("S:%s stream-stop" % token), b"OK\n")
                process.communicate(timeout=10); self.assertEqual(process.returncode, 2)
                for pid in receivers: self.assertFalse(os.path.exists("/proc/" + pid))

    @staticmethod
    def parent(pid):
        try: return int(Path("/proc/%s/stat" % pid).read_text().rpartition(")")[2].split()[1])
        except (OSError, IndexError, ValueError): return -1

    def test_only_web_addresses(self):
        for url in ("file:///etc/passwd", "/etc/passwd", "-", "ftp://x.example/"):
            process = subprocess.run([self.helper, "live", url], capture_output=True, timeout=5)
            self.assertEqual(process.returncode, 64, url)


class ProductionLimits(unittest.TestCase):
    def test_the_decoder_runs_bounded(self):
        """The production helper (no host-test define) limits the decoder's address space and CPU time."""
        with support.temporary("music-limits-") as tmp:
            directory = Path(tmp)
            helper = support.build_helper(directory, host_test=False)
            fake = directory / "ffmpeg"
            fake.write_text("#!/bin/sh\nulimit -H -v > %s/limits\nulimit -H -t >> %s/limits\n" % (directory, directory))
            fake.chmod(0o755)
            daemon_dir = directory / "d"; daemon_dir.mkdir()
            daemon = support.Daemon(support.build_daemon(directory / "b"), daemon_dir)
            try:
                track = directory / "t.mp3"; track.write_bytes(b"x")
                done = subprocess.run([helper, "play", "0", str(track)], capture_output=True, text=True, timeout=10,
                                      env=dict(os.environ, FLIP_AUDIO_SOCK=str(daemon.socket), FLIP_FFMPEG=str(fake)))
                self.assertEqual(done.returncode, 3)
                self.assertEqual((directory / "limits").read_text().split(), ["196608", "1800"])
            finally:
                daemon.close()


def networks(helper, audio, pcm, home):
    """The inside of test_a_change_of_network_is_not_heard: prints what the station and the speaker saw."""
    def ip(*words): subprocess.run(["ip", *words], check=True)
    ip("link", "set", "lo", "up")
    for name, address, metric in (("wifi0", "10.1.0.2", "600"), ("lte0", "10.2.0.2", "700")):
        ip("link", "add", name, "type", "dummy"); ip("address", "add", address + "/24", "dev", name); ip("link", "set", name, "up")
        ip("route", "add", "default", "dev", name, "src", address, "metric", metric)
    server = ThreadingHTTPServer(("127.0.0.1", 0), Station); server.daemon_threads = True
    server.sound, server.seen, server.release, server.gone = sys.stdin.buffer.read(), [], threading.Event(), 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    output = Path(home, "said").open("w+")
    process = subprocess.Popen([helper, "live", "http://127.0.0.1:%d/endless" % server.server_port], stdout=output,
                               env=dict(os.environ, FLIP_AUDIO_SOCK=audio, FLIP_FFMPEG_LIVE=LIVE_FFMPEG, FLIP_STATIONS=STATIONS, FLIP_AUDIO_NATIVE="/bin/false"))
    while "PLAYING" not in Path(home, "said").read_text(): time.sleep(.05)
    joined, seconds, size = [], [], Path(pcm).stat().st_size
    def listen(count):
        nonlocal size
        for _ in range(count):
            time.sleep(1); now = Path(pcm).stat().st_size; seconds.append(round((now - size) / SECOND, 2)); size = now
        joined.append(len(server.seen))
    listen(3)
    server.gone = 1; ip("route", "del", "default", "dev", "wifi0"); listen(12)
    server.gone = 2; ip("route", "add", "default", "dev", "wifi0", "src", "10.1.0.2", "metric", "600"); listen(12)
    ip("route", "add", "default", "dev", "lte0", "src", "10.2.0.2", "metric", "900"); listen(3)      # changes nothing
    process.terminate(); status = process.wait(10); server.release.set()
    print(json.dumps({"joined": joined, "seconds": seconds, "status": status, "playing": Path(home, "said").read_text().count("PLAYING")}))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--networks"]: networks(*sys.argv[2:]); sys.exit()
    unittest.main()

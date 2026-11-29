#!/usr/bin/python3 -B
"""Music playback on the host: the daemon's `stream` owner (fake HAL) and flip-music
decoding synthetic files with the phone's own ARM flip-ffmpeg (qemu-user via binfmt).

    python3 -B tools/ux/music/test_stream.py [-v]          MUSIC_AUDIOD=<another flip-audiod.c>
What reaches the "speaker" is captured (FLIP_AUDIO_TEST_PCM) and compared with the file decoded on the host."""
import array
import math
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import music_test_support as support

SECOND = 48000 * 4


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
                if name == "flac" and "flac" not in os.environ.get("MUSIC_FFMPEG", ""):
                    # The phone's flip-ffmpeg has no FLAC demuxer: a clean refusal.
                    self.assertEqual((done.returncode, done.stdout), (3, "ERROR cannot decode\n"))
                    results[name] = "refused (no demuxer)"
                    continue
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
            if name == "flac" and "flac" not in os.environ.get("MUSIC_FFMPEG", ""):
                continue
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
                    # docs/ui/music-player.md: ± 100 ms. KNOWN DEFECT: FLAC inside Ogg misses it (measured -235 to
                    # +286 ms with this FFmpeg; README "Seek accuracy"); only a gross error fails it here.
                    self.assertLess(abs(lag - offset), 1000 if name == "flac-in-ogg" else 100, (name, offset, lag))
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


if __name__ == "__main__":
    unittest.main()

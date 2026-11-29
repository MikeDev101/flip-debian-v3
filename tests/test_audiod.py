"""Test audio ownership, interruption and truthful results with a fake HAL. The daemon plays and records only files
passed with a request (SCM_RIGHTS), never a path: send() passes them as flip-audio-native does; the Client tests run
flip-audio-native itself (it opens the files, refuses to overwrite a recording, and turns the GUI's stop marker into
record-stop)."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import wave

ROOT = Path(__file__).resolve().parents[1]
CLIENT = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-audio-native"
FILES = ("play", "record", "alert", "notify", "alarm", "ring", "preview")


def send(s, command):
    """COMMAND with the file it names passed, as flip-audio-native passes it (record: created, never replaced)."""
    words = command.split(" ")
    name = words[2] if words[0] == "playat" and len(words) == 3 else words[1] if len(words) == 2 and words[0] in FILES else None
    data, passed = command.encode() + b"\n", None
    if name and name.startswith("/"):
        if words[0] == "record":
            passed = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC, 0o600)
        else:
            try:
                passed = os.open(name, os.O_RDONLY | os.O_CLOEXEC)
            except OSError:
                passed = None
    if passed is None:
        s.sendall(data)
    else:
        socket.send_fds(s, [data], [passed]); os.close(passed)


class Daemon(unittest.TestCase):
    """The daemon built for the host with a fake HAL, started for each test."""
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="flip-audio-build-")
        cls.binary = Path(cls.build.name) / "flip-audiod"
        # the test's user stands for root: its quiet marker counts (flip-run-file.h)
        subprocess.run(["cc", "-DFLIP_AUDIO_HOST_TEST", "-DFLIP_RUN_ROOT=flip_run_env_owner()", "-O2", "-Wall", "-Wextra",
                        "-Werror", "-pthread", "-o", str(cls.binary),
                        str(ROOT / "build/tools/flip-audiod.c")], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="flip-audio-")
        self.path = Path(self.directory.name) / "audio.sock"
        self.env = dict(os.environ, FLIP_AUDIO_SOCK=str(self.path), FLIP_DEVICE_DIR=str(Path(self.directory.name)/"state"))
        self.env['FLIP_AUDIO_TEST_STANDBY'] = str(Path(self.directory.name)/'standby')
        self.quiet = Path(self.directory.name) / "quiet"
        self.silenced = Path(self.directory.name) / "silenced"
        self.hal_trace = Path(self.directory.name) / "hal"
        self.env.update(FLIP_AUDIO_QUIET=str(self.quiet), FLIP_AUDIO_TEST_HAL=str(self.hal_trace),
                        FLIP_AUDIO_TEST_SILENCED=str(self.silenced),
                        FLIP_AUDIO_VOLUME_CONFIG=str(Path(self.directory.name) / "volume"))
        self.process = subprocess.Popen([self.binary], env=self.env)
        deadline = time.monotonic() + 5
        while not self.path.exists():
            self.assertIsNone(self.process.poll())
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)

    def tearDown(self):
        self.process.terminate()
        self.process.wait(timeout=5)
        self.assertEqual(self.process.returncode, 0)
        self.directory.cleanup()

    def connect(self):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(5)
        s.connect(str(self.path))
        return s

    def request(self, command):
        with self.connect() as s:
            send(s, command)
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while part := s.recv(4096):
                reply += part
            return reply


class AudioService(Daemon):
    def test_only_roots_quiet_marker_counts(self):
        """/run/flip-quiet-test counts only as root's regular file (flip-run-file.h): a link to one, as
        another user could plant, does not make the phone quiet."""
        target = Path(self.directory.name) / "elsewhere"; target.touch()
        self.quiet.symlink_to(target)
        self.assertEqual(self.request("route speaker"), b"OK\n")
        self.quiet.unlink(); self.quiet.touch()
        self.assertEqual(self.request("route speaker"), b"ERROR quiet mode\n")

    def test_preview_owns_only_its_tone_route_and_respects_quiet(self):
        self.assertEqual(self.request("route receiver"), b"OK\n")
        self.assertEqual(self.request("preview"), b"OK\n")
        self.assertIn("open_stream 2", self.hal_trace.read_text().splitlines())
        self.assertIn(b"output=1", self.request("status"))
        self.assertEqual(self.request("route speaker"), b"OK\n")
        self.quiet.touch()
        self.hal_trace.write_text("")
        self.assertEqual(self.request("preview"), b"OK\n")
        self.assertEqual(self.hal_trace.read_text().splitlines(), ["open_stream 1", "close_stream 1"])
        self.assertIn(b"output=2", self.request("status"))

    def test_preview_does_not_interrupt_recording_and_speaker_denial_preserves_it(self):
        path = Path(self.directory.name) / "record.wav"
        with self.connect() as recorder:
            send(recorder, f"record {path}")
            self.assertIn(b"RECORDING ", recorder.recv(4096))
            self.quiet.touch()
            self.assertEqual(self.request("preview"), b"SKIPPED audio busy\n")
            self.assertEqual(self.request("route speaker"), b"ERROR quiet mode\n")
            self.assertEqual(self.request("call speaker"), b"ERROR quiet mode\n")
            self.assertIn(b"recording=1", self.request("status"))
        self.assertEqual(self.request("stop"), b"OK\n")

    def test_preview_reports_muted_volume_and_speech(self):
        self.assertEqual(self.request("volume 0"), b"OK\n")
        self.assertEqual(self.request("preview"), b"SKIPPED volume muted\n")
        self.assertNotIn("open_stream", self.hal_trace.read_text())
        self.assertEqual(self.request("call receiver"), b"OK\n")
        self.assertEqual(self.request("preview"), b"SKIPPED call in progress\n")

    def test_preview_disconnect_releases_output_early(self):
        with self.connect() as preview:
            preview.sendall(b"preview\n")
            deadline = time.monotonic() + .5
            while not self.hal_trace.exists():
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.01)
        deadline = time.monotonic() + .5
        while "close_stream" not in self.hal_trace.read_text():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)

    def test_call_volume_mute_and_release(self):
        for command in ("call receiver", "volume 45", "mute 1"):
            self.assertEqual(self.request(command), b"OK\n")
        self.assertIn(b"call=1 output=2 volume=45 muted=1", self.request("status"))
        self.assertEqual(self.request("call speaker"), b"OK\n")
        self.assertIn(b"call=2", self.request("status"))
        self.assertEqual(self.request("idle"), b"OK\n")
        self.assertIn(b"call=0", self.request("status"))

    def test_alert_stop_cannot_silence_a_ringtone_and_media_stop_leaves_alerts(self):
        tone = Path(self.directory.name) / "alert.wav"
        self.hal_trace.touch()
        with wave.open(str(tone), "wb") as clip:
            clip.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            clip.writeframes(b"\x10\x00" * 160000)

        def start_alert(client):
            prior = self.hal_trace.read_text().count("open_stream 2")
            send(client, f"alert {tone}")
            client.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + 2
            while self.hal_trace.read_text().count("open_stream 2") == prior:
                self.assertLess(time.monotonic(), deadline)
                time.sleep(.01)

        with self.connect() as first_alert:
            start_alert(first_alert)
            self.assertEqual(self.request("ring"), b"OK\n")
            self.assertEqual(first_alert.recv(4096), b"ERROR playback cancelled\n")
            self.assertEqual(self.request("alert-stop"), b"OK\n")
            self.assertEqual(self.request("preview"), b"SKIPPED audio busy\n")
            self.assertEqual(self.request("ring-stop"), b"OK\n")

        with self.connect() as second_alert:
            start_alert(second_alert)
            self.assertEqual(self.request("ring-stop"), b"OK\n")
            self.assertEqual(self.request("media-stop"), b"OK\n")
            self.assertEqual(self.request("pause"), b"ERROR no playback\n")
            self.assertEqual(self.request("preview"), b"SKIPPED audio busy\n")
            self.assertEqual(self.request("alert-stop"), b"OK\n")
            self.assertEqual(second_alert.recv(4096), b"ERROR playback cancelled\n")

    def test_call_idle_stops_a_ring_but_preserves_unrelated_audio(self):
        self.assertEqual(self.request("route receiver"), b"OK\n")
        self.assertEqual(self.request("ring"), b"OK\n")
        self.assertIn("open_stream 2", self.hal_trace.read_text())
        self.assertIn(b"output=1", self.request("status"))
        self.assertEqual(self.request("call-idle"), b"OK\n")
        self.assertIn("close_stream 2", self.hal_trace.read_text())
        with self.connect() as playing:
            playing.sendall(b"tone\n")
            self.assertEqual(self.request("pause"), b"OK\n")
            self.assertEqual(self.request("call-idle"), b"OK\n")
            self.assertIn(b"paused=1", self.request("status"))
            self.assertEqual(self.request("stop"), b"OK\n")
        target = Path(self.directory.name) / "record.wav"
        with self.connect() as recording:
            send(recording, f"record {target}")
            self.assertIn(b"RECORDING ", recording.recv(4096))
            self.assertEqual(self.request("call-idle"), b"OK\n")
            self.assertIn(b"recording=1", self.request("status"))
            self.assertEqual(self.request("stop"), b"OK\n")

    def test_ringtone_loops_and_controls_stay_with_their_owner(self):
        path = Path(self.directory.name) / "ring.wav"
        with wave.open(str(path), "wb") as clip:
            clip.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            clip.writeframes(b"\x01\x04" * 160)
        self.assertEqual(self.request(f"ring {path}"), b"OK\n")
        time.sleep(.15)
        self.assertEqual(self.request(f"ring {path}"), b"OK\n")
        self.assertEqual(self.request("pause"), b"ERROR no playback\n")
        self.assertEqual(self.request("media-stop"), b"OK\n")
        self.assertEqual(self.request("preview"), b"SKIPPED audio busy\n")
        self.assertEqual(self.hal_trace.read_text().splitlines(), ["open_stream 2"])
        self.assertEqual(self.request("ring-stop"), b"OK\n")
        self.assertEqual(self.hal_trace.read_text().splitlines(), ["open_stream 2", "close_stream 2"])
        self.assertEqual(self.request(f"preview {path}"), b"OK\n")
        self.silenced.touch()
        self.assertEqual(self.request(f"ring {path}"), b"SKIPPED silenced\n")
        self.silenced.unlink()
        self.quiet.touch()
        self.assertEqual(self.request(f"ring {path}"), b"SKIPPED quiet\n")
        self.assertEqual(self.hal_trace.read_text().splitlines(), ["open_stream 2", "close_stream 2"] * 2)
    def test_call_interrupts_playback_without_waiting_for_tone(self):
        with self.connect() as playing:
            playing.sendall(b"tone\n")
            time.sleep(.04)
            start = time.monotonic()
            self.assertEqual(self.request("call receiver"), b"OK\n")
            self.assertLess(time.monotonic() - start, .5)
            self.assertEqual(playing.recv(4096), b"ERROR playback cancelled\n")

    def test_media_cannot_override_active_call(self):
        self.request("call receiver")
        self.assertEqual(self.request("tone"), b"ERROR call in progress\n")
        self.assertIn(b"call=1", self.request("status"))
        self.assertEqual(self.request("alert /unused.wav"),b"ERROR call in progress\n")

    def test_alert_does_not_change_saved_media_route(self):
        path=Path(self.directory.name)/'alert.wav'
        with wave.open(str(path),'wb') as file:
            file.setnchannels(1);file.setsampwidth(2);file.setframerate(48000)
            file.writeframes(b'\0\0'*480)
        self.assertEqual(self.request('route headphone'),b'OK\n')
        self.assertEqual(self.request(f'alert {path}'),b'OK\n')
        self.assertIn(b'output=8',self.request('status'))

    def test_invalid_controls(self):
        for command in ("volume -1", "volume 101", "volume 1garbage", "mute 2", "call bogus"):
            self.assertIn(b"ERROR", self.request(command))

    def test_invalid_wav_does_not_report_played(self):
        path = Path(self.directory.name) / "bad.wav"
        path.write_bytes(b"not a wave file")
        self.assertEqual(self.request(f"play {path}"), b"ERROR playback failed\n")

    def test_valid_wav_and_route(self):
        path = Path(self.directory.name) / "tone.wav"
        with wave.open(str(path), "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(16000)
            file.writeframes(b"\x00\x00" * 160)
        self.assertEqual(self.request("route headphone"), b"OK\n")
        self.assertEqual(self.request(f"play {path}"), b"OK\n")
        self.assertIn(b"output=8", self.request("status"))

    def test_seek_playback_reports_actual_start_before_completion(self):
        path = Path(self.directory.name) / 'seek.wav'
        with wave.open(str(path), 'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
            wav.writeframes(b'\x00\x00' * 16000)
        result = self.request(f'playat 500 {path}')
        self.assertTrue(result.startswith(b'PLAYING '), result)
        self.assertTrue(result.endswith(b'\nOK\n'), result)

    def test_record_stop_finalizes_a_private_valid_wav(self):
        path = Path(self.directory.name) / 'voice.wav'
        with self.connect() as recording:
            send(recording, f"record {path}")
            recording.shutdown(socket.SHUT_WR)
            time.sleep(.08)
            self.assertIn(b'recording=1', self.request('status'))
            self.assertEqual(self.request('stop'), b'OK\n')
            reply = recording.recv(4096)
            self.assertTrue(reply.startswith(b'RECORDING '), reply)
            self.assertTrue(reply.endswith(b'\nOK\n'), reply)
        with wave.open(str(path)) as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate()), (1, 2, 16000))
            self.assertGreater(wav.getnframes(), 0)
            self.assertEqual(len(wav.readframes(wav.getnframes())), wav.getnframes()*2)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertIn(b'recording=0', self.request('status'))

    def test_a_path_is_never_opened(self):
        """Only the passed file counts: a path naming a good file with nothing passed is an unreadable file (a
        recording is refused); a passed file plays whatever path the request names."""
        good = Path(self.directory.name) / 'good.wav'
        with wave.open(str(good), 'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000); wav.writeframes(b'\x00\x00' * 160)
        with self.connect() as s:
            s.sendall(f'play {good}\n'.encode()); s.shutdown(socket.SHUT_WR)
            self.assertEqual(s.recv(4096), b'ERROR playback failed\n')
        with self.connect() as s:
            passed = os.open(good, os.O_RDONLY)
            socket.send_fds(s, [b'play /nowhere/at/all.wav\n'], [passed]); os.close(passed); s.shutdown(socket.SHUT_WR)
            self.assertEqual(s.recv(4096), b'OK\n')
        target = Path(self.directory.name) / 'unpassed.wav'
        with self.connect() as s:
            s.sendall(f'record {target}\n'.encode()); s.shutdown(socket.SHUT_WR)
            self.assertEqual(s.recv(4096), b'ERROR recording failed\n')
        self.assertFalse(target.exists())
        self.assertIn(b'recording=0', self.request('status'))

    def test_call_interrupts_recording_and_recording_never_overwrites(self):
        path = Path(self.directory.name) / 'voice.wav'
        with self.connect() as recording:
            send(recording, f"record {path}")
            time.sleep(.06)
            started = time.monotonic()
            self.assertEqual(self.request('call receiver'), b'OK\n')
            self.assertLess(time.monotonic()-started, .5)
            reply = recording.recv(4096)
            self.assertTrue(reply.startswith(b'RECORDING '), reply)
            self.assertTrue(reply.endswith(b'\nOK\n'), reply)
        self.assertGreater(path.stat().st_size, 44)
        other = Path(self.directory.name) / 'other.wav'
        self.assertEqual(self.request(f'record {other}'), b'ERROR call in progress\n')

    def test_disconnected_recorder_releases_microphone(self):
        path = Path(self.directory.name) / 'voice.wav'
        recording = self.connect()
        send(recording, f"record {path}")
        time.sleep(.06)
        recording.close()
        deadline = time.monotonic()+1
        while b'recording=1' in self.request('status'):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)

    def test_paused_playback_sleeps_and_call_can_interrupt_it(self):
        path = Path(self.directory.name) / 'long.wav'
        with wave.open(str(path), 'wb') as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000)
            wav.writeframes(b'\x00\x00' * 160000)
        with self.connect() as playing:
            send(playing, f"play {path}")
            time.sleep(.04)
            self.assertEqual(self.request('pause'), b'OK\n')
            playing.settimeout(.15)
            with self.assertRaises(socket.timeout): playing.recv(4096)
            self.assertTrue((Path(self.directory.name)/'standby').exists())
            started = time.monotonic()
            self.assertEqual(self.request('call receiver'), b'OK\n')
            self.assertLess(time.monotonic()-started, .5)
            playing.settimeout(1)
            self.assertEqual(playing.recv(4096), b'ERROR playback cancelled\n')

    def test_idle_client_is_bounded(self):
        with self.connect() as s:
            self.assertEqual(s.recv(4096), b"ERROR incomplete audio command\n")
        self.assertIn(b"OK", self.request("status"))

    def test_sar_input_tracks_actual_speech_route(self):
        state=Path(self.env['FLIP_DEVICE_DIR'])/'earpiece'
        self.assertEqual(self.request('call receiver'),b'OK\n')
        self.assertEqual(state.read_text(),'1\n')
        self.assertEqual(self.request('call speaker'),b'OK\n')
        self.assertEqual(state.read_text(),'0\n')
        self.assertEqual(self.request('call receiver'),b'OK\n')
        self.assertEqual(self.request('idle'),b'OK\n')
        self.assertEqual(state.read_text(),'0\n')

    def test_duplicate_owner_cannot_remove_live_socket(self):
        self.assertEqual(subprocess.run([self.binary], env=self.env, timeout=3).returncode, 1)
        self.assertIn(b"OK", self.request("status"))


class Client(Daemon):
    """flip-audio-native against the daemon: it opens the files, never replaces a recording, removes one that failed,
    and stops a recording when the GUI's stop marker appears, before or during it."""
    def client(self, *args, wait=True):
        run = subprocess.Popen([sys.executable, "-I", str(CLIENT), *args], env=self.env, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True)
        if not wait:
            return run
        out, err = run.communicate(timeout=20)
        return run.returncode, out + err

    def test_plays_a_file_only_the_caller_could_open(self):
        path = Path(self.directory.name) / "private" / "a tone.wav"
        path.parent.mkdir(mode=0o700)
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(16000); wav.writeframes(b"\x00\x00" * 160)
        self.assertEqual(self.client("play", str(path)), (0, "OK\n"))
        self.assertEqual(self.client("play", str(path.parent / "missing.wav")), (1, "ERROR playback failed\n"))

    def test_record_never_replaces_and_a_failed_one_is_removed(self):
        path = Path(self.directory.name) / "voice.wav"
        path.write_bytes(b"kept")
        self.assertEqual(self.client("record", str(path))[0], 1)
        self.assertEqual(path.read_bytes(), b"kept")
        self.assertEqual(self.request("call receiver"), b"OK\n")
        other = Path(self.directory.name) / "other.wav"
        self.assertEqual(self.client("record", str(other)), (1, "ERROR call in progress\n"))
        self.assertFalse(other.exists())

    def test_the_stop_marker_before_and_during_a_recording(self):
        path = Path(self.directory.name) / ".Voice note 2026-11-22 08.49.00.wav"      # names have spaces
        marker = Path(str(path) + ".stop")
        marker.touch()
        self.assertEqual(self.client("record", str(path)), (1, "ERROR recording failed\n"))
        self.assertFalse(path.exists())
        marker.unlink()
        running = self.client("record", str(path), wait=False)
        deadline = time.monotonic() + 3
        while b"recording=1" not in self.request("status"):
            self.assertLess(time.monotonic(), deadline); time.sleep(.02)
        time.sleep(.1)
        marker.touch()
        out, _ = running.communicate(timeout=5)
        self.assertEqual(running.returncode, 0, out)
        self.assertTrue(out.startswith("RECORDING ") and out.endswith("\nOK\n"), out)
        with wave.open(str(path)) as wav:
            self.assertGreater(wav.getnframes(), 0)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()

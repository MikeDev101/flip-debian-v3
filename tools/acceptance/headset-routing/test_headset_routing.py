#!/usr/bin/python3 -B
"""Wired headset routing in the audio owner (build/tools/flip-audiod.c, host build with the fake stock HAL).
The jack is a FIFO of real struct input_event records, exactly what the MT6357 ACCDET input device reports.

    python3 -B tools/acceptance/headset-routing/test_headset_routing.py [-k NAME]

Stock references are in README.md next to this file."""
import array
import os
import runpy
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import wave

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
SEND = runpy.run_path(str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-audio-native"))["send"]   # the real client: it passes the file a request names
EV_SYN, EV_SW, SYN_REPORT, SYN_DROPPED = 0, 5, 0, 3
HEADPHONE, MICROPHONE, LINEOUT = 2, 4, 6          # SW_HEADPHONE_INSERT, SW_MICROPHONE_INSERT, SW_LINEOUT_INSERT
SANITIZE = os.environ.get("HEADSET_SANITIZE") == "1"


def build():
    directory = Path(tempfile.mkdtemp(prefix="headset-build-"))
    binary = directory / "flip-audiod"
    flags = ["-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-g", "-O1"] if SANITIZE else ["-O2"]
    subprocess.run(["cc", "-DFLIP_AUDIO_HOST_TEST", *flags, "-Wall", "-Wextra", "-Werror", "-pthread", "-o",
                    str(binary), str(ROOT / "build/tools/flip-audiod.c")], check=True)
    return binary


BINARY = build()


def event(kind, code, value):
    return struct.pack("@qqHHi", 0, 0, kind, code, value)


class Jack(unittest.TestCase):
    switches = 0

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="headset-")
        self.dir = Path(self.temp.name)
        self.sock, self.hal, self.pcm = self.dir / "audio.sock", self.dir / "hal", self.dir / "pcm"
        self.fifo = self.dir / "jack"
        os.mkfifo(self.fifo)
        self.quiet = self.dir / "quiet"
        self.env = dict(os.environ, FLIP_AUDIO_SOCK=str(self.sock), FLIP_DEVICE_DIR=str(self.dir / "state"),
                        FLIP_AUDIO_TEST_HAL=str(self.hal), FLIP_AUDIO_TEST_PCM=str(self.pcm),
                        FLIP_AUDIO_QUIET=str(self.quiet), FLIP_AUDIO_TEST_SILENCED=str(self.dir / "silenced"),
                        FLIP_AUDIO_VOLUME_CONFIG=str(self.dir / "volume"), FLIP_AUDIO_TEST_JACK=str(self.fifo),
                        FLIP_AUDIO_TEST_SWITCHES=str(self.switches), FLIP_AUDIO_PAUSE_MS="60000")
        self.process = subprocess.Popen([BINARY], env=self.env)
        self.writer = None
        self.addCleanup(self.stop)
        deadline = time.monotonic() + 5
        while self.writer is None:                         # the daemon holds the jack open once it serves
            self.assertIsNone(self.process.poll())
            self.assertLess(time.monotonic(), deadline, "the audio owner never opened the jack")
            try:
                if self.sock.exists():
                    self.writer = os.open(self.fifo, os.O_WRONLY | os.O_NONBLOCK)
            except OSError:
                pass
            time.sleep(.01)
        self.hal.write_text("")

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
        self.process.wait(timeout=5)
        if self.writer is not None:
            os.close(self.writer)
        self.temp.cleanup()

    def tearDown(self):
        self.process.terminate()
        self.process.wait(timeout=5)
        self.assertEqual(self.process.returncode, 0)

    # -- the jack, as the kernel reports it
    def report(self, *changes, sync=True):
        data = b"".join(event(EV_SW, code, value) for code, value in changes)
        os.write(self.writer, data + (event(EV_SYN, SYN_REPORT, 0) if sync else b""))

    def plug4(self):                       # MT6357: a 4-pole plug is the microphone switch only
        self.report((MICROPHONE, 1))

    def plug3(self):
        self.report((HEADPHONE, 1))

    def unplug(self):                      # both switches cleared in one report
        self.report((HEADPHONE, 0), (MICROPHONE, 0))

    # -- the daemon
    def connect(self):
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(5)
        s.connect(str(self.sock))
        return s

    def request(self, command):
        with self.connect() as s:
            SEND(s, command)
            s.shutdown(socket.SHUT_WR)
            reply = b""
            while part := s.recv(4096):
                reply += part
            return reply.decode()

    def start(self, command, writing=False):
        s = self.connect()
        self.addCleanup(s.close)
        SEND(s, command)
        if not writing:                                    # a stream client keeps writing PCM
            s.shutdown(socket.SHUT_WR)
        return s

    def status(self):
        return self.request("status")

    def log(self):
        return self.hal.read_text().splitlines() if self.hal.exists() else []

    def wait(self, predicate, what, timeout=3):
        deadline = time.monotonic() + timeout
        while not predicate():
            if time.monotonic() > deadline:
                self.fail(f"{what}; HAL: {self.log()[-12:]}")
            time.sleep(.01)

    def opened(self, device):
        self.wait(lambda: f"open_stream {device}" in self.log(), f"open_stream {device}")

    def wav(self, name, seconds=3.0, value=1000, channels=2, rate=48000):
        path = self.dir / name
        with wave.open(str(path), "wb") as clip:
            clip.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
            clip.writeframes(array.array("h", [value] * int(rate * seconds) * channels).tobytes())
        return path

    def pcm_size(self):
        return self.pcm.stat().st_size if self.pcm.exists() else 0

    def samples(self):
        return array.array("h", self.pcm.read_bytes()) if self.pcm.exists() else array.array("h")

    def earpiece(self):
        path = Path(self.env["FLIP_DEVICE_DIR"]) / "earpiece"
        return path.read_text().strip() if path.exists() else None


class JackState(Jack):
    def test_stock_switch_combinations(self):
        """WiredAccessoryManager: microphone (alone or with headphones) = headset 4, headphones alone = 8, line out
        or a mixed report with line out = nothing."""
        for changes, expected in (([(MICROPHONE, 1)], 4), ([(MICROPHONE, 0)], 0), ([(HEADPHONE, 1)], 8),
                                  ([(MICROPHONE, 1)], 4), ([(HEADPHONE, 0), (MICROPHONE, 0)], 0),
                                  ([(LINEOUT, 1)], 0), ([(HEADPHONE, 1)], 0), ([(LINEOUT, 0)], 8),
                                  ([(HEADPHONE, 0)], 0), ([(LINEOUT, 1), (MICROPHONE, 1)], 0),
                                  ([(LINEOUT, 0)], 4), ([(MICROPHONE, 0)], 0)):
            self.report(*changes)
            self.assertIn(f" jack={expected}\n", self.status(), changes)

    def test_a_report_counts_only_when_complete(self):
        """Switches apply at SYN_REPORT: half a report changes nothing, and the 4-pole unplug (two switches, one
        report) is one change."""
        self.report((MICROPHONE, 1), sync=False)
        self.assertIn(" jack=0\n", self.status())
        os.write(self.writer, event(EV_SYN, SYN_REPORT, 0))
        self.assertIn(" jack=4\n", self.status())
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.hal.write_text("")
        self.unplug()
        self.assertIn(" jack=0\n", self.status())
        self.assertEqual([line for line in self.log() if line.startswith("speech route")], ["speech route 1"])


class StartsPlugged(Jack):
    switches = 1 << MICROPHONE

    def test_the_switches_at_start_count(self):
        self.assertIn(" jack=4\n", self.status())
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.assertIn("speech open 4", self.log())


class Media(Jack):
    def test_media_plays_on_the_headset_and_an_unplug_pauses_it_before_the_route_moves(self):
        self.plug4()
        clip = self.wav("song.wav", 4)
        self.start(f"play {clip}")
        self.opened(4)
        self.wait(lambda: self.pcm_size() > 20000, "audio written")
        self.unplug()
        self.assertIn("paused=1", self.status())
        time.sleep(.1)
        size = self.pcm_size()
        time.sleep(.3)
        self.assertEqual(self.pcm_size(), size)                 # nothing more is written...
        self.assertNotIn("open_stream 2", self.log())           # ...and nothing opened on the loudspeaker
        self.assertEqual(self.request("resume"), "OK\n")        # the user plays it again: on the loudspeaker
        self.opened(2)
        self.assertIn("close_stream 4", self.log())
        self.wait(lambda: self.pcm_size() > size, "playing again")

    def test_plugging_in_moves_playing_media_to_the_headset_without_a_pause(self):
        clip = self.wav("song.wav", 4)
        self.start(f"play {clip}")
        self.opened(2)
        self.plug3()
        self.opened(8)
        self.assertIn("close_stream 2", self.log())
        self.assertIn("paused=0", self.status())

    def test_an_unplug_pauses_a_music_stream_too(self):
        self.plug4()
        music = self.start("stream 48000 2", writing=True)
        self.assertTrue(music.recv(64).startswith(b"READY"))
        music.sendall(b"\x01\x00" * 48000)
        self.opened(4)
        self.unplug()
        self.assertIn("paused=1", self.status())
        self.assertEqual(self.request("stream-resume"), "OK\n")
        music.sendall(b"\x01\x00" * 48000)
        self.opened(2)

    def test_paused_media_is_left_paused_and_moves_when_resumed(self):
        self.plug4()
        clip = self.wav("song.wav", 4)
        self.start(f"play {clip}")
        self.opened(4)
        self.assertEqual(self.request("pause"), "OK\n")
        self.unplug()
        self.plug3()
        self.assertEqual(self.request("resume"), "OK\n")
        self.opened(8)
        self.assertNotIn("open_stream 2", self.log())


class Sonification(Jack):
    def test_ring_alarm_alert_and_preview_sound_on_the_loudspeaker_and_the_headset(self):
        self.plug4()
        for command, stop in (("ring {}", "ring-stop"), ("alarm {}", "alarm-stop"), ("alert {}", "alert-stop"),
                              ("preview {}", "stop")):
            self.hal.write_text("")
            self.start(command.format(self.wav("tone.wav", 2)))
            self.opened(6)
            self.assertEqual(self.request(stop), "OK\n")

    def test_an_unplug_never_pauses_a_ring_it_goes_on_from_the_loudspeaker(self):
        self.plug3()
        self.start(f"ring {self.wav('ring.wav', 1)}")
        self.opened(10)
        self.unplug()
        self.opened(2)
        self.assertIn("paused=0", self.status())
        self.assertEqual(self.request("ring-stop"), "OK\n")

    def test_a_notification_on_the_headset_is_6_dB_down_and_a_ring_is_not(self):
        self.plug4()
        tone = self.wav("tone.wav", .2, value=10000)
        self.assertEqual(self.request(f"notify {tone}"), "OK\n")
        self.assertIn("open_stream 6", self.log())
        self.assertEqual(set(self.samples()), {10000 * 70 * 501 // 100000})          # 3507: x 0.501
        self.pcm.unlink()
        self.start(f"ring {tone}")
        self.wait(lambda: self.pcm_size() > 0, "ring written")
        self.assertEqual(self.request("ring-stop"), "OK\n")
        self.assertEqual(set(self.samples()), {10000 * 70 // 100})

    def test_quiet_mode_keeps_sonification_off_the_loudspeaker(self):
        self.quiet.touch()
        self.plug4()
        self.assertEqual(self.request(f"notify {self.wav('tone.wav', .1)}"), "SKIPPED quiet\n")
        self.assertEqual(self.request(f"preview {self.wav('tone.wav', .1)}"), "OK\n")
        self.assertIn("open_stream 4", self.log())
        self.assertNotIn("open_stream 6", self.log())


class Recording(Jack):
    def test_the_headset_microphone_records_and_a_plug_mid_recording_moves_it(self):
        target = self.dir / "note.wav"
        recorder = self.start(f"record {target}")
        self.assertTrue(recorder.recv(64).startswith(b"RECORDING "))
        self.assertIn("input_open 80000004", self.log())
        self.plug4()
        self.wait(lambda: "input_open 80000010" in self.log(), "headset microphone")
        self.unplug()
        self.wait(lambda: self.log().count("input_open 80000004") == 2, "phone microphone again")
        self.plug3()                                           # headphones: no microphone of their own
        time.sleep(.2)
        self.assertEqual(self.request("record-stop"), "OK\n")
        self.assertTrue(target.exists() and target.stat().st_size > 44)
        self.assertEqual(self.log().count("input_close"), 3)


class Calls(Jack):
    def routes(self):
        return [line for line in self.log() if line.startswith(("speech open", "speech route"))]

    def test_a_call_starts_on_the_headset_and_its_microphone(self):
        self.plug4()
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.assertEqual(self.routes(), ["speech open 4"])
        self.assertIn("call=4", self.status())
        self.assertEqual(self.earpiece(), "0")                    # SAR head profile off: not at the ear

    def test_plug_and_unplug_during_an_earpiece_call(self):
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.assertEqual(self.earpiece(), "1")
        self.plug3()
        self.assertIn("call=8", self.status())
        self.unplug()
        self.assertIn("call=1", self.status())
        self.assertEqual(self.routes(), ["speech open 1", "speech route 8", "speech route 1"])
        self.assertEqual(self.earpiece(), "1")

    def test_a_loudspeaker_call_goes_to_the_headset_and_back_to_the_loudspeaker(self):
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.assertEqual(self.request("call speaker"), "OK\n")
        self.plug4()
        self.assertIn("call=4", self.status())
        self.unplug()
        self.assertIn("call=2", self.status())
        self.assertEqual(self.routes(), ["speech open 1", "speech route 2", "speech route 4", "speech route 2"])

    def test_leaving_the_loudspeaker_or_ending_the_call_forgets_it(self):
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.assertEqual(self.request("call speaker"), "OK\n")
        self.plug4()
        self.assertEqual(self.request("call receiver"), "OK\n")     # the user goes back to the headset
        self.unplug()
        self.assertIn("call=1", self.status())
        self.assertEqual(self.request("call speaker"), "OK\n")
        self.assertEqual(self.request("call-idle"), "OK\n")
        self.assertEqual(self.request("call receiver"), "OK\n")     # a new call
        self.plug4()
        self.unplug()
        self.assertIn("call=1", self.status())

    def test_the_loudspeaker_is_chosen_with_a_headset_in(self):
        self.plug4()
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.assertEqual(self.request("call speaker"), "OK\n")
        self.assertIn("call=2", self.status())
        self.unplug()
        self.assertIn("call=2", self.status())

    def test_quiet_mode_never_unplugs_a_call_onto_the_loudspeaker(self):
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.assertEqual(self.request("call speaker"), "OK\n")
        self.plug4()
        self.quiet.touch()
        self.unplug()
        self.assertIn("call=1", self.status())

    def test_every_route_change_reapplies_level_and_microphone_to_the_new_device(self):
        self.assertEqual(self.request("call receiver"), "OK\n")
        self.assertEqual(self.request("mute 1"), "OK\n")
        self.hal.write_text("")
        self.plug4()
        self.status()
        log = self.log()
        self.assertIn("speech route 4", log)
        tail = log[log.index("speech route 4"):]
        self.assertTrue(any(line.startswith("analog_level stream 0 device 4 ") for line in tail), tail)
        self.assertIn("mute 1", tail)


if __name__ == "__main__":
    unittest.main(verbosity=2)

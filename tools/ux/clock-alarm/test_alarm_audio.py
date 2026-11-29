#!/usr/bin/python3 -B
"""Host tests of the audio service's `alarm` command against every other sound, with the fake HAL.

    python3 -I -B tools/ux/clock-alarm/test_alarm_audio.py

Builds build/tools/flip-audiod.c (CLOCK_AUDIOD=<file.c> tests that file instead; run_mutations.py passes mutated
copies). The service fixture (socket, fake HAL trace, markers) is
the ring tests' (tools/ux/sound-profile-service/test_ring.py), reused, not copied; its own tests are not run here.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
from pathlib import Path
import sys
import time
import unittest
import wave

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ALARM_MS = 600                       # the host build's alarm bound (production: 30 minutes, checked in the source)


os.environ["SPS_AUDIOD"] = os.environ.get("CLOCK_AUDIOD") or str(ROOT / "build/tools/flip-audiod.c")
loader = importlib.machinery.SourceFileLoader("test_ring", str(ROOT / "tools/ux/sound-profile-service/test_ring.py"))
test_ring = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
loader.exec_module(test_ring)
drain = test_ring.drain
CLIENT = Path(os.environ["SPS_AUDIOD"]).parents[1] / "rootfs-overlay/usr/local/sbin/flip-audio-native"
if not CLIENT.exists():                              # the client of the same tree as the daemon under test
    CLIENT = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-audio-native"


class Alarm(test_ring.Ring):
    def setUp(self):
        os.environ["FLIP_AUDIO_ALARM_MS"] = str(ALARM_MS)
        super().setUp()

    def alarm(self, path=None):
        self.assertEqual(self.request(f"alarm {path or self.tone}"), b"OK\n")

    def alarming(self):
        """The alarm worker is alive: a preview is skipped as busy and the loudspeaker stream is still open."""
        return self.ringing()

    def test_alarm_loops_until_each_stop_trigger(self):
        for trigger in ("stop", "alarm-stop", "idle", "call receiver", "call speaker"):
            with self.subTest(trigger=trigger):
                self.alarm()
                time.sleep(.25)                       # five times the file: only a loop is still playing
                self.assertTrue(self.alarming())
                closed = self.trace().count("close_stream 2")
                self.assertEqual(self.request(trigger), b"OK\n")
                self.assertTrue(self.wait_ended(.5, closed), self.trace())
                if trigger.startswith("call "):
                    self.assertEqual(self.request("idle"), b"OK\n")
                self.assertEqual(self.request(f"notify {self.short}"), b"OK\n")

    def test_call_and_ring_controls_and_routes_leave_the_alarm(self):
        self.alarm()
        for command, expected in (("call-idle", b"OK\n"), ("ring-stop", b"OK\n"), ("alert-stop", b"OK\n"),
                                  ("media-stop", b"OK\n"), ("route headphone", b"OK\n"), ("route receiver", b"OK\n"),
                                  ("route speaker", b"OK\n"), ("volume 30", b"OK\n"), ("pause", b"ERROR no playback\n"),
                                  ("resume", b"ERROR no playback\n"), (f"alarm {self.tone}", b"OK\n")):
            with self.subTest(command=command):
                self.assertEqual(self.request(command), expected)
                self.assertTrue(self.alarming())
        self.assertEqual([line for line in self.trace() if "_stream" in line], ["open_stream 2"])   # never reopened
        self.assertEqual(self.request("alarm-stop"), b"OK\n")

    def test_alarm_is_on_the_loudspeaker_whatever_the_media_route(self):
        for route in ("headphone", "receiver"):
            with self.subTest(route=route):
                self.assertEqual(self.request(f"route {route}"), b"OK\n")
                self.alarm()
                self.assertEqual([line for line in self.trace() if line.startswith("open_stream")][-1], "open_stream 2")
                self.assertEqual(self.request("alarm-stop"), b"OK\n")

    def test_alarm_sounds_with_the_call_silenced_marker_and_is_refused_quiet_muted_or_in_a_call(self):
        self.silenced.touch()                         # a silenced call ring is not a silenced alarm
        self.alarm()
        self.assertTrue(self.alarming())
        self.assertEqual(self.request("alarm-stop"), b"OK\n")
        self.silenced.unlink()
        opened = self.trace().count("open_stream 2")
        self.quiet.touch()
        self.assertEqual(self.request(f"alarm {self.tone}"), b"SKIPPED quiet\n")
        self.quiet.unlink()
        self.assertEqual(self.request("volume 0"), b"OK\n")
        self.assertEqual(self.request(f"alarm {self.tone}"), b"SKIPPED volume muted\n")
        self.assertEqual(self.request("volume 40"), b"OK\n")
        self.assertEqual(self.request("call receiver"), b"OK\n")
        self.assertEqual(self.request(f"alarm {self.tone}"), b"ERROR call in progress\n")
        self.assertEqual(self.trace().count("open_stream 2"), opened)
        self.assertEqual(self.request("idle"), b"OK\n")

    def test_a_ring_ends_the_alarm_and_an_alarm_never_ends_a_ring(self):
        self.alarm()
        self.ring()                                    # an incoming call: the ring wins
        self.assertTrue(self.ringing())
        self.assertEqual(self.request(f"alarm {self.tone}"), b"ERROR ringing\n")
        self.assertEqual(self.request("alarm-stop"), b"OK\n")    # not the ring's stop
        self.assertTrue(self.ringing())
        self.assertEqual(self.request("ring-stop"), b"OK\n")
        self.assertTrue(self.wait_ended(.5))
        self.alarm()                                   # after the call the interface rings the alarm again
        self.assertTrue(self.alarming())
        self.assertEqual(self.request("alarm-stop"), b"OK\n")

    def test_later_sounds_and_recorder_are_refused_and_the_alarm_continues(self):
        recording = Path(self.directory.name) / "voice.wav"
        self.alarm()
        for command in (f"play {self.long}", f"playat 0 {self.long}", f"alert {self.long}", "tone",
                        f"record {recording}"):
            with self.subTest(command=command.split()[0]):
                self.assertEqual(self.request(command), b"ERROR alarm\n")
                self.assertTrue(self.alarming())
        self.assertEqual(recording.stat().st_size, 0)          # nothing recorded (the client removes a refused one)
        for command in (f"preview {self.short}", "preview", f"notify {self.short}"):
            with self.subTest(command=command.split()[0]):
                self.assertEqual(self.request(command), b"SKIPPED audio busy\n")
                self.assertTrue(self.alarming())
        self.assertEqual(self.trace().count("open_stream 2"), 1)
        self.assertEqual(self.request("alarm-stop"), b"OK\n")

    def test_alarm_interrupts_media_voice_notes_alerts_previews_notify_and_paused_media(self):
        for command in (f"play {self.long}", f"playat 0 {self.long}", f"preview {self.long}",
                        f"notify {self.long}", "tone"):
            with self.subTest(command=command.split()[0]), self.background(command) as earlier:
                if command.startswith("playat"):
                    self.assertTrue(earlier.recv(64).startswith(b"PLAYING "))
                self.alarm()
                self.assertTrue(drain(earlier).endswith(b"ERROR playback cancelled\n"))
                self.assertTrue(self.alarming())
                self.assertEqual(self.request("alarm-stop"), b"OK\n")
        with self.background(f"play {self.long}") as music:
            self.assertEqual(self.request("pause"), b"OK\n")
            self.alarm()
            self.assertEqual(drain(music), b"ERROR playback cancelled\n")
            self.assertEqual(self.request("alarm-stop"), b"OK\n")

    def test_a_sounding_emergency_alert_keeps_the_speaker(self):
        with self.background(f"alert {self.long}") as alert:
            self.assertEqual(self.request(f"alarm {self.tone}"), b"ERROR alert in progress\n")
            self.assertEqual(self.request("alert-stop"), b"OK\n")
            drain(alert)
        self.alarm()                                   # once the alert has ended, the alarm sounds
        self.assertTrue(self.alarming())
        self.assertEqual(self.request("alarm-stop"), b"OK\n")

    def test_alarm_ends_a_recording_and_the_recording_is_kept(self):
        recording = Path(self.directory.name) / "voice.wav"
        with self.background(f"record {recording}") as recorder:
            self.assertTrue(recorder.recv(64).startswith(b"RECORDING "))
            time.sleep(.1)
            self.alarm()
            self.assertTrue(drain(recorder).endswith(b"OK\n"))
            with wave.open(str(recording)) as saved:
                self.assertGreater(saved.getnframes(), 0)
            self.assertTrue(self.alarming())
            self.assertEqual(self.request("alarm-stop"), b"OK\n")

    def test_alarm_ends_at_its_own_bound_not_the_ring_bound(self):
        self.alarm()
        time.sleep(test_ring.BOUND_MS / 1000 + .1)    # past the ring bound (400 ms): still sounding
        self.assertTrue(self.alarming())
        self.assertTrue(self.wait_ended(ALARM_MS / 1000 + 1), self.trace())
        self.assertEqual(self.request(f"play {self.short}"), b"OK\n")

    def test_production_bound_is_thirty_minutes(self):
        text = self.source.read_text()
        start = text.index("static long long alarm_limit_ms(void)")
        body = text[start:text.index("}", text.index("#endif", start))]
        self.assertIn("return 30 * 60000;", body)
        self.assertIn("p->limit_ms = alarm ? alarm_limit_ms() : 0;", text)

    def test_bad_alarm_file_falls_back_to_the_tone_and_still_loops(self):
        bad = Path(self.directory.name) / "bad.wav"; bad.write_bytes(b"nope")
        self.alarm(bad)
        time.sleep(.3)
        self.assertTrue(self.alarming())
        missing = Path(self.directory.name) / "missing.wav"
        self.assertEqual(self.request(f"alarm {missing}"), b"OK\n")              # the running alarm goes on
        self.assertEqual(self.request("alarm-stop"), b"OK\n")

    def test_no_thread_descriptor_or_memory_growth_over_60_alarms(self):
        proc = Path(f"/proc/{self.process.pid}")
        def usage():
            rss = next(int(line.split()[1]) for line in (proc / "status").read_text().splitlines()
                       if line.startswith("VmRSS:"))
            return len(list((proc / "fd").iterdir())), len(list((proc / "task").iterdir())), rss
        self.alarm(); self.assertEqual(self.request("stop"), b"OK\n")
        fds, tasks, rss = usage()
        for n in range(60):
            self.alarm()
            if n % 4 == 3:
                self.ring()                                                     # a call ends it
                self.assertEqual(self.request("ring-stop"), b"OK\n")
            else:
                self.assertEqual(self.request(("stop", "alarm-stop", "idle")[n % 4]), b"OK\n")
        self.assertEqual(self.request("stop"), b"OK\n")
        after = usage()
        self.assertEqual(after[:2], (fds, tasks), after)
        self.assertLess(after[2] - rss, 512, after)
        self.assertEqual(self.trace().count("open_stream 2"), self.trace().count("close_stream 2"))

    def test_client_reports_a_muted_alarm_as_skipped_and_resolves_the_path(self):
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
        self.assertEqual(run("alarm", str(self.tone)), 2)
        self.assertEqual(self.request("volume 50"), b"OK\n")
        relative = os.path.relpath(self.tone)
        self.assertEqual(run("alarm", relative), 0)                              # made absolute by the client
        self.assertEqual(run("play", str(self.short)), 1)                        # refused while the alarm sounds
        self.assertEqual(run("alarm-stop"), 0)


for name in dir(test_ring.Ring):                     # the ring tests run in their own file, not twice
    if name.startswith("test_") and name not in Alarm.__dict__:
        setattr(Alarm, name, None)
del test_ring.Ring                                   # not collected from this module either

if __name__ == "__main__":
    unittest.main(verbosity=1)

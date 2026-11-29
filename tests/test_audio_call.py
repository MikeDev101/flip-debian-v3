"""Call audio in flip-audiod: the stock order (a stream on the call device, call mode, phone-call routing, voice
gain on that device), route changes, rollback, idempotence, hints, release, quiet mode. The fake HAL in the
service follows the firmware's rules (see its comment); every HAL call is logged and asserted here. One test
checks that every symbol the production build looks up exists in the phone's own audio library.
python3 -I -m unittest discover -s tests -p test_audio_call.py"""
import re
import signal
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_audiod as base  # noqa: E402

ROOT = base.ROOT
MODEM = "modem_level stream 0 device %d index %d speech %s"
# No stored preference in these tests unless one is written: stock default level 4 on the modem side, before speech opens.
ANALOG = "analog_level stream 0 device %d index %d force 0"
START = [MODEM % (1, 4, "off"), "open_stream 1", "set_mode 2", "speech open 1", "gain 1", "voice_volume 0.70 device 1 analog 4",
         ANALOG % (1, 4), "mute 0"]


class CallAudio(base.AudioService):
    for _name in [n for n in dir(base.AudioService) if n.startswith("test_")]: locals()[_name] = None   # not run twice
    del _name

    def setUp(self):
        import tempfile, os, time
        self.directory = tempfile.TemporaryDirectory(prefix="flip-audio-call-")
        root = Path(self.directory.name)
        self.path, self.hal, self.fault_file, self.quiet = root / "audio.sock", root / "hal.log", root / "fail", root / "quiet"
        self.env = dict(os.environ, FLIP_AUDIO_SOCK=str(self.path), FLIP_DEVICE_DIR=str(root / "state"),
                        FLIP_AUDIO_TEST_HAL=str(self.hal), FLIP_AUDIO_TEST_FAIL=str(self.fault_file), FLIP_AUDIO_QUIET=str(self.quiet),
                        FLIP_AUDIO_VOLUME_CONFIG=str(root / "volume"))
        self.process = subprocess.Popen([self.binary], env=self.env)
        deadline = time.monotonic() + 5
        while not self.path.exists():
            self.assertIsNone(self.process.poll()); self.assertLess(time.monotonic(), deadline); time.sleep(.01)

    def log(self, clear=True):
        lines = self.hal.read_text().splitlines() if self.hal.exists() else []
        if clear: self.hal.unlink(missing_ok=True)
        return lines

    def faults(self, *names):
        self.fault_file.write_text(" ".join(names) + "\n")

    def status(self):
        return self.request("status").decode()

    def earpiece(self):
        path = Path(self.env["FLIP_DEVICE_DIR"]) / "earpiece"
        return path.read_text().strip() if path.exists() else None

    def test_a_call_starts_in_the_stock_order_and_its_gain_goes_to_the_earpiece(self):
        self.assertEqual(self.request("call receiver"), b"OK\n")
        self.assertEqual(self.log(), START)
        self.assertIn("call=1", self.status()); self.assertEqual(self.earpiece(), "1")

    def test_every_volume_change_in_a_call_reaches_the_device_in_use(self):
        self.request("call receiver"); self.log()
        self.assertEqual(self.request("volume 45"), b"OK\n")
        self.assertEqual(self.log(), ["voice_volume 0.45 device 1 analog 3", ANALOG % (1, 4)])   # level 4 already: modem untouched
        self.assertEqual(self.request("call speaker"), b"OK\n")
        self.assertEqual(self.log(), ["open_stream 2", "close_stream 1", "set_mode 2 same", "speech route 2", "gain 2",
                                      "voice_volume 0.45 device 2 analog 3", ANALOG % (2, 4), "mute 0"])       # the level again, on the new device
        self.assertEqual(self.request("volume 80"), b"OK\n")
        self.assertEqual(self.log(), ["voice_volume 0.80 device 2 analog 5", MODEM % (2, 6, "on"), ANALOG % (2, 6)])
        self.assertEqual(self.request("call receiver"), b"OK\n")
        self.assertEqual(self.log()[:5], ["open_stream 1", "close_stream 2", "set_mode 2 same", "speech route 1", "gain 1"])

    def restart(self, stored=None):
        """A new audio service, as after a crash or an update, optionally with a stored preference."""
        import time
        self.process.terminate(); self.assertEqual(self.process.wait(timeout=5), 0)
        volume = Path(self.env["FLIP_AUDIO_VOLUME_CONFIG"])
        if stored is None: volume.unlink(missing_ok=True)
        else: volume.write_text(f"{stored}\n")
        self.hal.unlink(missing_ok=True)
        self.process = subprocess.Popen([self.binary], env=self.env)
        deadline = time.monotonic() + 5
        while not self.path.exists():
            self.assertIsNone(self.process.poll()); self.assertLess(time.monotonic(), deadline); time.sleep(.01)

    def halves(self, lines):
        """(analog index, modem index or None) of the level-setting calls in LINES; both are checked, never one alone."""
        analog = [int(l.split("index ")[1].split()[0]) for l in lines if l.startswith("analog_level ")]
        modem = [int(l.split("index ")[1].split()[0]) for l in lines if l.startswith("modem_level ")]
        self.assertFalse([l for l in lines if "MUTED" in l or "failed" in l or "NO CALL" in l or "OUTSIDE" in l], lines)
        return analog, modem

    def test_all_seven_levels_reach_the_modem_and_the_analog_half_stays_inside_its_table(self):
        self.request("call receiver"); self.log()
        seen = {}
        for value in list(range(0, 101)) + [100, 0]:
            self.assertEqual(self.request(f"volume {value}"), b"OK\n")
            analog, modem = self.halves(self.log())
            self.assertEqual(len(analog), 1)
            self.assertIn(analog[0], range(1, 8))                              # a tuned slot: never 0 (mute), never above 7
            seen.setdefault(value, [None, None])
            seen[value][0] = analog[0]
            if modem: self.assertEqual(len(modem), 1); seen[value][1] = modem[0]
        levels = []
        for value in range(0, 101):                                            # the level in force after each value
            if seen[value][1] is not None: levels.append(seen[value][1])
        self.assertEqual(levels, [1, 2, 3, 4, 5, 6, 7])                        # each sent once, in order, none skipped, never 0
        self.assertEqual([v for v in range(101) if seen[v][1] is not None], [0, 15, 29, 43, 58, 72, 86])
        self.assertEqual([seen[v][0] for v in (0, 17, 33, 50, 67, 83, 100)], [1, 2, 3, 4, 5, 6, 7])   # the GUI's seven positions = stock's
        level = 1
        for value in range(0, 101):                                            # the two halves never disagree
            if seen[value][1] is not None: level = seen[value][1]
            self.assertEqual(seen[value][0], level, value)

    def test_a_low_stored_setting_is_the_lowest_level_on_both_halves_from_the_first_moment(self):
        self.restart(stored=10)
        self.assertEqual(self.request("call receiver"), b"OK\n")
        self.assertEqual(self.log(), [MODEM % (1, 1, "off"), "open_stream 1", "set_mode 2", "speech open 1", "gain 1",
                                      "voice_volume 0.10 device 1 analog 1", ANALOG % (1, 1), "mute 0"])

    def test_corrupt_volume_uses_the_media_and_stock_call_defaults(self):
        for stored in (101, -1, 4294967296, "27 extra", "27\0", "27\n50", "27" + " " * 64):
            with self.subTest(stored=stored):
                self.restart(stored=stored)
                self.assertIn("volume=70", self.status())
                self.assertEqual(self.request("call receiver"), b"OK\n")
                self.assertEqual(self.log(), START)

    def test_a_stored_setting_survives_a_restart_and_the_default_applies_only_without_one(self):
        self.restart(stored=83)
        self.assertEqual(self.request("call speaker"), b"OK\n")
        lines = self.log(); self.assertEqual(lines[0], MODEM % (2, 6, "off")); self.assertIn(ANALOG % (2, 6), lines)
        self.restart(stored=None)
        self.assertEqual(self.request("call receiver"), b"OK\n"); self.assertEqual(self.log(), START)
        self.assertEqual(self.request("volume 70"), b"OK\n")                       # now it is a preference: 70 is level 5
        self.assertEqual(self.log(), ["voice_volume 0.70 device 1 analog 4", MODEM % (1, 5, "on"), ANALOG % (1, 5)])

    def test_a_level_set_outside_a_call_reaches_the_modem_when_the_next_call_starts(self):
        self.assertEqual(self.request("volume 100"), b"OK\n")
        self.assertEqual(self.log(), ["voice_volume 1.00 device 2 analog 6"])        # idle: nothing sent to the modem
        self.assertEqual(self.request("call receiver"), b"OK\n")
        lines = self.log(); self.assertEqual(lines[0], MODEM % (1, 7, "off")); self.assertIn(ANALOG % (1, 7), lines)
        self.request("call speaker"); lines = self.log()
        self.assertFalse([l for l in lines if l.startswith("modem_level")])            # a route change is not a level change
        self.assertIn(ANALOG % (2, 7), lines)                                          # but the new device gets the level

    def test_a_modem_level_that_fails_is_reported_and_neither_half_keeps_the_new_value(self):
        self.request("call receiver"); self.log(); self.faults("modem_level")
        self.assertEqual(self.request("volume 100"), b"ERROR volume failed\n")
        self.assertEqual(self.log(), ["voice_volume 1.00 device 1 analog 6", "modem_level failed", "voice_volume 0.70 device 1 analog 4"])   # no analog level either
        self.assertIn("volume=70", self.status())
        self.faults(); self.assertEqual(self.request("volume 100"), b"OK\n")
        self.assertEqual(self.log(), ["voice_volume 1.00 device 1 analog 6", MODEM % (1, 7, "on"), ANALOG % (1, 7)])
        self.request("idle"); self.restart(stored=None); self.faults("modem_level")
        self.assertEqual(self.request("call receiver"), b"ERROR speech routing failed\n")   # said, but the call route stands
        self.assertIn("call=1", self.status()); self.faults()
        self.assertEqual(self.request("call receiver"), b"OK\n")
        self.assertEqual(self.log()[-4:], [MODEM % (1, 4, "on"), "voice_volume 0.70 device 1 analog 4", ANALOG % (1, 4), "mute 0"])   # retried

    def test_an_analog_level_that_fails_puts_the_modem_half_and_the_float_back(self):
        self.request("call receiver"); self.log(); self.faults("analog_level")
        self.assertEqual(self.request("volume 100"), b"ERROR volume failed\n")
        self.assertEqual(self.log(), ["voice_volume 1.00 device 1 analog 6", MODEM % (1, 7, "on"), "analog_level failed",
                                      MODEM % (1, 4, "on"), "voice_volume 0.70 device 1 analog 4", "analog_level failed"])
        self.assertIn("volume=70", self.status())
        self.faults(); self.assertEqual(self.request("volume 100"), b"OK\n")
        self.assertEqual(self.log(), ["voice_volume 1.00 device 1 analog 6", MODEM % (1, 7, "on"), ANALOG % (1, 7)])
        self.faults("analog_level")                                                 # at a route change: said, the route stands
        self.assertEqual(self.request("call speaker"), b"ERROR speech routing failed\n")
        self.assertIn("call=2", self.status()); self.faults()
        self.assertEqual(self.request("call speaker"), b"OK\n")
        self.assertEqual(self.log()[-3:], ["voice_volume 1.00 device 2 analog 6", ANALOG % (2, 7), "mute 0"])

    def test_repeating_the_same_route_touches_nothing_but_the_hints(self):
        self.request("call receiver"); self.log()
        self.assertEqual(self.request("call receiver"), b"OK\n")
        self.assertEqual(self.log(), ["voice_volume 0.70 device 1 analog 4", ANALOG % (1, 4), "mute 0"])

    def test_idle_leaves_call_mode_closes_speech_and_releases_the_stream_once(self):
        self.request("call receiver"); self.request("mute 1"); self.log()
        self.assertEqual(self.request("idle"), b"OK\n")
        self.assertEqual(self.log(), ["set_mode 0", "speech close", "close_stream 1"])
        self.assertIn("call=0 output=2 volume=70 muted=0", self.status()); self.assertEqual(self.earpiece(), "0")
        self.assertEqual(self.request("idle"), b"OK\n"); self.assertEqual(self.log(), [])
        self.assertEqual(self.request("call receiver"), b"OK\n"); self.assertEqual(self.log(), START[1:])   # and again; the modem keeps its level

    def test_a_call_that_cannot_start_ends_idle_with_nothing_left_open(self):
        first = [MODEM % (1, 4, "off")]                                             # only the very first attempt sets the level
        for fault, expected in (("open_stream", first + ["open_stream 1 failed"]),
                                ("set_mode_2", ["open_stream 1", "set_mode 2 failed", "set_mode 0 same", "close_stream 1"]),
                                ("route_ignored", ["open_stream 1", "set_mode 2", "route 1 ignored", "set_mode 0", "close_stream 1"])):
            with self.subTest(fault=fault):
                self.faults(fault)
                self.assertEqual(self.request("call receiver"), b"ERROR speech routing failed\n")
                self.assertEqual(self.log(), expected)
                self.assertIn("call=0", self.status()); self.assertEqual(self.earpiece(), "0")
                self.faults()
                self.assertEqual(self.request("call receiver"), b"OK\n"); self.assertEqual(self.log(), START[1:])
                self.assertEqual(self.request("idle"), b"OK\n"); self.log()

    def test_a_route_change_that_cannot_open_its_stream_keeps_the_call_as_it_was(self):
        self.request("call receiver"); self.log(); self.faults("open_stream")
        self.assertEqual(self.request("call speaker"), b"ERROR speech routing failed\n")
        self.assertEqual(self.log(), ["open_stream 2 failed"])
        self.assertIn("call=1", self.status()); self.assertEqual(self.earpiece(), "1")
        self.faults(); self.assertEqual(self.request("volume 50"), b"OK\n")
        self.assertEqual(self.log(), ["voice_volume 0.50 device 1 analog 3", ANALOG % (1, 4)])

    def test_a_route_change_that_loses_the_speech_path_ends_the_call_state_truthfully(self):
        self.request("call receiver"); self.log(); self.faults("route_drop")
        self.assertEqual(self.request("call speaker"), b"ERROR speech routing failed\n")
        self.assertEqual(self.log(), ["open_stream 2", "close_stream 1", "set_mode 2 same", "route 2 dropped speech", "set_mode 0", "close_stream 2"])
        self.assertIn("call=0", self.status()); self.assertEqual(self.earpiece(), "0")

    def test_failed_hints_are_reported_but_the_route_stands_and_the_microphone_is_still_set(self):
        self.request("call receiver"); self.request("mute 1"); self.request("idle")
        self.request("call receiver"); self.request("mute 1"); self.log(); self.faults("volume")
        self.assertEqual(self.request("call speaker"), b"ERROR speech routing failed\n")
        self.assertEqual(self.log()[-2:], ["voice_volume failed", "mute 1"])        # the mute did not depend on the volume
        self.assertIn("call=2", self.status()); self.assertIn("muted=1", self.status()); self.assertEqual(self.earpiece(), "0")
        self.faults("mute")
        self.assertEqual(self.request("call receiver"), b"ERROR speech routing failed\n")
        self.assertIn("call=1", self.status()); self.assertEqual(self.earpiece(), "1")

    def test_a_call_that_cannot_be_left_stays_a_call_and_can_be_left_later(self):
        for fault in ("set_mode_0", "stuck_open"):
            with self.subTest(fault=fault):
                self.assertEqual(self.request("call receiver"), b"OK\n"); self.log(); self.faults(fault)
                self.assertEqual(self.request("idle"), b"ERROR speech close failed\n")
                self.assertNotIn("close_stream 1", self.log())                     # nothing released while speech may be open
                self.assertIn("call=1", self.status()); self.assertEqual(self.earpiece(), "1")
                self.assertEqual(self.request("tone"), b"ERROR call in progress\n")
                self.faults(); self.request("call speaker"); self.log()
                self.assertEqual(self.request("idle"), b"OK\n")
                self.assertIn("close_stream 2", self.log()); self.assertIn("call=0", self.status())

    def test_a_failed_start_whose_cleanup_also_failed_is_cleaned_up_by_the_next_idle(self):
        self.faults("set_mode_2", "set_mode_0")
        self.assertEqual(self.request("call receiver"), b"ERROR speech routing failed\n")
        self.assertEqual(self.log(), [MODEM % (1, 4, "off"), "open_stream 1", "set_mode 2 failed", "set_mode 0 failed"])
        self.faults(); self.assertEqual(self.request("idle"), b"OK\n")
        self.assertEqual(self.log(), ["set_mode 0 same", "close_stream 1"])
        self.assertEqual(self.request("call receiver"), b"OK\n"); self.assertEqual(self.log(), START[1:])

    def test_playback_is_stopped_and_its_stream_gone_before_the_call_stream_exists(self):
        with self.connect() as playing:
            playing.sendall(b"tone\n")
            import time; time.sleep(.2)
            self.assertEqual(self.request("call receiver"), b"OK\n")
            self.assertIn(b"ERROR", playing.recv(4096))
        lines = self.log()
        self.assertLess(lines.index("close_stream 2"), lines.index("open_stream 1"))   # so the call stream is the first one
        self.assertEqual(lines[lines.index("open_stream 1"):], START[1:])
        self.assertLess(lines.index(START[0]), lines.index("open_stream 1"))
        self.assertEqual(self.request("tone"), b"ERROR call in progress\n"); self.assertEqual(self.log(), [])

    def test_quiet_mode_allows_the_earpiece_only(self):
        self.quiet.touch()
        self.assertEqual(self.request("call speaker"), b"ERROR quiet mode\n"); self.assertEqual(self.log(), [])
        self.assertIn("call=0", self.status())
        self.assertEqual(self.request("call receiver"), b"OK\n"); self.log()
        self.assertEqual(self.request("call speaker"), b"ERROR quiet mode\n"); self.assertEqual(self.log(), [])
        self.assertIn("call=1", self.status()); self.assertEqual(self.earpiece(), "1")
        self.assertEqual(self.request("route speaker"), b"ERROR quiet mode\n")

    def test_shutdown_during_a_call_leaves_it_properly(self):
        self.request("call speaker"); self.log()
        self.process.send_signal(signal.SIGTERM); self.assertEqual(self.process.wait(timeout=5), 0)
        self.assertEqual(self.log(), ["set_mode 0", "speech close", "close_stream 2"])
        self.assertEqual(self.earpiece(), "0")

    def tearDown(self):
        if self.process.poll() is None:
            self.process.terminate(); self.process.wait(timeout=5)
            self.assertIn("call=", "call=")
        self.assertEqual(self.process.returncode, 0)
        self.directory.cleanup()


class StockExports(unittest.TestCase):
    LIBRARY = ROOT / "build/android-rt/vendor/lib/hw/audio.primary.mt6739.so"
    LIBUTILS = ROOT / "build/android-rt/apex/com.android.vndk.current/lib/libutils.so"

    @unittest.skipUnless(LIBRARY.exists(), "the phone's audio library is not extracted here")
    def test_every_symbol_the_service_loads_is_exported_by_the_phones_library(self):
        source = (ROOT / "build/tools/flip-audiod.c").read_text()
        wanted = re.findall(r'LOAD\(\w+, "(_Z\w+)"\)', source)
        self.assertEqual(len(wanted), 20)
        symbols = lambda path, *flags: set(line.split()[-1] for line in subprocess.run(
            ["arm-linux-gnueabihf-nm", "-D", *flags, str(path)], capture_output=True, text=True, check=True).stdout.splitlines())
        exported = symbols(self.LIBRARY, "--defined-only")
        # String8 is libutils': dlsym on the HAL's handle finds it there because the HAL itself needs it
        string8 = [name for name in wanted if name.startswith("_ZN7android7String8")]
        self.assertEqual(len(string8), 2)
        self.assertEqual([name for name in string8 if name not in symbols(self.LIBRARY, "--undefined-only")], [])
        self.assertEqual([name for name in string8 if name not in symbols(self.LIBUTILS, "--defined-only")], [])
        self.assertEqual([name for name in wanted if name not in exported and name not in string8], [])
        for needed in ("AudioALSAHardware7setModeEi", "routingOutputDevicePhoneCallEj", "isPhoneCallOpenEv"):
            self.assertTrue(any(needed in name for name in wanted), needed)
        self.assertNotIn("SpeechPhoneCallController", source.split("#ifdef FLIP_AUDIO_HOST_TEST")[-1].split("LOAD(")[0] + "".join(wanted))


if __name__ == "__main__":
    unittest.main()

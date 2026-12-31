"""The person's own sounds and the system's (tools/ux/tones, build/gui/tones.c, docs/ui/sounds.md): the generator, flip-tone
with the phone's own decoder settings (FLIP_FFMPEG, else the host's ffmpeg), and the real ARM interface on mocked commands."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_ringer_mode as gui

ROOT = Path(__file__).resolve().parents[1]
MAKE, TONE = ROOT / "tools/ux/tones/make-tones.py", ROOT / "tools/ux/tones/flip-tone"
LID = "4096=1:600,4096=0:600"                                      # SW_LID: closed, open
FFMPEG = os.environ.get("FLIP_FFMPEG") or shutil.which("ffmpeg")


def tone(path, seconds, rate=48000):
    with wave.open(str(path), "wb") as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(rate)
        out.writeframes(b"".join((9000 if i % 100 < 50 else -9000).to_bytes(2, "little", signed=True) for i in range(int(seconds * rate))))


class Generator(unittest.TestCase):
    def test_every_sound_is_in_both_images_short_and_the_same_each_time(self):
        names = subprocess.run([MAKE], capture_output=True, text=True, check=True).stdout.splitlines()
        self.assertGreater(len(names), 10)
        for manifest in ("build/targets/vortex-v3/rootfs/manifest.txt", "tools/install/manifest.txt"):
            lines = (ROOT / manifest).read_text().splitlines()
            for name in names:
                self.assertIn("gen 0644 /usr/share/flip/sounds/%s.wav tools/ux/tones/make-tones.py %s" % (name.replace(" ", "/"), name), lines)
        for name in names:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                data = [subprocess.run([MAKE, *name.split()], capture_output=True, check=True).stdout for _ in range(2)]
                self.assertEqual(*data)
                file = Path(tmp, "x.wav"); file.write_bytes(data[0])
                with wave.open(str(file)) as sound:
                    self.assertEqual((sound.getframerate(), sound.getnchannels(), sound.getsampwidth()), (48000, 1, 2))
                    self.assertLess(sound.getnframes(), 2 * 48000)
                    self.assertEqual(sound.readframes(1), b"\0\0")
        self.assertEqual(subprocess.run([MAKE, "system", "none"], capture_output=True).returncode, 64)


@unittest.skipUnless(FFMPEG, "no ffmpeg")
class Added(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.work = Path(folder.name); self.store = self.work / "tones"

    def run_tone(self, *arguments):
        done = subprocess.run([TONE, *map(str, arguments)], capture_output=True, text=True,
                              env=dict(os.environ, FLIP_FFMPEG=FFMPEG, FLIP_TONES_DIR=str(self.store)))
        return done.returncode, done.stdout.strip()

    def test_a_long_song_is_cut_for_a_call_and_for_a_message(self):
        song = self.work / "My_long  song é.wav"; tone(song, 50, 8000)
        self.assertEqual(self.run_tone("add", song), (0, "OK 10"))
        self.assertEqual((self.store / "10.name").read_text(), "My long song é\n")
        for file, seconds in (("10.wav", 40), ("10.short.wav", 6)):
            with wave.open(str(self.store / file)) as sound:
                self.assertEqual((sound.getframerate(), sound.getnchannels()), (48000, 1))
                self.assertAlmostEqual(sound.getnframes() / 48000, seconds, delta=.05)
                sound.setpos(sound.getnframes() - 10)
                self.assertLess(max(abs(int.from_bytes(sound.readframes(1), "little", signed=True)) for _ in range(10)), 200, "it fades out")
            self.assertEqual((self.store / file).stat().st_mode & 0o777, 0o644)

    def test_a_removed_number_is_the_last_given_again_and_there_is_a_limit(self):
        beep = self.work / "beep.wav"; tone(beep, .1)
        self.assertEqual(self.run_tone("add", beep), (0, "OK 10"))
        self.assertEqual(self.run_tone("remove", 10), (0, "OK 10"))
        self.assertEqual([p.name for p in self.store.iterdir() if not p.name.startswith(".")], [])
        for number in [*range(11, 33), 10]:
            self.assertEqual(self.run_tone("add", beep), (0, f"OK {number}"))
        self.assertEqual(self.run_tone("add", beep), (1, "ERROR too many sounds"))

    def test_what_is_no_sound_leaves_nothing(self):
        text = self.work / "notes.mp3"; text.write_text("no sound at all")
        for path in (text, self.work / "gone.wav", self.work):
            self.assertEqual(self.run_tone("add", path), (1, "ERROR not a sound"))
        self.assertEqual([p.name for p in self.store.iterdir() if p.name != ".lock"], [])
        self.assertEqual(self.run_tone("remove", 1)[0], 64)          # a shipped one


def person(work):
    """One added sound (11, "Doorbell") and a file to add, which the mocked flip-tone makes number 12."""
    store = work / "tones-added"; store.mkdir()
    for number, name in ((11, "Doorbell"), (12, "Harbour")):
        for ending in (".wav", ".short.wav"):
            tone(store / f"{number}{ending}", .1)
        (store / f"{number}.name").write_text(name + "\n")
    (work / "mock/flip-tone").write_text("OK 12\n")
    (work / "mock/flip-media.list.files").write_text("/sounds/harbour.ogg\taudio/ogg\t1024\tharbour.ogg\t\t\n")
    system = work / "system"; system.mkdir()
    for name in ("lock", "unlock", "shutdown", "low_battery"):
        tone(system / f"{name}.wav", .1)


class Interface(unittest.TestCase):
    def go(self, keys, settings=None, **extra):
        return gui.run(keys, settings, prepare=person, FLIP_TONES_DIR="{work}/tones-added", FLIP_SYSTEM_SOUNDS="{work}/system", **extra)

    def test_add_a_ringtone(self):
        s = self.go(gui.SOUND + ",108,28:900,108,108,108,108,108,28:900,28:900,28:1500")   # Ringtone; Add sound, the last row; the folder, the file
        self.assertIn("flip-tone add /sounds/harbour.ogg", s["jobs"])
        self.assertEqual((s["title"], s["settings"]["call_sound"]), ("Sound & vibration", "12"))
        self.assertIn("Sound added", s["toasts"])
        self.assertIn("Harbour", s["texts"])

    def test_add_a_message_tone_and_hear_it(self):
        s = self.go(gui.SOUND + ",108,108,108,28:900" + ",108" * 4 + ",28:900,28:900,28:1500")
        self.assertEqual((s["title"], s["settings"].get("message_tone")), ("Sound & vibration", "12"), s["texts"])

    def test_a_refused_file_changes_nothing(self):
        def refuse(work):
            person(work); (work / "mock/flip-tone").write_text("#exit 1\nERROR not a sound\n")
        s = gui.run(gui.SOUND + ",108,28:900,108,108,108,108,108,28:900,28:900,28:1500", prepare=refuse, FLIP_TONES_DIR="{work}/tones-added")
        self.assertEqual(s["title"], "Ringtone")
        self.assertIn("Can't play this file", s["toasts"])
        self.assertNotIn("call_sound", s["settings"])

    def test_remove(self):
        s = self.go(gui.SOUND + ",108,108,108,108,108,28:900,28:900,139:1500")
        self.assertIn("flip-tone remove 11", s["jobs"])
        self.assertEqual(s["title"], "My sounds")

    def test_a_removed_sound_gives_way(self):
        s = self.go(gui.SOUND, {"call_sound": "20", "message_tone": "20"})
        self.assertIn("Rotary", s["texts"])
        self.assertIn("Success", s["texts"])

    def test_the_lid(self):
        s = self.go("108", {"ringer_mode": "2"})
        self.assertNotIn("lock.wav", s["jobs"], "not at the start")
        for mode, switch, heard in (("2", "1", True), ("1", "1", False), ("2", "0", False)):
            with self.subTest(mode=mode, switch=switch):
                s = self.go(LID, {"ringer_mode": mode, "lock_sounds": switch})
                for name in ("/lock.wav", "/unlock.wav"):
                    (self.assertIn if heard else self.assertNotIn)("system" + name, s["jobs"])

    def test_the_phone_goes_down_after_its_sound(self):
        power_off = "116=1:2200,116=0:300,108,108,28:900,139:900"
        s = self.go(power_off)
        jobs = [j for j in s["jobs"].splitlines() if "shutdown.wav" in j or j == "poweroff"]
        self.assertEqual([j.split()[0] for j in jobs], ["flip-audio-native", "poweroff"])
        for settings in ({"power_off_sound": "0"}, {"ringer_mode": "0"}):
            s = self.go(power_off, settings)
            self.assertNotIn("shutdown.wav", s["jobs"])
            self.assertIn("\npoweroff\n", s["jobs"])
        s = self.go(power_off + ":4000", FLIPUI_MOCK_DELAY_MS="20000")       # a sound that hangs
        self.assertEqual(s["jobs"].count("\npoweroff\n"), 1)

    def test_key_clicks_only_when_asked(self):
        self.assertNotIn("key tick", self.go("108,108")["device"])
        self.assertIn("key tick", self.go("108,108", {"key_sounds": "1"})["device"])
        self.assertNotIn("key tick", self.go("108,108", {"key_sounds": "1", "ringer_mode": "0"})["device"])

    def test_a_dialled_digit_makes_its_tone_and_no_click(self):
        """The owner, on the phone: with Key sounds on, the click and the touch tone of one key cut each other off."""
        def sounds(keys, **settings):
            device = self.go(keys, {"key_sounds": "1", **settings})["device"]
            return [line.split("audio key ")[1] for line in device.splitlines() if "audio key " in line]
        self.assertEqual(sounds("6:900,7,8,108"), ["5", "6", "7", "tick"])          # the first one opens the dialer
        self.assertEqual(sounds("6:900,7", dial_tones="0"), ["tick", "tick"])
        self.assertEqual(sounds("28:900,7"), ["tick", "tick"])                       # a digit in the Menu


if __name__ == "__main__":
    unittest.main()

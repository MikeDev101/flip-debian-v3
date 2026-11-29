#!/usr/bin/python3 -B
"""Host tests of the stock ringtone and notification extraction (tools/extract-ui-tones.py) on a
synthetic product image: generated Ogg tones with the stock names, rates, channels and lengths, packed with
mkfs.ext4 -d. No stock audio is used. The fixture codec is FLAC in Ogg: the tool reads any Ogg stream, and short
synthetic Vorbis files do not keep their exact length through this host's encoder (0.758 s decodes as 0.779 s); the
real Vorbis decode needs the stock product image. Needs host ffmpeg, mkfs.ext4 and debugfs. SPS_EXTRACT=<file> tests
that file instead (run_mutations.py passes mutated copies)."""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TOOL = "tools/extract-ui-tones.py"
STEREO = {"Blove", "Flow", "Fresh", "Incoming", "Silvery", "Pop"}      # as stock; every other tone is mono


def tool(work):
    return Path(os.environ.get("SPS_EXTRACT") or ROOT / TOOL)


def load(path):
    spec = importlib.util.spec_from_file_location("extract_tones", path)
    module = importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
    return module


def ogg(target, seconds, channels):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc=0.3*sin(2*PI*880*t):s=44100:d={seconds}",
                    "-ac", str(channels), "-c:a", "flac", "-f", "ogg", str(target)], check=True)


# The lengths the tool expects; the image is built from them, so a tool without the sets fails.
LENGTHS = {
    "ui": {"LowBattery": 0.497},
    "ringtones": {"Bloom": 12.931, "Blove": 25.0, "Chocolate": 10.266, "Crown": 17.998, "Dots": 8.96, "Flow": 11.781,
                  "Fountain": 8.699, "Fresh": 21.656, "Incoming": 6.743, "Primary": 5.486, "Rounded": 25.704,
                  "Silvery": 14.184, "Staircase": 6.322, "Thought": 16.327, "Vaca": 7.773},
    "notifications": {"Arcade": 1.202, "Bells": 3.109, "Code": 2.064, "Complete": 1.829, "Echoed": 1.228, "Gemi": 1.437,
                      "Guitar": 1.698, "Microtri": 0.653, "Paint": 2.351, "Pop": 2.717, "Popup": 0.758, "Success": 1.829,
                      "Wrinkle": 2.926}}


def image(directory, name, overrides=None, missing=()):
    tree = Path(directory) / (name + "-tree")
    for tones, lengths in LENGTHS.items():
        folder = tree / "media/audio" / tones
        folder.mkdir(parents=True)
        for tone, seconds in lengths.items():
            if tone not in missing:
                ogg(folder / (tone + ".ogg"), (overrides or {}).get(tone, seconds), 2 if tone in STEREO else 1)
    target = Path(directory) / (name + ".img")
    subprocess.run(["mkfs.ext4", "-q", "-F", "-d", str(tree), str(target), "24M"], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    shutil.rmtree(tree)
    return target


class Extract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.work = tempfile.TemporaryDirectory(prefix="sps-extract-")
        cls.tool = tool(cls.work.name)
        cls.module = load(cls.tool)
        cls.good = image(cls.work.name, "good")
        cls.long_fresh = image(cls.work.name, "long-fresh", overrides={"Fresh": 5.0})
        cls.no_success = image(cls.work.name, "no-success", missing=("Success",))

    @classmethod
    def tearDownClass(cls):
        cls.work.cleanup()

    def setUp(self):
        self.out = tempfile.TemporaryDirectory(prefix="sps-tones-", dir=self.work.name)
        self.addCleanup(self.out.cleanup)

    def cli(self, *arguments):
        return subprocess.run([sys.executable, "-I", "-B", str(self.tool), *map(str, arguments)],
                              capture_output=True, text=True).returncode

    def test_each_set_becomes_48_khz_mono_wav_of_the_stock_length(self):
        for tones in ("ringtones", "notifications"):
            with self.subTest(tones=tones):
                target = Path(self.out.name) / tones
                self.assertEqual(self.cli(self.good, target, tones), 0)
                self.assertEqual(sorted(p.name for p in target.iterdir()), sorted(t + ".wav" for t in LENGTHS[tones]))
                for tone, seconds in LENGTHS[tones].items():
                    with wave.open(str(target / (tone + ".wav"))) as w:
                        self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 48000))
                        self.assertAlmostEqual(w.getnframes() / 48000, seconds, delta=0.02)
                self.assertEqual(self.cli("--check", target, tones), 0)
                self.assertEqual(self.cli("--check", target, "notifications" if tones == "ringtones" else "ringtones"), 1)

    def test_ui_stays_the_default(self):
        target = Path(self.out.name) / "ui"
        self.assertEqual(self.cli(self.good, target), 0)
        self.assertEqual([p.name for p in target.iterdir()], ["low_battery.wav"])
        self.assertEqual(self.cli("--check", target), 0)
        self.assertEqual(self.cli("--check", target, "ui"), 0)

    def test_wrong_length_or_missing_tone_publishes_nothing_and_keeps_the_previous_set(self):
        target = Path(self.out.name) / "ringtones"
        self.assertEqual(self.cli(self.good, target, "ringtones"), 0)
        before = {p.name: p.read_bytes() for p in target.iterdir()}
        self.assertNotEqual(self.cli(self.long_fresh, target, "ringtones"), 0)
        self.assertEqual({p.name: p.read_bytes() for p in target.iterdir()}, before)
        fresh = Path(self.out.name) / "notifications"
        self.assertNotEqual(self.cli(self.no_success, fresh, "notifications"), 0)
        self.assertEqual(list(fresh.iterdir()) if fresh.exists() else [], [])
        self.assertEqual([p.name for p in Path(self.out.name).iterdir() if p.name.startswith(".")], [])   # no work dir

    def test_unknown_set_or_extra_argument_is_a_usage_error(self):
        target = Path(self.out.name) / "x"
        self.assertNotEqual(self.cli(self.good, target, "alarms"), 0)
        self.assertNotEqual(self.cli(self.good, target, "ringtones", "extra"), 0)
        self.assertFalse(target.exists())

    def test_table_matches_the_documented_lengths(self):
        for tones, lengths in LENGTHS.items():
            self.assertEqual({stock[:-4]: seconds for stock, (_, seconds) in self.module.TONES[tones].items()}, lengths)
            self.assertEqual({name for name, _ in self.module.TONES[tones].values()},
                             {"low_battery"} if tones == "ui" else set(lengths))       # stock names kept


if __name__ == "__main__":
    unittest.main(verbosity=1)

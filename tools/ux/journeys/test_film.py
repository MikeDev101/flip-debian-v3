#!/usr/bin/env python3
"""Tests of film.py: its parsing and fixture choices (fast, no emulator), and one short real film of opening
Settings (about 10 s: the ARM interface under qemu in the sandbox). The film test is skipped, and says so,
when qemu-arm, bwrap or a built build/gui/flip-ui is missing."""
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import film

from PIL import Image

BINARY = film.harness.ROOT / "build/gui/flip-ui"


class Parsing(unittest.TestCase):
    def test_key_script_matches_the_interface(self):
        self.assertEqual(film.key_items("28,7:300,108=1:1500,108=0"), [(28, -1, 200), (7, -1, 300), (108, 1, 1500), (108, 0, 200)])
        with self.assertRaises(ValueError):
            film.key_items("28,down")

    def test_key_labels(self):
        self.assertEqual(film.key_label(108, 1), "down held")
        self.assertEqual(film.key_label(108, 0), "down released")
        self.assertEqual(film.key_label(2, -1), "1")
        self.assertEqual(film.key_label(252, 1), "lid closed")
        self.assertEqual(film.key_label(0, -1), "")

    def test_mock_and_event_arguments(self):
        self.assertEqual(film.mock_change("flip-message.send="), (0, "flip-message.send", ""))
        self.assertEqual(film.mock_change("2500:flip-message.send=SENT\\n"), (2.5, "flip-message.send", "SENT\n"))
        for bad in ("../x=1", "..=1", "no-equals", "x/y=1"):
            with self.assertRaises(Exception):
                film.mock_change(bad)
        self.assertEqual(film.event('2000:+FLIPCALL: 4,1,1,"+15550100100"'), (2.0, '+FLIPCALL: 4,1,1,"+15550100100"'))
        with self.assertRaises(Exception):
            film.event("soon:+FLIPCALL: idle")
        self.assertEqual(film.window("1.5:3"), ("1.5:3", None, 1.5, 3.0))
        self.assertEqual(film.resolve(film.window("k2:0.5"), [1.2, 1.4]), (1.4, 1.9))
        self.assertIsNone(film.resolve(film.window("k3:0.5"), [1.2, 1.4]))
        self.assertEqual(film.resolve(film.window("k1+0.25:0.5"), [1.0]), (1.25, 1.75))
        for bad in ("4:2", "k0:1", "k1:0", "k1", "a:b", "k1-0.2:1", "1:2:3"):
            with self.assertRaises(Exception):
                film.window(bad)

    def test_synthetic_rows(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name); (root / "mock").mkdir()
            (root / "contacts").write_text("FLIPCONTACTS 1\nN 3\nC 1\t1\tA\t\t\tm:+15550100100\nC 2\t0\tB\t\t\tm:+15550100101\n")
            (root / "mock/flip-message.threads-ui").write_text("t\tincoming\tUnread\t10:24 AM\t+15550100100\tHi\n")
            (root / "mock/flip-call-log.list-ui").write_text("")
            film.synthetic_rows(root, 30)
            contacts = (root / "contacts").read_text().splitlines()
            self.assertIn("N 33", contacts)
            self.assertEqual(len([line for line in contacts if line.startswith("C ")]), 32)
            threads = (root / "mock/flip-message.threads-ui").read_text().splitlines()
            calls = (root / "mock/flip-call-log.list-ui").read_text().splitlines()
            self.assertEqual((len(threads), len(calls)), (31, 30))
            numbers = [line.split("\t")[4] for line in threads[1:] + calls]
            self.assertTrue(all(re.fullmatch(r"\+155501001[2-9]\d", number) for number in numbers), numbers[:3])
            self.assertEqual(len({line.split("\t")[0] for line in threads}), 31)          # thread ids are distinct
            with self.assertRaises(ValueError):
                film.synthetic_rows(root, 81)


@unittest.skipUnless(shutil.which("qemu-arm") and shutil.which("bwrap") and BINARY.is_file(), "needs qemu-arm, bwrap and build/gui/flip-ui")
class Filming(unittest.TestCase):
    KEYS = "28,7,28:800,108:400"                   # Menu, Settings, one Down

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="film-test-")
        cls.out = Path(cls.tmp.name)
        cls.done = subprocess.run([sys.executable, "-I", "-B", str(HERE / "film.py"), "--binary", str(BINARY), "--name", "t", "--keys", cls.KEYS,
                                   "--window", "1:2", "--window", "k4:0.3", "--out", str(cls.out)], capture_output=True, text=True, timeout=120)
        cls.text = (cls.out / "t.txt").read_text() if (cls.out / "t.txt").exists() else ""

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_outputs(self):
        self.assertEqual(self.done.returncode, 0, self.done.stderr)
        for name in ("t.txt", "t-strip.png", "t-1.00-2.00.png") + (("t.mp4",) if shutil.which("ffmpeg") else ()):
            self.assertGreater((self.out / name).stat().st_size, 0, name)
        self.assertEqual(len(self.close_ups()), 2)
        self.assertIn("exit status: 0", self.text)

    def test_frames_are_in_order(self):
        times = [float(line.split()[0]) for line in self.text.split("changes:\n", 1)[1].splitlines() if line.strip()]
        self.assertGreater(len(times), 3)
        self.assertEqual(times, sorted(set(times)))

    def test_start_delay_and_key_times(self):
        start = float(re.search(r"keys began at ([0-9.]+) s", self.text).group(1))
        self.assertTrue(0.9 <= start <= 6, start)                                  # the interface waits ~1 s after its start
        block = self.text.split("key times (film time):\n", 1)[1].split("\n\n", 1)[0].splitlines()
        moments = [float(line.split()[0]) for line in block]
        self.assertEqual(len(moments), 4, block)
        self.assertEqual(moments[0], start)
        self.assertEqual(moments, sorted(moments))
        for earlier, later, wait in zip(moments, moments[1:], (200, 200, 800)):
            self.assertGreaterEqual(later - earlier, wait / 1000 - 0.1)           # never much earlier than the script allows
        self.assertGreaterEqual(moments[-1] - moments[0], 1.2 - 0.03)
        self.assertIn("after down", self.text)                                     # frames are labelled with the key

    def test_outer_display_is_captured(self):
        distinct = int(re.search(r"outer display: sampled, (\d+) distinct pictures", self.text).group(1))
        self.assertGreaterEqual(distinct, 2)                                       # blank at start, then drawn
        with Image.open(self.out / "t-strip.png") as picture:
            strip = picture.convert("RGB")
        count = len(self.text.split("changes:\n", 1)[1].strip().splitlines())
        index = count - 1                                                         # the last cell: outer display drawn
        wide = 120 + 4 + 64
        x, y = (index % 8) * (wide + 4) + 2 + 124, (index // 8) * (160 + 22) + 2
        outer = strip.crop((x, y, x + 64, y + 64))
        self.assertGreater(len(outer.getcolors(4096) or range(4097)), 1, "the outer display area is one flat colour")

    def close_ups(self):
        return sorted(path for path in self.out.glob("t-*.png") if path.name != "t-strip.png")

    def test_key_anchored_close_up_starts_at_the_key(self):
        down = float(self.text.split("key times (film time):\n", 1)[1].splitlines()[3].split()[0])
        # the report gives the key's time to 3 decimals, the file name to 2 rounded from the full time: a time like
        # 2.335 may name 2.33 or 2.34 (failed once that way under load, 2026-11-20), so within rounding
        spans = [tuple(float(part) for part in path.stem.split("-")[1:3]) for path in self.close_ups()]
        self.assertTrue(any(abs(begin - down) <= 0.0051 and abs(end - (down + 0.3)) <= 0.0051 for begin, end in spans),
                        [path.name for path in self.close_ups()])

    def test_close_ups_are_full_size(self):
        self.assertEqual(len(self.close_ups()), 2)
        for path in self.close_ups():
            name = path.name
            with Image.open(path) as picture:
                size = picture.size
            self.assertEqual(size[1] % (320 + 22), 0, name)
            self.assertEqual(size[0] % (240 + 4), 0, name)                         # no outer display: it did not change after the keys


if __name__ == "__main__":
    unittest.main()

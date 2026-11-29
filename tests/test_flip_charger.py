"""flip-charger (build/tools/flip-charger.c) and tools/extract-charger-images.py on the host: the picture drawn for
each level and warning (synthetic pictures, one colour each, so a pixel names the picture drawn there), the screens
lighting and going dark, the power key held and tapped, the charger removed, the lid, and the plain fallback.
Durations are divided by 10 (FLIP_CHARGER_MS_DIV)."""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "build/tools/flip-charger.c"
sys.path.insert(0, str(ROOT / "tools"))
extractor = __import__("extract-charger-images")

W, H, OUTER = 240, 320, 128
KEY_POWER, KEY_LID, KEY_2, EV_KEY = 116, 252, 3, 1


def colour(index):
    return 0xff000000 | (index * 4) << 16 | (255 - index * 4) << 8 | 0x40


def rgb565(c):
    return (c >> 8 & 0xf800) | (c >> 5 & 0x07e0) | (c >> 3 & 0x001f)


@unittest.skipUnless(shutil.which("gcc"), "needs gcc")
class Charger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="charger-build-")
        cls.binary = Path(cls.build.name) / "flip-charger"
        subprocess.run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(cls.binary), str(SOURCE)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory(prefix="charger-")
        d = self.root = Path(self.dir.name)
        for path in ("class/power_supply/battery", "class/power_supply/charger", "devices/platform/charger",
                     "class/leds/lcd-backlight", "class/leds/subbacklight", "class/leds/button-backlight", "power"):
            (d / "sys" / path).mkdir(parents=True)
        for path in ("class/leds/lcd-backlight/brightness", "class/leds/subbacklight/brightness",
                     "class/leds/button-backlight/brightness", "power/wake_lock", "power/wake_unlock"):
            (d / "sys" / path).write_text("")
        self.set(capacity=47, online=1, notify=0, microvolts=3900000)
        (d / "images").mkdir()
        sizes = {**extractor.USED}
        for index, size in sizes.items():
            (d / "images" / f"{index:02d}.bgra").write_bytes(struct.pack("<I", colour(index)) * (size // 4))
        (d / "input").mkdir()
        os.mkfifo(d / "input/event0")
        os.mkfifo(d / "uevents")
        (d / "brightness").write_text("77\n")
        self.process = None

    def tearDown(self):
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        for fd in getattr(self, "writers", []):
            os.close(fd)
        self.dir.cleanup()

    def set(self, capacity=None, online=None, notify=None, microvolts=None):
        sys_ = self.root / "sys"
        if microvolts is not None:
            (sys_ / "class/power_supply/battery/voltage_now").write_text(f"{microvolts}\n")
        if capacity is not None:
            (sys_ / "class/power_supply/battery/capacity").write_text(f"{capacity}\n")
        if online is not None:
            (sys_ / "class/power_supply/charger/online").write_text(f"{online}\n")
        if notify is not None:
            (sys_ / "devices/platform/charger/BatteryNotify").write_text(f"{notify}\n")

    def start(self, images=True):
        d = self.root
        env = dict(os.environ, FLIP_CHARGER_SYS=str(d / "sys"), FLIP_CHARGER_IMAGES=str(d / ("images" if images else "none")),
                   FLIP_CHARGER_FB0=str(d / "fb0"), FLIP_CHARGER_FB1=str(d / "fb1"), FLIP_CHARGER_INPUT=str(d / "input"),
                   FLIP_CHARGER_UEVENTS=str(d / "uevents"), FLIP_CHARGER_ACTION=str(d / "action"),
                   FLIP_CHARGER_BRIGHTNESS=str(d / "brightness"), FLIP_CHARGER_MS_DIV="10")
        self.process = subprocess.Popen([str(self.binary)], env=env, stderr=subprocess.DEVNULL)
        # held open for the whole test, as a real input device stays open
        self.writers = [os.open(d / "input/event0", os.O_WRONLY), os.open(d / "uevents", os.O_WRONLY)]
        self.wait(lambda: self.light("lcd-backlight") or self.light("subbacklight") or self.action(), "the first frame")

    def key(self, code, value):
        os.write(self.writers[0], struct.pack("llHHi", 0, 0, EV_KEY, code, value))

    def uevent(self):
        os.write(self.writers[1], b"change@/devices/platform/battery/power_supply/battery\0SUBSYSTEM=power_supply\0")

    def light(self, name):
        text = (self.root / "sys/class/leds" / name / "brightness").read_text()
        return text if text not in ("", "0") else ""

    def action(self):
        path = self.root / "action"
        return path.read_text().split() if path.exists() else []

    def wait(self, check, what, timeout=3.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if check():
                return
            time.sleep(0.01)
        self.fail(f"not seen: {what}")

    def main_at(self, x, y):
        data = (self.root / "fb0").read_bytes()
        return struct.unpack_from("<I", data, (y * W + x) * 4)[0] & 0xffffff

    def outer_at(self, x, y):
        return struct.unpack_from("<H", (self.root / "fb1").read_bytes(), (y * OUTER + x) * 2)[0]

    def assertPicture(self, x, y, *indices):
        got = self.main_at(x, y)
        self.assertIn(got, [colour(i) & 0xffffff for i in indices], f"pixel ({x},{y})")

    # ---- the main screen, as libshowlogo draws each level
    def test_middle_level_draws_fill_wave_and_digits(self):
        self.start()
        top = 239 - 117 * (47 - 10) // 90
        self.assertPicture(5, 5, 35)                     # background
        self.assertPicture(100, 230, 36)                 # fill, line by line, from the bottom
        self.assertPicture(100, top + 2, 36)
        self.assertPicture(100, top - 5, *range(16, 25))  # the wave sits on the fill
        self.assertPicture(100, top - 20, 35)
        self.assertPicture(95, 70, 4 + 4)                # 4
        self.assertPicture(111, 70, 4 + 7)               # 7
        self.assertPicture(130, 70, 14)                  # %
        self.assertEqual(self.light("lcd-backlight"), "77")          # the brightness setting
        self.assertIn("flip-charger", (self.root / "sys/power/wake_lock").read_text())

    def test_low_level_cycles_the_orange_frames_with_one_digit(self):
        self.set(capacity=5)
        self.start()
        seen = set()
        end = time.monotonic() + 0.5
        while time.monotonic() < end:
            seen.add(self.main_at(5, 5)); time.sleep(0.005)
        self.assertTrue(seen <= {colour(i) & 0xffffff for i in range(26, 35)} and len(seen) >= 3, seen)
        self.assertPicture(111, 70, 4 + 5)
        self.assertPicture(95, 70, *range(26, 35))       # no tens digit
        self.assertPicture(130, 70, 14)

    def test_above_90_has_no_wave(self):
        self.set(capacity=95)
        self.start()
        top = 239 - 117 * 85 // 90
        self.assertPicture(100, top - 5, 35)

    def test_full(self):
        self.set(capacity=100)
        self.start()
        self.assertPicture(5, 5, 37)
        self.assertPicture(95, 70, 37)

    def test_warnings_replace_the_battery(self):
        for notify, picture in ((2, 43), (32, 42), (1, 3)):
            with self.subTest(notify=notify):
                self.set(notify=notify)
                self.start()
                self.assertPicture(5, 5, picture)
                self.assertPicture(95, 70, picture)
                self.process.kill(); self.process.wait()
                for fd in self.writers:
                    os.close(fd)
                self.writers = []
                (self.root / "sys/class/leds/lcd-backlight/brightness").write_text("")
                (self.root / "fb0").unlink()

    # ---- lit and dark
    def test_dark_after_six_seconds_and_a_key_lights_it_again(self):
        self.start()
        self.wait(lambda: not self.light("lcd-backlight"), "dark", 2)
        self.assertIn("flip-charger", (self.root / "sys/power/wake_unlock").read_text())
        self.key(KEY_2, 1); self.key(KEY_2, 0)
        self.wait(lambda: self.light("lcd-backlight") == "77", "lit again")

    def test_charger_change_lights_it(self):
        self.start()
        self.wait(lambda: not self.light("lcd-backlight"), "dark", 2)
        self.set(notify=2); self.uevent()
        self.wait(lambda: self.light("lcd-backlight"), "lit by the change")
        self.wait(lambda: self.main_at(5, 5) == colour(43) & 0xffffff, "the hot picture")

    # ---- power key and charger
    def test_power_key_held_restarts(self):
        self.start()
        self.key(KEY_POWER, 1)
        self.wait(lambda: self.action() == ["reboot"], "reboot")
        self.assertEqual(self.process.wait(2), 0)

    def test_a_low_battery_does_not_restart_and_shows_stocks_picture(self):
        """kpoc_charger: a restart needs more than 3450000 µV (the HAL's mV times 1000); at or below it the low-battery
        logo (2) stays until the next press, which checks again."""
        for microvolts in (3450000, 3450999, 3200000):            # 3450999 µV is 3450 mV for the HAL: still too low
            with self.subTest(microvolts=microvolts):
                self.set(microvolts=microvolts)
                self.start()
                self.key(KEY_POWER, 1)
                self.wait(lambda: self.main_at(5, 5) == colour(2) & 0xffffff, "the low-battery picture")
                self.assertEqual(self.action(), [])
                self.assertIsNone(self.process.poll())
                self.key(KEY_POWER, 0)
                self.process.kill(); self.process.wait()
                for fd in self.writers:
                    os.close(fd)
                self.writers = []
                (self.root / "sys/class/leds/lcd-backlight/brightness").write_text("")
                (self.root / "fb0").unlink()

    def test_after_charging_up_the_next_press_restarts(self):
        self.set(microvolts=3300000)
        self.start()
        self.key(KEY_POWER, 1)
        self.wait(lambda: self.main_at(5, 5) == colour(2) & 0xffffff, "the low-battery picture")
        self.key(KEY_POWER, 0)
        self.key(KEY_POWER, 1); self.key(KEY_POWER, 0)              # a tap: back to the charging picture
        self.wait(lambda: self.main_at(5, 5) != colour(2) & 0xffffff, "the charging picture again")
        self.set(microvolts=3451000)
        self.key(KEY_POWER, 1)
        self.wait(lambda: self.action() == ["reboot"], "reboot")

    def test_an_unreadable_voltage_does_not_restart(self):
        (self.root / "sys/class/power_supply/battery/voltage_now").unlink()
        self.start()
        self.key(KEY_POWER, 1)
        self.wait(lambda: self.main_at(5, 5) == colour(2) & 0xffffff, "the low-battery picture")
        self.assertEqual(self.action(), [])

    def test_power_key_tapped_does_not_restart(self):
        self.start()
        self.key(KEY_POWER, 1); self.key(KEY_POWER, 0)
        time.sleep(0.5)
        self.assertEqual(self.action(), [])
        self.assertIsNone(self.process.poll())

    def test_charger_removed_powers_off_after_three_seconds(self):
        self.start()
        self.set(online=0); self.uevent()
        started = time.monotonic()
        self.wait(lambda: self.action() == ["poweroff"], "poweroff")
        self.assertGreaterEqual(time.monotonic() - started, 0.25)

    def test_charger_back_in_time_keeps_it_on(self):
        self.start()
        self.set(online=0); self.uevent()
        time.sleep(0.1)
        self.set(online=1); self.uevent()
        time.sleep(0.6)
        self.assertEqual(self.action(), [])

    def test_no_charger_at_the_start_powers_off(self):
        self.set(online=0)
        self.start()
        self.wait(lambda: self.action() == ["poweroff"], "poweroff")

    # ---- lid
    def test_lid_closed_uses_the_outer_display(self):
        self.start()
        self.key(KEY_LID, 1)
        self.wait(lambda: self.light("subbacklight") == "120" and not self.light("lcd-backlight"), "outer lit, main dark")
        first = 47 // 10 - 1
        seen = set()
        end = time.monotonic() + 0.6
        while time.monotonic() < end:
            seen.add(self.outer_at(64, 64)); time.sleep(0.005)
        self.assertTrue({rgb565(colour(44 + first)), rgb565(colour(53))} <= seen, seen)
        self.assertFalse(seen & {rgb565(colour(44 + i)) for i in range(first)})
        self.key(KEY_LID, 0)
        self.wait(lambda: self.light("lcd-backlight") == "77" and not self.light("subbacklight"), "main lit again")

    # ---- without stock's pictures
    def test_plain_battery_without_pictures(self):
        self.start(images=False)
        self.assertEqual(self.main_at(5, 5), 0)
        self.assertEqual(self.main_at(100, 230), 0x1e88e5)
        self.assertEqual(self.main_at(100, 130), 0)


class Extractor(unittest.TestCase):
    def logo(self, pictures, magic=0x58881688):
        streams = [zlib.compress(p) for p in pictures]
        offsets, at = [], 8 + 4 * len(streams)
        for s in streams:
            offsets.append(at); at += len(s)
        body = struct.pack("<II", len(streams), at) + struct.pack(f"<{len(streams)}I", *offsets) + b"".join(streams)
        header = struct.pack("<II", magic, len(body)) + b"logo" + bytes(500)
        return header + body

    def stock_like(self):
        return [bytes([i]) * extractor.USED.get(i, 4) for i in range(56)]

    def test_writes_each_used_picture(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "logo.img").write_bytes(self.logo(self.stock_like()))
            self.assertEqual(extractor.extract(Path(d) / "logo.img", Path(d) / "out"), len(extractor.USED))
            self.assertEqual((Path(d) / "out/37.bgra").read_bytes(), bytes([37]) * W * H * 4)
            self.assertFalse((Path(d) / "out/00.bgra").exists())

    def test_refuses_another_layout(self):
        pictures = self.stock_like(); pictures[16] = bytes(100)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "logo.img").write_bytes(self.logo(pictures))
            with self.assertRaisesRegex(ValueError, "picture 16"):
                extractor.extract(Path(d) / "logo.img", Path(d) / "out")
            (Path(d) / "logo.img").write_bytes(self.logo(pictures[:40]))
            with self.assertRaisesRegex(ValueError, "40 pictures"):
                extractor.extract(Path(d) / "logo.img", Path(d) / "out")
            (Path(d) / "logo.img").write_bytes(self.logo(self.stock_like(), magic=1))
            with self.assertRaisesRegex(ValueError, "not a MediaTek"):
                extractor.extract(Path(d) / "logo.img", Path(d) / "out")


if __name__ == "__main__":
    unittest.main()

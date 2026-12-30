"""The camera's photo processing (build/tools/flip-camera-v4l2.c) on scenes whose true picture is known: text, lines, colour
patches and texture, softened as the lens does, with the sensor's measured noise and faulty pixels. Each photo must come close
enough to the truth, in dB; the processing of before 2026-12-29 stays below every one of these limits (about 3 dB
worse on a moving hand).
Needs numpy, Pillow, and libjpeg's header or the program ready built: FLIP_CAMERA_ISP="qemu-aarch64 /path/camera_isp"."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

try:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    np = None

ROOT = Path(__file__).resolve().parents[1]
W, H, EDGE, RED, BLUE = 1600, 1200, 80, 1.5, 1.8
WHOLE, TEXT, PATCHES = (40, 40, 1560, 1160), (20, 20, 740, 440), (820, 20, 1330, 360)


def scene():
    """Linear light, 0..1, EDGE pixels larger on every side for the hand to move in."""
    w, h = W + 2 * EDGE, H + 2 * EDGE
    yy, xx = np.mgrid[0:h, 0:w]
    base = np.stack([.35 + .25 * np.sin(xx / 310), .4 + .2 * np.cos(yy / 270), .45 + .2 * np.sin((xx + yy) / 400)], -1)
    im = Image.fromarray((np.clip(base, 0, 1) * 255).astype("uint8")); d = ImageDraw.Draw(im)
    for i, size in enumerate((11, 13, 16, 20, 28, 44)):
        d.rectangle((100, 100 + i * 70, 820, 160 + i * 70), fill=(235, 235, 230))
        d.text((110, 104 + i * 70), "The harbour opens at 7:30, ferry 212", (25, 25, 30), ImageFont.load_default(size))
    r = np.random.default_rng(3)
    for i in range(24):
        x, y = 900 + i % 6 * 85, 100 + i // 6 * 85
        d.rectangle((x, y, x + 75, y + 75), fill=tuple(int(v) for v in r.integers(30, 230, 3)))
    for _ in range(140):
        x, y = r.integers(80, 1600), r.integers(560, 1250)
        d.ellipse((x, y, x + r.integers(6, 90), y + r.integers(6, 60)), fill=tuple(int(v) for v in r.integers(20, 200, 3)))
    return np.maximum((np.asarray(im) / 255.0) ** 2.2, .002)


def lens(a):
    k = np.exp(-np.arange(-3, 4) ** 2 / (2 * .8 ** 2)); k /= k.sum()
    for axis in (0, 1):
        a = sum(np.roll(a, i - 3, axis) * v for i, v in enumerate(k))
    return a


def view(a, dx, dy, turn=0.0):
    """The frame seen when the hand has moved by DX, DY pixels and turned (radians)."""
    yy, xx = np.mgrid[0:H, 0:W].astype(float); xx -= W / 2; yy -= H / 2
    x = xx * np.cos(turn) - yy * np.sin(turn) + W / 2 + dx + EDGE; y = xx * np.sin(turn) + yy * np.cos(turn) + H / 2 + dy + EDGE
    x0, y0 = np.floor(x).astype(int), np.floor(y).astype(int); fx, fy = (x - x0)[..., None], (y - y0)[..., None]
    return a[y0, x0] * (1 - fx) * (1 - fy) + a[y0, x0 + 1] * fx * (1 - fy) + a[y0 + 1, x0] * (1 - fx) * fy + a[y0 + 1, x0 + 1] * fx * fy


@unittest.skipIf(np is None, "needs numpy and Pillow")
class CameraIsp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="camera-isp-"); cls.addClassCleanup(cls.tmp.cleanup); cls.dir = Path(cls.tmp.name)
        cls.program = shlex.split(os.environ.get("FLIP_CAMERA_ISP", ""))
        if not cls.program:
            built = subprocess.run(["cc", "-O2", "-o", cls.dir / "isp", ROOT / "tests/camera_isp_device.c", ROOT / "build/tools/flip-camera-store.c",
                                    "-ljpeg", "-lm"], capture_output=True, text=True)
            if built.returncode and "jpeglib.h" in built.stderr: raise unittest.SkipTest("needs libjpeg's header, or FLIP_CAMERA_ISP")
            if built.returncode: raise AssertionError(built.stderr)
            cls.program = [str(cls.dir / "isp")]
        cls.sharp = scene(); cls.soft = lens(cls.sharp)
        r = np.random.default_rng(9)
        cls.faults = np.where(r.random((H, W)) < .012, r.uniform(.4, .85, (H, W)), 1.0)

    def picture(self, gain, source):
        out = self.dir / "out.jpg"
        subprocess.run([*self.program, out, str(gain), str(RED), str(BLUE), source], check=True, stderr=subprocess.DEVNULL)
        return np.asarray(Image.open(out).convert("RGB").rotate(90, expand=True)).astype(float)

    def frames(self, views, gain, top):
        r, black = np.random.default_rng(1), 16 + .65 * (gain - 1) / 7
        with open(self.dir / "frames.raw", "wb") as f:
            for rgb in views:
                m = np.empty((H, W)); m[::2, ::2] = rgb[::2, ::2, 0] / RED; m[1::2, 1::2] = rgb[1::2, 1::2, 2] / BLUE
                m[::2, 1::2] = rgb[::2, 1::2, 1]; m[1::2, ::2] = rgb[1::2, ::2, 1]; m = m * top * self.faults
                m += r.normal(size=m.shape) * np.sqrt(.1 * gain * m + (.3 + .17 * gain) ** 2) + black
                f.write(np.clip(np.round(m), 0, 255).astype(np.uint8).tobytes())
        return self.picture(gain, self.dir / "frames.raw")

    def truth(self, rgb, top):
        rgb = rgb * top; y = rgb @ (.25, .5, .25)
        np.stack([y, rgb[..., 2] - y, rgb[..., 0] - y]).astype(np.float32).tofile(self.dir / "ideal.f32")
        return self.picture("ideal", self.dir / "ideal.f32")

    @staticmethod
    def close(got, want, box):
        x0, y0, x1, y1 = box; return 10 * np.log10(255 ** 2 / ((got - want)[y0:y1, x0:x1] ** 2).mean())

    def test_moving_hand(self):
        r = np.random.default_rng(5)
        for gain, top, *least in ((1, 150, 29, 25.5, 27), (4, 110, 28.9, 26, 26.4), (8, 70, 26, 25.5, 25)):
            moves = [(0, 0, 0)] + [(r.normal() * 3 * i, r.normal() * 3 * i, r.normal() * .0006 * i) for i in range(1, 6)]
            with self.subTest(gain=gain):
                got = self.frames([view(self.soft, *m) for m in moves], gain, top)
                # the photo is the view of its sharpest frame, one of the first three
                want = max((self.truth(view(self.sharp, *m), top) for m in moves[:3]), key=lambda v: self.close(got, v, WHOLE))
                for box, floor in zip((WHOLE, TEXT, PATCHES), least): self.assertGreater(self.close(got, want, box), floor)

    def test_something_moves_through(self):
        """A bright ball crosses the still scene: it is where the sharpest frame saw it, once, and leaves no trail."""
        still, views = view(self.soft, 0, 0), []
        yy, xx = np.mgrid[0:H, 0:W]
        for i in range(6):
            v = still.copy(); v[(xx - 300 - 90 * i) ** 2 + (yy - 800) ** 2 < 30 ** 2] = .8; views.append(v)
        got = self.frames(views, 8, 70); plain = self.frames([still] * 6, 8, 70)
        changed = (np.abs(got - plain).max(-1) > 60)[760:840]
        balls = sum(changed[:, 280 + 90 * i:320 + 90 * i].mean() > .5 for i in range(6))
        self.assertEqual(balls, 1)

    def test_a_closed_lid_turns_the_photo_over(self):
        plain = self.truth(view(self.sharp, 0, 0), 110); turned = self.picture("ideal-turned", self.dir / "ideal.f32")
        self.assertGreater(self.close(turned[::-1, ::-1], plain, (0, 0, W, H)), 38)

    def test_darkness_is_dark(self):
        got = self.frames([np.zeros((H, W, 3))] * 6, 8, 70)
        self.assertLess(got.mean(), 12); self.assertLess(np.abs(got[..., 0] - got[..., 1]).mean(), 4)


if __name__ == "__main__":
    unittest.main()

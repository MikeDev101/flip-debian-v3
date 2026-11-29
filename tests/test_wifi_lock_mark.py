"""The Wi-Fi list tells a secured network from an open one: a padlock on the signal mark (screen review B17).
The real ARM interface is drawn into a fake framebuffer; the mark of each row is measured as the count of pixels
that are not the row's own shade, inside the mark's own box (the state dump gives it). Every mark draws the same three arcs and dot
whatever the signal (weaker arcs are fainter, not missing), so a secured row has the padlock's pixels more."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
WIFI = "28,7,28,28,108,108,28"                                    # as capture 03-wifi: Settings, Wi-Fi, the list
FB = "xres=240 yres=320 xvirt=256 yvirt=960 xoff=0 yoff=0 bpp=32 line=1024 r=0/8 g=8/8 b=16/8 a=24/8"
SECURED, OPEN = ("HomeNet", "Cafe Guest", "Saved Net"), ("Park Free",)      # tools/ui-preview-fixtures.py


def marks(theme):
    """{network name: pixels of its mark} on the Wi-Fi list."""
    with tempfile.TemporaryDirectory(prefix="wifi-lock-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_FAKEFB=str(work / "fb0"),
                   FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="6", FLIPUI_KEYSCRIPT=WIFI, FLIPUI_THEME=theme,
                   FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"), FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run([sys.executable, str(ROOT / "tools/fb2png.py"), str(work / "fb0"), str(work / "main.png"), FB], check=True)
        screen = Image.open(work / "main.png").convert("RGB")
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        if final["page"]["title"] != "Wi-Fi":
            raise AssertionError(f"not the Wi-Fi list: {final['page']['title']!r}")
        found = {}
        for mark, name in zip(final["items"], final["items"][1:]):               # a row: its mark, then its name
            if name.get("text") in SECURED + OPEN:
                x, y, width, height = mark["box"]
                if mark.get("text") or (width, height) != (22, 18):
                    raise AssertionError(f"no signal mark before {name['text']!r}: {mark}")
                band = screen.crop((x, y, x + width, y + height))
                shades = band.getcolors(band.width * band.height)
                found[name["text"]] = band.width * band.height - max(count for count, _ in shades)
        return found


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class LockMark(unittest.TestCase):
    def test_a_secured_network_has_the_padlock_and_an_open_one_has_not(self):
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                found = marks(theme)
                self.assertEqual(sorted(found), sorted(SECURED + OPEN))
                bare = found[OPEN[0]]
                self.assertGreater(bare, 20)                               # the arcs and the dot are there
                for name in SECURED:
                    self.assertGreaterEqual(found[name] - bare, 30, f"{name}: {found}")   # the padlock's body alone is 42
                self.assertLessEqual(max(found[name] for name in SECURED) - min(found[name] for name in SECURED), 8, str(found))


if __name__ == "__main__":
    unittest.main()

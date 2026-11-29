"""Moving between the Menu's tiles on one page changes only the two tiles concerned. Rebuilding the page on every arrow
was visible: the focus fell on its first tile for a moment and then faded out, so a pale outline flashed on
Phone at every move, and nine tiles were rebuilt per key. Filmed with tools/ux/journeys/film.py
(the built interface under qemu, every picture change sampled): Messages to Contacts must leave Phone untouched in
every frame; a move onto the next page still builds that page."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
FRAME_W, FRAME_H, CELL_W, CELL_H, PER_ROW = 240, 320, 244, 342, 4      # the close-up's layout (film.py)
PHONE_TILE = (9, 46, 79, 116)                                          # the Menu's first tile on a 240x320 frame


def frames(keys, window):
    """The close-up frames of the film of KEYS at WINDOW (film.py's --window)."""
    with tempfile.TemporaryDirectory(prefix="menu-film-") as tmp:
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ux/journeys/film.py"), "--binary", str(BINARY), "--name", "m",
                        "--keys", keys, "--window", window, "--out", tmp], check=True, stdout=subprocess.DEVNULL, timeout=300)
        sheet = Image.open(next(p for p in Path(tmp).glob("m-*.png") if "strip" not in p.name)).convert("RGB")
        out = []
        for i in range(PER_ROW * (sheet.height // CELL_H)):
            x, y = (i % PER_ROW) * CELL_W, (i // PER_ROW) * CELL_H
            frame = sheet.crop((x, y, x + FRAME_W, y + FRAME_H))
            if frame.getbbox() and len(frame.getcolors(1 << 16) or []) > 4:      # a real frame, not the sheet's filler
                out.append(frame)
        return out


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class MenuMoves(unittest.TestCase):
    def test_a_move_between_other_tiles_leaves_the_first_tile_alone(self):
        shots = frames("28:900,106:700,106:700,108:700", "k3+0:0.15")       # Messages -> Contacts, close-up
        self.assertGreaterEqual(len(shots), 3)
        phone = [shot.crop(PHONE_TILE).tobytes() for shot in shots]
        self.assertEqual(len(set(phone)), 1, "the Phone tile changed while the focus moved between two other tiles")
        self.assertNotEqual(shots[0].crop((161, 46, 231, 116)).tobytes(), shots[-1].crop((161, 46, 231, 116)).tobytes())   # Contacts did change


if __name__ == "__main__":
    unittest.main()

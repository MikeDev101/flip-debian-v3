"""The photo viewer stays black whatever it holds: a photo that cannot be shown says "Media unavailable" in light
text on black in both themes, not on a white page in the middle of a black viewer (screen review A7). On the real
ARM interface; the page's pixels are read from the framebuffer."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "build/gui/flip-ui"
VIEWER = "28:900,9:300,28:1500,28:2500"                     # Menu, Gallery, the first photo


def run(theme, broken):
    with tempfile.TemporaryDirectory(prefix="viewer-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True, stdout=subprocess.DEVNULL)
        shutil.copy(work / "mock/flip-media.gallery-demo", work / "mock/flip-media.list.gallery")
        token = "9" * 32
        shutil.copytree(work / "thumb-template" / token, work / "cache" / token, dirs_exist_ok=True)
        if broken:                                           # the media helper cannot prepare the first photo
            first = Path((work / "mock/flip-media.list.gallery").read_text().splitlines()[1].split("\t")[0]).name
            (work / f"mock/flip-media.prepare.{first}").write_text("invalid\n")
        (work / "settings").mkdir()
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"), FLIPUI_THEME=theme,
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER="8",
                   FLIPUI_KEYSCRIPT=VIEWER, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_CAMERA_PHOTO_DIR=str(work / "gallery"), FLIP_MEDIA_CACHE=str(work / "cache"),
                   FLIPUI_GALLERY_TOKEN=token, FLIP_MEDIA_ROOT=str(work / "media"), FLIP_LOCK_DIR=str(work / "lock"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = [json.loads(line) for line in (work / "dump").read_text().splitlines()][-1]
        frame = (work / "fb0").read_bytes()
        pixel = lambda x, y: tuple(frame[y * 1024 + x * 4:y * 1024 + x * 4 + 3])           # 32 bits a pixel, 256 a line
        corners = [pixel(x, y) for x in (6, 120, 233) for y in (48, 100, 230, 282)]        # the page, away from the text
        text_row = [pixel(x, 164) for x in range(60, 180)]                                # across "Media unavailable"
        return final["page"]["title"], [i["text"] for i in final["items"] if i.get("text")], corners, text_row


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Unavailable(unittest.TestCase):
    def test_black_page_and_light_text_in_both_themes(self):
        for theme in ("light", "dark"):
            with self.subTest(theme=theme):
                title, texts, corners, text_row = run(theme, broken=True)
                self.assertTrue(title.startswith("Photo")); self.assertIn("Media unavailable", texts)
                self.assertEqual(set(corners), {(0, 0, 0)}, "the viewer's page is not black")
                self.assertGreater(max(sum(p) for p in text_row), 300, "the words cannot be read on black")

    def test_a_photo_that_shows_is_on_black_too(self):
        title, texts, corners, _ = run("light", broken=False)
        self.assertTrue(title.startswith("Photo")); self.assertNotIn("Media unavailable", texts)
        self.assertEqual({corners[0], corners[3], corners[8], corners[11]}, {(0, 0, 0)})   # the four corners of the page


if __name__ == "__main__":
    unittest.main()

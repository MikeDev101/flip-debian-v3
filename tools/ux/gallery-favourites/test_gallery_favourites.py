#!/usr/bin/env python3
"""Gallery favourites, as stock JrdGallery: Mark as favourite / Remove as favourite in a photo's Options (grid and
photo), View favourites / View all photos, Back from the favourites to all photos, and a photo opened from the
favourites walks the favourites. Real ARM interface (build/gui/flip-ui, qemu-arm) on the preview fixtures; what it
asked flip-media to do is read from the job log, what was on screen from the state dump."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BINARY = ROOT / "build/gui/flip-ui"
TOKEN = "9" * 32
GALLERY = "28,9,28:400"                                   # Menu, Gallery
OPTIONS = GALLERY + ",139:400"                             # the first photo's Options
FAVOURITES = OPTIONS + ",108,108,108,108,108,28:1500"      # ... Set as contact photo, the favourite, View favourites


def run(keys, seconds="7"):
    with tempfile.TemporaryDirectory(prefix="gallery-favourites-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir()
        shutil.copytree(work / "thumb-template" / TOKEN, work / "cache" / TOKEN, dirs_exist_ok=True)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_CAMERA_PHOTO_DIR=str(work / "gallery"), FLIP_MEDIA_CACHE=str(work / "cache"),
                   FLIPUI_GALLERY_TOKEN=TOKEN, FLIP_MEDIA_ROOT=str(work / "media"), FLIPUI_JOB_LOG=str(work / "jobs"),
                   FLIP_FILE_ROOT=str(work / "files"), FLIP_FILE_MOUNTS=str(work / "mounts"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        texts = [i.get("text", "") for i in final["items"] if i.get("text") and not i.get("role")]
        jobs = [line.replace(str(work), "W") for line in (work / "jobs").read_text().splitlines()
                if line.startswith("flip-media") and " thumbnails " not in line and " prepare " not in line]
        return final.get("page", {}).get("title"), texts, jobs


FIRST = "W/gallery/Photo_20261116_152459Z_000000001.jpg"           # the newest photo: not a favourite
FIRST_FAVOURITE = "W/gallery/Photo_20261116_152458Z_000000002.jpg"  # the favourites' newest


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class GalleryFavourites(unittest.TestCase):
    def test_mark_a_photo_that_is_not_a_favourite(self):
        title, texts, _ = run(OPTIONS, "5")
        self.assertEqual(title, "Options")
        self.assertIn("Mark as favourite", texts); self.assertIn("View favourites", texts)
        self.assertNotIn("Remove as favourite", texts)
        _, _, jobs = run(OPTIONS + ",108,108,108,108,28:900", "6")
        self.assertIn(f"flip-media favourite {FIRST} on", jobs)

    def test_view_favourites_and_back_to_all_photos(self):
        title, _, jobs = run(FAVOURITES)
        self.assertEqual(title, "Favourites"); self.assertEqual(jobs[-1], "flip-media favourites 0 --limit 48")
        title, _, jobs = run(FAVOURITES + ",158:1500")
        self.assertEqual(title, "Gallery"); self.assertTrue(jobs[-1].startswith("flip-media list images W/gallery 0"))
        title, _, jobs = run(FAVOURITES + ",139:400,108,108,108,108,108,28:1500")   # View all photos
        self.assertEqual(title, "Gallery"); self.assertTrue(jobs[-1].startswith("flip-media list images W/gallery 0"))

    def test_remove_from_the_favourites_view_reloads_it(self):
        title, texts, _ = run(FAVOURITES + ",139:400", "6")
        self.assertIn("Remove as favourite", texts); self.assertIn("View all photos", texts)
        _, _, jobs = run(FAVOURITES + ",139:400,108,108,108,108,28:1500", "8")
        at = jobs.index(f"flip-media favourite {FIRST_FAVOURITE} off")
        self.assertIn("flip-media favourites 0 --limit 48", jobs[at + 1:])            # the removed one leaves

    def test_photo_opened_from_the_favourites_walks_them(self):
        title, texts, jobs = run(FAVOURITES + ",28:2000,139:600", "9")
        self.assertIn(f"flip-media neighbors {FIRST_FAVOURITE} favourites", jobs)
        self.assertEqual(title, "Options")
        self.assertIn("Remove as favourite", texts); self.assertNotIn("View all photos", texts)


if __name__ == "__main__":
    unittest.main()

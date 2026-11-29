"""Gallery Select (stock Gallery multi-select) on the shared multi-select, on the real ARM interface: photos are
ticked with a badge, Delete asks once ("Delete photos?", "N photos") and removes exactly the photos chosen, Select
all takes the photos shown, the ticks come back when the grid is rebuilt (the selection is kept by path), Back
leaves the mode and deletes nothing."""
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
TICK = ""                                                  # LV_SYMBOL_OK, the badge
SELECT = "28:900,9:300,28:1500,139:600" + ",108" * 6 + ":300,28:900"   # Gallery, Options: ... View favourites, Select


def run(keys, seconds="12", page="flip-media.gallery-demo", paths_meta=None):
    with tempfile.TemporaryDirectory(prefix="gallery-select-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir()
        shutil.copy(work / "mock" / page, work / "mock/flip-media.list.gallery")
        if paths_meta:                                           # the folder holds more than is listed
            listed = (work / "mock/flip-media.paths").read_text().split("\n", 1)[1]
            (work / "mock/flip-media.paths").write_text(paths_meta + listed)
        token = "9" * 32
        shutil.copytree(work / "thumb-template" / token, work / "cache" / token, dirs_exist_ok=True)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_LOCK_DIR=str(work / "lock"), FLIP_CAMERA_PHOTO_DIR=str(work / "gallery"),
                   FLIP_MEDIA_CACHE=str(work / "cache"), FLIPUI_GALLERY_TOKEN=token, FLIP_MEDIA_ROOT=str(work / "media"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        states = [json.loads(line) for line in (work / "dump").read_text().splitlines()]
        final = states[-1]
        texts = [i["text"] for i in final["items"] if i.get("text")]
        run.seen = {i["text"] for state in states for i in state["items"] if i.get("text")}   # toasts come and go
        return final.get("page", {}).get("title"), texts, sorted(p.name for p in (work / "gallery").iterdir())


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class GallerySelect(unittest.TestCase):
    def test_delete_two_photos_keeps_the_rest(self):
        keys = SELECT + ",28:400,106:300,28:600,139:900,108,108:300,28:900"      # first two; Options: Select all, Share, Delete
        title, texts, everything = run(keys)
        self.assertEqual(title, "Delete photos?"); self.assertIn("2 photos", texts)
        self.assertEqual(texts.count(TICK), 0)                                   # the question page, no grid
        _, texts, left = run(keys + ",139:1000,0:300", "15")             # a no-op key: a state while the toast is up
        chosen = {"Photo_20261116_152459Z_000000001.jpg", "Photo_20261116_152458Z_000000002.jpg"}   # the grid's first two
        self.assertTrue(chosen <= set(everything))
        self.assertEqual(left, sorted(set(everything) - chosen)); self.assertIn("Photos deleted", run.seen)

    def test_ticks_shown_and_kept_when_the_grid_is_rebuilt(self):
        _, texts, _ = run(SELECT + ",28:400,106:300,28:600")
        self.assertEqual(texts.count(TICK), 2); self.assertIn("Deselect", texts)
        # 48 on the first page: down to its last row and on loads the next (the mock serves the same 48 again)
        _, texts, _ = run(SELECT + ",28:600" + ",108:150" * 16 + ",108:2500", "16", "flip-media.gallery-page-0")
        self.assertEqual(texts.count(TICK), 1)

    def test_select_all_takes_the_whole_folder_not_the_page(self):
        all_keys = SELECT + ",139:900,28:1500,139:900"                               # Select all, its Options again
        title, texts, _ = run(all_keys, "14", "flip-media.gallery-page-0")           # 48 of 60 on the page
        self.assertEqual(title, "Options"); self.assertIn("Deselect all", texts)
        title, texts, _ = run(all_keys + ",108,108:300,28:900", "15", "flip-media.gallery-page-0")
        self.assertEqual(title, "Delete photos?"); self.assertIn("60 photos", texts)  # the 12 not shown too
        title, texts, _ = run(all_keys + ",28:900,139:900,108,108:300,28:900,0:300", "16", "flip-media.gallery-page-0")
        self.assertEqual(title, "Gallery"); self.assertIn("No photo selected", run.seen)   # Deselect all: every page's
        self.assertEqual(texts.count(TICK), 0)

    def test_select_all_says_when_there_are_more_than_a_selection_holds(self):
        more = "\tmeta\t1\t0\t250\t\n"
        _, texts, _ = run(SELECT + ",139:900,28:1200,0:300", "13", "flip-media.gallery-page-0", paths_meta=more)
        self.assertIn("Selection full", run.seen)

    def test_share_puts_the_selection_into_one_new_message(self):
        share = SELECT + ",28:400,106:300,28:600,139:900,108:300,28:1500"            # first two; Options, Share
        title, texts, _ = run(share, "13")
        self.assertEqual(title, "Open saved draft?")                                 # the fixture has a saved draft: asked first
        title, texts, _ = run(share + ",48:1200", "14")                              # declined: the shared photos, nothing else
        self.assertEqual(title, "New message"); self.assertIn("2 attachments", texts)
        title, texts, _ = run(SELECT + ",139:900,108:300,28:900,0:300", "12")           # nothing ticked
        self.assertEqual(title, "Gallery"); self.assertIn("No photo selected", run.seen)
        nine = SELECT + ",28:300" + ",106:250,28:300" * 2 + ",108:250,28:300" + ",105:250,28:300" * 2 + ",108:250,28:300" + ",106:250,28:300" * 2
        title, texts, _ = run(nine + ",139:900,108:300,28:900,0:300", "18")          # nine photos: more than a message holds
        self.assertEqual(title, "Gallery"); self.assertIn("8 attachments at most", run.seen)

    def test_select_all_then_back_deletes_nothing(self):
        _, texts, left = run(SELECT + ",28:400,158:1200", "11")
        self.assertEqual(len(left), 60); self.assertEqual(texts.count(TICK), 0); self.assertIn("Open", texts)


if __name__ == "__main__":
    unittest.main()

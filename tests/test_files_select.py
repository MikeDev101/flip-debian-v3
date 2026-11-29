"""Files Select mode (stock FileManager "Select file(s)", "Deselect all", "Selected files will be deleted.") on the
shared multi-select, on the real ARM interface: files are ticked, folders are left alone, Select all, Delete asks
once and removes exactly the files chosen (each re-checked as a single delete is); Back leaves the mode."""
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
OPEN = "28:900,6:300,28:1200,28:1200"            # Menu, Files, Phone storage: Docs, a.txt, b.txt, c.txt
SELECT = OPEN + ",108:300,139:900,108,108,108:300,28:1200"    # a.txt's Options: Share, Rename, Details, Select


def run(keys, seconds="10"):
    with tempfile.TemporaryDirectory(prefix="files-select-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir()
        store = work / "store"; (store / "Docs").mkdir(parents=True)
        for name in ("a.txt", "b.txt", "c.txt"):
            (store / name).write_text(name)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_LOCK_DIR=str(work / "lock"), FLIP_FILE_ROOT=str(store), FLIP_FILE_MOUNTS=str(work / "mounts"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        texts = [i["text"] for i in final["items"] if i.get("text") and i["box"][1] >= 36]
        return final.get("page", {}).get("title"), texts, sorted(p.name for p in store.iterdir())


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class FilesSelect(unittest.TestCase):
    def test_tick_a_file_but_not_a_folder(self):
        _, texts, _ = run(SELECT + ",28:600")
        self.assertIn("Deselect", texts)
        _, texts, _ = run(SELECT + ",103:300,28:600")                   # the folder: nothing to select
        self.assertIn("Select", texts); self.assertNotIn("Deselect", texts)
        title, texts, _ = run(SELECT + ",103:300,139:1200", "11")        # but the mode's Options from there too
        self.assertEqual(title, "Options"); self.assertIn("Select all", texts)

    def test_delete_two_files_keeps_the_rest(self):
        keys = SELECT + ",28,108,28:600,139:1200,108,108:300,28:1200"     # a.txt, b.txt; Options: Select all, Share, Delete
        title, texts, _ = run(keys, "13")
        self.assertEqual(title, "Delete files?"); self.assertIn("2 files", texts)
        title, texts, left = run(keys + ",139:1500", "14")
        self.assertEqual(left, ["Docs", "c.txt"]); self.assertIn("Files deleted", texts)

    def test_select_all_files_and_back(self):
        _, _, left = run(SELECT + ",139:1200,28:1200,139:1200,108,108:300,28:1200,139:1500", "14")   # Select all, Delete
        self.assertEqual(left, ["Docs"])                                  # every file; the folder stays
        _, texts, left = run(SELECT + ",28,158:1500", "11")              # Back: nothing deleted, the mode left
        self.assertEqual(left, ["Docs", "a.txt", "b.txt", "c.txt"]); self.assertNotIn("Deselect", texts)


if __name__ == "__main__":
    unittest.main()

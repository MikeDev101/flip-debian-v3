"""The Note app on the real ARM interface (qemu), as stock com.android.note (docs/ui/note.md): notes are text files
<media>/Note/<ms>.txt, 0600; the list shows them newest first; New, Open (the note), Edit (a new file replaces the
old), leaving the editor keeps what was typed, Delete asks "Delete this note?", Share opens a message with the text."""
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
OPEN = "28:900,105:400,4,28:900"               # Menu, its second page (Left wraps to it), the third place: Note


def run(keys, notes=(), seconds="7"):
    """notes: (name, text, mtime) written first. Returns (page title, page texts, {file: text})."""
    with tempfile.TemporaryDirectory(prefix="note-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir(); folder = work / "media" / "Note"; folder.mkdir(parents=True, exist_ok=True)
        for name, text, mtime in notes:
            (folder / name).write_text(text); os.utime(folder / name, (mtime, mtime))
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_LOCK_DIR=str(work / "lock"), FLIP_MEDIA_ROOT=str(work / "media"))
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        texts = [i["text"] for i in final["items"] if i.get("text") and i["box"][1] >= 36]
        files = {p.name: (p.read_text(), p.stat().st_mode & 0o777) for p in sorted(folder.iterdir())}
        return final.get("page", {}).get("title"), texts, files


NOTES = (("1795100000000.txt", "Buy milk", 1795100000), ("1795000000000.txt", "Gate code 4512", 1795000000))


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Note(unittest.TestCase):
    def test_empty_then_a_new_note(self):
        title, texts, files = run(OPEN, seconds="5")
        self.assertEqual(title, "Note List"); self.assertIn("No note", texts); self.assertIn("New", texts)
        title, texts, files = run(OPEN + ",28:900,5,5:900,28:1500", seconds="9")      # New, type, Save
        self.assertEqual(title, "Note List"); self.assertEqual(len(files), 1)
        (text, mode), = files.values()
        self.assertTrue(text); self.assertEqual(mode, 0o600); self.assertIn(text, texts)

    def test_the_list_is_newest_first_and_opens_a_note(self):
        title, texts, _ = run(OPEN, NOTES, "5")
        self.assertLess(texts.index("Buy milk"), texts.index("Gate code 4512"))
        title, texts, _ = run(OPEN + ",108,28:900", NOTES, "6")                       # the second: Gate code
        self.assertEqual(title, "Note"); self.assertIn("Gate code 4512", texts)

    def test_edit_replaces_the_file_and_leaving_keeps_the_text(self):
        _, texts, files = run(OPEN + ",28:900,28:900,48,48:900,28:1500", NOTES, "9")   # Open, Edit, Erase x2, Save
        self.assertNotIn("1795100000000.txt", files); self.assertIn("Buy mi", [t for t, _ in files.values()])
        _, _, files = run(OPEN + ",28:900,28:900,48:900,158:1500", NOTES, "9")        # Erase, Back: kept
        self.assertIn("Buy mil", [t for t, _ in files.values()])
        _, _, files = run(OPEN + ",28:900,28:900,158:1500", NOTES, "8")               # nothing changed: same file
        self.assertIn("1795100000000.txt", files)

    def test_delete_asks_and_share_opens_a_message(self):
        title, texts, _ = run(OPEN + ",139:800,108,108,108,108,108,28:900", NOTES, "6")   # Options, Delete (after Select)
        self.assertEqual(title, "Delete this note?")
        _, texts, files = run(OPEN + ",139:800,108,108,108,108,108,28:900,139:1200", NOTES, "8")   # Delete
        self.assertEqual(list(files), ["1795000000000.txt"]); self.assertNotIn("Buy milk", texts)
        title, texts, _ = run(OPEN + ",139:800,108,108:300,28:1500", NOTES, "7")     # Options, Share
        self.assertEqual(title, "Open saved draft?")      # the shared Share: the fixture's draft is asked about first


    def test_select_mode(self):                         # stock Select: the shared multi-select
        notes = NOTES + (("1794900000000.txt", "Third", 1794900000),)
        select = OPEN + ",139:800,108,108,108,108:300,28:900"   # Options, Select
        _, texts, _ = run(select + ",28:600", notes, "9")
        self.assertIn("\uf00c", texts); self.assertIn("Deselect", texts)              # a tick; the centre key flips
        _, texts, files = run(select + ",28,108,28:400,139:800,108,108:300,28:900,139:1200", notes, "11")
        self.assertEqual(list(files), ["1794900000000.txt"]); self.assertIn("Notes deleted", texts)
        title, texts, _ = run(select + ",139:800,108,108:300,28:900", notes, "9")      # Delete with none selected
        self.assertIn("No note selected", texts); self.assertEqual(title, "Note List")
        title, texts, _ = run(select + ",139:800,28:600,139:800,108:300,28:1500", notes, "11")   # Select all, Share
        self.assertEqual(title, "Open saved draft?")
        _, texts, _ = run(select + ",158:600", notes, "8")                              # Back leaves the mode
        self.assertIn("Open", texts); self.assertNotIn("Deselect", texts)


if __name__ == "__main__":
    unittest.main()

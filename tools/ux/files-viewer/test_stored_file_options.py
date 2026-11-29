#!/usr/bin/env python3
"""A file opened from Files is a file in storage: its viewer offers Options (Share, Details, Delete; Set wallpaper
only for a picture), never Save, which is for message attachments; Delete names it as shown; its row shows its
kind (a photo as itself). Real ARM interface
(build/gui/flip-ui, qemu-arm) on the preview fixtures; the state dump at exit is what was on screen."""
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
VOICE = "28,6,28,28,108,108,108,108,28:900"         # Files, Phone storage, the voice note (last row)


def screen(keys, seconds="5", raw=False):
    with tempfile.TemporaryDirectory(prefix="stored-file-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIP_FILE_ROOT=str(work / "files"), FLIP_FILE_MOUNTS=str(work / "mounts"),
                   FLIPUI_EVENTS=str(work / "events"), FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"),
                   FLIPUI_EXIT_AFTER=seconds, FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"),
                   FLIP_CONTACTS=str(work / "contacts"), FLIP_MEDIA_CACHE=str(work / "cache"),
                   FLIPUI_GALLERY_TOKEN="9" * 32)
        (work / "settings").mkdir()
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=60, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        if raw:
            return final["items"], (work / "fb0").read_bytes()
        texts = [i.get("text", "") for i in final["items"] if i.get("text") and i.get("cut") != "all"]
        roles = {i["role"]: i.get("text", "") for i in final["items"] if i.get("role")}
        return final.get("page", {}).get("title"), texts, roles


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class StoredFile(unittest.TestCase):
    def test_voice_note_from_files_has_options_not_save(self):
        title, _, roles = screen(VOICE)
        self.assertEqual(title, "Voice note")
        self.assertEqual(roles.get("soft-left"), "Options")
        title, texts, _ = screen(VOICE + ",139:400")
        self.assertEqual(title, "Options")
        self.assertEqual([t for t in texts if t in ("Share", "Details", "Set wallpaper", "Delete")],
                         ["Share", "Details", "Delete"])
        title, texts, _ = screen(VOICE + ",139:400,108,108,28:600")
        self.assertEqual(title, "Delete voice note?")
        self.assertIn("Nov 16, 10:24 AM", texts)
        self.assertNotIn("Voice_note_2026-11-16_10.24.00.m4a", texts)



@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class RowKinds(unittest.TestCase):
    """A Files row shows what the file is: a photo as itself, audio as audio, other files as a file."""

    def test_photo_row_shows_the_photo_and_audio_its_kind(self):
        items, frame = screen("28,6,28,28", "4", raw=True)               # Files, Phone storage
        texts = [i for i in items if i.get("kind") == "text" and not i.get("role")]
        lead = {t["text"]: items[items.index(t) - 1] for t in texts}      # each row: its leading picture, then its name
        self.assertEqual(lead["Photo.png"]["kind"], "picture")
        self.assertEqual(lead["Photo.png"]["box"][2:], [40, 40])         # the photo's tile, not the 22x18 icon
        line = 1024                                                       # the fake panel: 32 bpp, 256-pixel lines,
        self.assertGreaterEqual(len(frame), line * 320)                   # page 0 shown (as tools/ui-preview.sh reads it)

        def icon(name):
            x, y, w, h = lead[name]["box"]
            return b"".join(frame[(y + r) * line + x * 4:(y + r) * line + (x + w) * 4] for r in range(h))
        self.assertEqual(icon("Notes.txt"), icon("Sample.bin"))         # both plain files
        self.assertNotEqual(icon("Voice_note_2026-11-16_10...."), icon("Sample.bin"))   # audio, not a file


if __name__ == "__main__":
    unittest.main()

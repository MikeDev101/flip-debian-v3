#!/usr/bin/env python3
"""A contact's photo: stock JrdGallery "Set as contact photo" picks a contact ("Choose a contact") and
flip-media centre-crops the photo to a 96 px square BGRA file of that contact; the contact page and the incoming call
show it; FPContacts "Remove photo" takes it away; deleting the contact deletes it. The tool runs with the host
decoder and, when built, the phone's own (build/tools/flip-ffmpeg); the interface is the real ARM build under qemu."""
from contextlib import redirect_stderr, redirect_stdout
import importlib.machinery
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/platform/atomic-file"))
import flip_atomic  # noqa: E402
M = importlib.machinery.SourceFileLoader("contact_photo_media", str(ROOT / "build/rootfs-overlay/usr/local/sbin/flip-media")).load_module()
BINARY = ROOT / "build/gui/flip-ui"
SIDE = 96
DECODERS = [d for d in ("/usr/bin/ffmpeg", str(ROOT / "build/tools/flip-ffmpeg")) if os.path.exists(d)]


class Tool(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="contact-photo-build-")
        cls.lib = Path(cls.build.name) / "atomic.so"
        subprocess.run(["cc", "-shared", "-fPIC", "-Wall", "-Wextra", "-Werror", "-o", str(cls.lib),
                        str(ROOT / "tools/platform/atomic-file/flip_atomic.c")], check=True)
        cls.saved = (flip_atomic._native, os.environ.get("FLIP_ATOMIC_LIBRARY"))
        os.environ["FLIP_ATOMIC_LIBRARY"] = str(cls.lib); flip_atomic._native = None

    @classmethod
    def tearDownClass(cls):
        flip_atomic._native = cls.saved[0]
        if cls.saved[1] is None: os.environ.pop("FLIP_ATOMIC_LIBRARY", None)
        else: os.environ["FLIP_ATOMIC_LIBRARY"] = cls.saved[1]
        cls.build.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        M.CACHE = self.root / "cache"
        # the tests' decoder runs directly (FLIP_FFMPEG, set per test; restored with the rest of the environment)
        for patcher in (patch.dict(os.environ, FLIP_CONTACT_PHOTOS=str(self.root / "photos")),):
            patcher.start(); self.addCleanup(patcher.stop)
        image = Image.new("RGB", (300, 100), "red"); image.paste("blue", (150, 0, 300, 100))
        image.save(self.root / "wide.jpg")

    def test_a_centred_square_of_the_photo_private(self):
        for decoder in DECODERS:
            with self.subTest(decoder=decoder):
                os.environ["FLIP_FFMPEG"] = decoder
                self.assertEqual(M.contact_photo(str(self.root / "wide.jpg"), "7"), 0)
                data = (self.root / "photos/7.bgra").read_bytes()
                self.assertEqual(len(data), SIDE * SIDE * 4)
                left, right = data[(48 * SIDE + 8) * 4:(48 * SIDE + 8) * 4 + 3], data[(48 * SIDE + 88) * 4:(48 * SIDE + 88) * 4 + 3]
                self.assertGreater(left[2], 150); self.assertLess(left[0], 100)      # BGRA: red on the left
                self.assertGreater(right[0], 150); self.assertLess(right[2], 100)    # blue on the right: centred
                self.assertEqual((self.root / "photos/7.bgra").stat().st_mode & 0o777, 0o600)
                self.assertEqual((self.root / "photos").stat().st_mode & 0o777, 0o700)

    def test_refused(self):
        os.environ["FLIP_FFMPEG"] = DECODERS[0]
        (self.root / "notes.txt").write_text("x")
        for contact in ("0", "abc", "4294967296", "-1", "1/2"):
            with self.subTest(contact=contact), self.assertRaises(ValueError):
                M.contact_photo(str(self.root / "wide.jpg"), contact)
        with self.assertRaises(ValueError):
            M.contact_photo(str(self.root / "notes.txt"), "7")
        self.assertFalse((self.root / "photos").exists() and any((self.root / "photos").iterdir()))


ALEX, MORGAN = "+15550100100", "+15550100101"     # fixture contacts 1 and 2


def interface(keys="", photos=(), events=(), seconds="6"):
    """flip-ui on the preview fixtures; PHOTOS: contact ids given a 96 px photo first; EVENTS: radio records at 2 s.
    Returns (final dump, job log lines, the photo folder's files after)."""
    with tempfile.TemporaryDirectory(prefix="contact-photo-") as tmp:
        work = Path(tmp)
        subprocess.run([sys.executable, "-I", str(ROOT / "tools/ui-preview-fixtures.py"), str(work)], check=True,
                       stdout=subprocess.DEVNULL)
        (work / "settings").mkdir(); (work / "photos").mkdir(mode=0o700)
        for contact in photos:
            (work / "photos" / f"{contact}.bgra").write_bytes(bytes([40, 120, 220, 255]) * SIDE * SIDE)
        token = "9" * 32
        shutil.copytree(work / "thumb-template" / token, work / "cache" / token, dirs_exist_ok=True)
        env = dict(os.environ, FLIPUI_MOCK=str(work / "mock"), FLIP_SETTINGS_DIR=str(work / "settings"),
                   FLIPUI_FAKEFB=str(work / "fb0"), FLIPUI_FAKEFB1=str(work / "fb1"), FLIPUI_EXIT_AFTER=seconds,
                   FLIPUI_KEYSCRIPT=keys, FLIPUI_STATE_DUMP=str(work / "dump"), FLIP_CONTACTS=str(work / "contacts"),
                   FLIP_CONTACT_PHOTOS=str(work / "photos"), FLIPUI_EVENTS=str(work / "events"),
                   FLIP_CAMERA_PHOTO_DIR=str(work / "gallery"), FLIP_MEDIA_CACHE=str(work / "cache"),
                   FLIPUI_GALLERY_TOKEN=token, FLIP_MEDIA_ROOT=str(work / "media"), FLIPUI_JOB_LOG=str(work / "jobs"),
                   FLIP_FILE_ROOT=str(work / "files"), FLIP_FILE_MOUNTS=str(work / "mounts"), FLIP_LOCK_DIR=str(work / "lock"))

        def produce():
            time.sleep(2)
            with (work / "events").open("a") as file:
                file.write("".join(f"{int(time.time())} {e}\n" for e in events))
        writer = threading.Thread(target=produce); writer.start()
        subprocess.run(["qemu-arm", str(BINARY)], env=env, timeout=90, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL)
        writer.join()
        final = json.loads((work / "dump").read_text().splitlines()[-1])
        jobs = [l.replace(str(work), "W") for l in (work / "jobs").read_text().splitlines()] \
            if (work / "jobs").exists() else []
        return final, jobs, sorted(p.name for p in (work / "photos").iterdir())


def title(final):
    return final.get("page", {}).get("title")


def texts(final):
    return [i["text"] for i in final["items"] if i.get("text")]


def photos_shown(final):
    return [i for i in final["items"] if i["kind"] == "picture" and i["box"][2:] == [SIDE, SIDE] and i.get("cut") != "all"]


OPEN_ALEX = "138:1200,28:1000"                     # Contacts, the first (Alex Rivera, a favourite), open


@unittest.skipUnless(BINARY.is_file() and shutil.which("qemu-arm"), "needs build/gui/flip-ui and qemu-arm")
class Interface(unittest.TestCase):
    def test_gallery_set_as_contact_photo_asks_for_the_contact(self):
        options = "28,9,28:1200,139:800,108,108,108:300,28:1200"   # Gallery, a photo's Options, Set as contact photo
        final, _, _ = interface(options, seconds="6")
        self.assertEqual(title(final), "Choose a contact")
        final, jobs, _ = interface(options + ",28:1500", seconds="8")   # the first contact
        self.assertTrue([j for j in jobs if j.startswith("flip-media contact-photo ") and j.endswith(" 1")], jobs)
        self.assertNotEqual(title(final), "Choose a contact")      # back to the photo

    def test_the_contact_page_shows_it_and_remove_photo_takes_it_away(self):
        final, _, _ = interface(OPEN_ALEX, photos=(1,))
        self.assertEqual(len(photos_shown(final)), 1)
        final, _, _ = interface(OPEN_ALEX, photos=(2,))            # another contact's photo: none here
        self.assertEqual(photos_shown(final), [])
        final, _, _ = interface(OPEN_ALEX + ",139:900", photos=(1,))
        self.assertIn("Remove photo", texts(final))
        final, _, _ = interface(OPEN_ALEX + ",139:900", photos=())
        self.assertNotIn("Remove photo", texts(final))
        final, _, left = interface(OPEN_ALEX + ",139:900," + "108," * 5 + "28:1200", photos=(1,), seconds="8")   # Remove photo
        self.assertEqual(left, []); self.assertEqual(title(final), "Contact"); self.assertEqual(photos_shown(final), [])

    def test_the_list_shows_it_and_keeps_the_names_in_one_column(self):
        def names(final):
            return {i["text"]: i["box"][0] for i in final["items"] if i.get("text") in ("Alex Rivera", "Casey Patel")}
        final, _, _ = interface("138:1500", photos=(1,), seconds="4")
        small = [i for i in final["items"] if i["kind"] == "picture" and i["box"][2:] == [32, 32]]
        self.assertEqual(len(small), 1)                             # Alex's row only
        x = names(final); self.assertEqual(x["Alex Rivera"], x["Casey Patel"])
        final, _, _ = interface("138:1500", photos=(), seconds="4")   # nobody has one: no empty places
        bare = names(final); self.assertLess(bare["Casey Patel"], x["Casey Patel"])

    def test_deleting_the_contact_deletes_its_photo(self):
        final, _, left = interface(OPEN_ALEX + ",139:900," + "108," * 6 + "28:900,139:1200", photos=(1, 2), seconds="8")   # Delete
        self.assertEqual(left, ["2.bgra"])

    def test_the_incoming_call_shows_the_callers_photo(self):
        final, _, _ = interface(events=(f'+FLIPCALL: 4,1,1,"{ALEX}"',), photos=(1,), seconds="4")
        self.assertEqual(title(final), "Incoming call"); self.assertEqual(len(photos_shown(final)), 1)
        final, _, _ = interface(events=(f'+FLIPCALL: 4,1,1,"{MORGAN}"',), photos=(1,), seconds="4")
        self.assertEqual(title(final), "Incoming call"); self.assertEqual(photos_shown(final), [])


if __name__ == "__main__":
    unittest.main()

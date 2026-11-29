#!/usr/bin/python3 -B
"""Volume identity: the interface's C rule (music_volume.c) and the index's Python rule (flip-music-index
volume_id) must name every volume the same way, from real mkfs images standing for /dev/mmcblk1p1.

    python3 -B tools/ux/music/test_volume.py [-v]"""
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
loader = importlib.machinery.SourceFileLoader("flip_music_index", str(HERE / "flip-music-index"))
spec = importlib.util.spec_from_loader("flip_music_index", loader)
index = importlib.util.module_from_spec(spec); loader.exec_module(index)

DRIVER = r'''
#include "music_volume.h"
#include <stdio.h>
int main(int argc, char **argv)
{
    char id[200]; (void)argc;
    if (!music_volume_of(argv[1], argv[2], argv[3], id, sizeof id)) { puts("-"); return 0; }
    puts(id); return 0;
}
'''


class Volume(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="music-volume-", dir=os.environ.get("TMPDIR"))
        base = Path(cls.tmp.name)
        (base / "driver.c").write_text(DRIVER)
        cls.driver = base / "driver"
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", "-I", str(HERE),
                        "-o", str(cls.driver), str(base / "driver.c"), os.environ.get("MUSIC_VOLUME_SOURCE", str(HERE / "music_volume.c"))], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(dir=self.tmp.name))
        self.devices = self.base / "dev"; self.devices.mkdir()
        self.mounts = self.base / "mountinfo"
        os.environ["FLIP_MUSIC_TEST_DEVICES"] = str(self.devices)

    def image(self, name, kind, serial=None):
        path = self.devices / name
        path.unlink(missing_ok=True)
        if kind == "vfat16":
            subprocess.run(["mkfs.vfat", "-i", serial, "-C", str(path), "1024"], check=True, capture_output=True)
        elif kind == "vfat32":
            subprocess.run(["mkfs.vfat", "-F", "32", "-i", serial, "-C", str(path), "40000"], check=True, capture_output=True)
        elif kind == "ext4":
            subprocess.run(["truncate", "-s", "2M", str(path)], check=True)
            subprocess.run(["mkfs.ext4", "-q", "-U", serial, str(path)], check=True, capture_output=True)
        else:
            subprocess.run(["truncate", "-s", "16M", str(path)], check=True)
            subprocess.run(["mkfs.exfat", "-q", str(path)], check=True, capture_output=True)

    def both(self, path, mounts_lines, phone="/phone"):
        self.mounts.write_text("".join(mounts_lines))
        c = subprocess.run([self.driver, path, phone, str(self.mounts)], capture_output=True, text=True, check=True).stdout.strip()
        index.MOUNTS, index.PHONE = str(self.mounts), Path(phone)
        found = [volume for root, volume in self.roots_any() if path == str(root) or path.startswith(str(root).rstrip("/") + "/")]
        python = (found[-1] if found else "-")
        return c, python

    def roots_any(self):
        """The index's roots without requiring the directories to exist (they are fixtures here)."""
        real_isdir = Path.is_dir
        Path.is_dir = lambda self: True
        try:
            return index.roots()
        finally:
            Path.is_dir = real_isdir

    def line(self, mount, kind, device="mmcblk1p1"):
        mount = mount.replace("\\", "\\134").replace(" ", "\\040")
        return "36 25 179:1 / %s rw,relatime - %s /dev/%s rw\n" % (mount, kind, device)

    def test_each_file_system_names_the_same_volume_in_both_rules(self):
        cases = [("vfat16", "vfat", "1a2b3c4d", "vfat:1a2b3c4d"), ("vfat32", "vfat", "99887766", "vfat:99887766"),
                 ("ext4", "ext4", "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0", "ext:0f1e2d3c4b5a69788796a5b4c3d2e1f0"),
                 ("exfat", "exfat", None, None)]
        for kind, fstype, serial, expected in cases:
            with self.subTest(kind=kind):
                self.image("mmcblk1p1", kind, serial)
                if expected is None:
                    raw = (self.devices / "mmcblk1p1").read_bytes()
                    expected = "exfat:%08x" % int.from_bytes(raw[0x64:0x68], "little")
                c, python = self.both("/media/card/a/b.mp3", [self.line("/media/card", fstype)])
                self.assertEqual((c, python), (expected, expected))

    def test_unreadable_unknown_and_phone(self):
        c, python = self.both("/media/card/x.mp3", [self.line("/media/card", "vfat", "mmcblk1p9")])
        self.assertEqual((c, python), ("unknown:/media/card", "unknown:/media/card"))
        c, python = self.both("/phone/Music/x.mp3", [])
        self.assertEqual((c, python), ("phone", "phone"))
        c, python = self.both("/elsewhere/x.mp3", [])
        self.assertEqual((c, python), ("-", "-"))

    def test_mount_points_with_spaces_and_the_closest_mount(self):
        self.image("mmcblk1p1", "vfat16", "0000beef")
        self.image("mmcblk1p2", "vfat16", "0000cafe")
        lines = [self.line("/media/my card", "vfat"), self.line("/media/my card/inner", "vfat", "mmcblk1p2")]
        self.assertEqual(self.both("/media/my card/inner/x.mp3", lines), ("vfat:0000cafe", "vfat:0000cafe"))
        self.assertEqual(self.both("/media/my card/x.mp3", lines), ("vfat:0000beef", "vfat:0000beef"))
        self.assertEqual(self.both("/media/my cardigan/x.mp3", lines), ("-", "-"))   # a prefix is not a parent

    def test_not_a_card_device(self):
        self.image("mmcblk0p30", "ext4", "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0")
        self.assertEqual(self.both("/data/x.mp3", [self.line("/data", "ext4", "mmcblk0p30")]), ("-", "-"))


if __name__ == "__main__":
    unittest.main()

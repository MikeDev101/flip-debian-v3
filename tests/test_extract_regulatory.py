"""tools/extract-regulatory.py on synthetic system images (mkfs.ext4 -d): the E-Label's two pictograms are read from
TctSettings.apk inside the image, decoded to the 48 x 48 BGRA squares the interface's picture component reads, and
published only when both are whole; a firmware without them, or with other ones, leaves the destination as it was.
The pictures are drawn here (no stock bytes). Needs host debugfs, mkfs.ext4 and ffmpeg."""
import io
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools/extract-regulatory.py"
sys.path.insert(0, str(ROOT / "tools"))
extractor = __import__("extract-regulatory")
MISSING = [tool for tool in ("debugfs", "mkfs.ext4", "ffmpeg") if not shutil.which(tool)]


def png(side=48, blank=False, mode="LA"):
    picture = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    if not blank:
        ImageDraw.Draw(picture).ellipse((6, 6, side - 6, side - 6), outline=(0, 0, 0, 255), width=4)
    data = io.BytesIO(); picture.convert(mode).save(data, "PNG")
    return data.getvalue(), picture.convert(mode).convert("RGBA").tobytes("raw", "BGRA")


def system_image(directory, members):
    """A system image holding /system/priv-app/TctSettings/TctSettings.apk with MEMBERS (None: no apk at all)."""
    tree = Path(directory) / "tree"; shutil.rmtree(tree, ignore_errors=True)
    folder = tree / "system/priv-app/TctSettings"; folder.mkdir(parents=True)
    if members is not None:
        with zipfile.ZipFile(folder / "TctSettings.apk", "w") as apk:
            apk.writestr("AndroidManifest.xml", b"synthetic")
            for name, data in members.items():
                apk.writestr(name, data)
    image = Path(directory) / "system.img"
    subprocess.run(["mkfs.ext4", "-q", "-F", "-d", str(tree), str(image), "8M"], check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return image


@unittest.skipIf(MISSING, "needs " + ", ".join(MISSING))
class Extract(unittest.TestCase):
    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix="regulatory-"))
        self.addCleanup(shutil.rmtree, self.work)
        self.out = self.work / "media/regulatory"
        (self.warning, self.warning_raw), (self.bin, self.bin_raw) = png(), png(mode="P")

    def members(self, **changed):
        found = {"res/drawable-mdpi-v4/audio_warning.png": self.warning, "res/drawable-mdpi-v4/trash_can.png": self.bin}
        for key, value in changed.items():
            name = f"res/drawable-mdpi-v4/{key}.png"
            if value is None:
                found.pop(name)
            else:
                found[name] = value
        return found

    def run_tool(self, *args):
        return subprocess.run([sys.executable, "-I", str(TOOL), *map(str, args)], capture_output=True, text=True, timeout=120)

    def test_both_pictures_as_the_interface_reads_them(self):
        result = self.run_tool(system_image(self.work, self.members()), self.out)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.out / "audio_warning.bgra").read_bytes(), self.warning_raw)    # grey + alpha
        self.assertEqual((self.out / "trash_can.bgra").read_bytes(), self.bin_raw)            # a palette
        self.assertEqual(self.run_tool("--check", self.out).returncode, 0)
        self.assertEqual(sorted(p.name for p in self.out.parent.iterdir()), ["regulatory"])  # no stage left behind

    def test_a_firmware_without_them_or_with_others_changes_nothing(self):
        self.assertEqual(self.run_tool(system_image(self.work, self.members()), self.out).returncode, 0)
        before = {p.name: p.read_bytes() for p in self.out.iterdir()}
        for members in (self.members(trash_can=None), self.members(audio_warning=png(side=36)[0]),
                        self.members(trash_can=png(blank=True)[0]), self.members(audio_warning=b"not a picture"), None):
            with self.subTest(members=None if members is None else sorted(members)):
                result = self.run_tool(system_image(self.work, members), self.out)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("extract-regulatory:", result.stderr)
                self.assertEqual({p.name: p.read_bytes() for p in self.out.iterdir()}, before)
                self.assertEqual(sorted(p.name for p in self.out.parent.iterdir()), ["regulatory"])

    def test_check_refuses_what_the_interface_could_not_show(self):
        self.assertEqual(self.run_tool("--check", self.out).returncode, 1)                     # nothing there
        self.out.mkdir(parents=True)
        (self.out / "audio_warning.bgra").write_bytes(self.warning_raw)
        (self.out / "trash_can.bgra").write_bytes(self.bin_raw[:-4])
        self.assertEqual(extractor.check(self.out), ["trash_can.bgra"])                         # cut short
        (self.out / "trash_can.bgra").write_bytes(bytes(len(self.bin_raw)))
        self.assertEqual(extractor.check(self.out), ["trash_can.bgra"])                         # nothing drawn
        (self.out / "trash_can.bgra").write_bytes(self.bin_raw)
        self.assertEqual(extractor.check(self.out), [])


if __name__ == "__main__":
    unittest.main()

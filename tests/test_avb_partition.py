"""An image written to boot or recovery must carry that partition's own AVB footer.

The bootloader resets in a loop, even unlocked, when recovery holds an image whose vbmeta names boot: stage 1 wrote
flip-boot.img to recovery and a 4058G never left the bootloader (2026-11-29). These tests build synthetic AVB images
(no stock data) and check tools/avb-footer.py --name, the tools/flip guards and stage 1's refusal."""
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FOOTER = ROOT / "tools/avb-footer.py"


def vbmeta(name):
    """A vbmeta blob with one hash descriptor naming NAME (unsigned: only the layout matters here)."""
    body = struct.pack(">Q", 4096) + b"sha256".ljust(32, b"\0") + struct.pack(">IIII", len(name), 0, 0, 0)
    body += b"\0" * 60 + name.encode()
    body += b"\0" * (-len(body) % 8)
    desc = struct.pack(">QQ", 2, len(body)) + body
    header = bytearray(256)
    header[:4] = b"AVB0"
    struct.pack_into(">QQ", header, 12, 0, len(desc))         # no authentication block; aux = the descriptors
    struct.pack_into(">QQ", header, 96, 0, len(desc))         # descriptors at the start of aux
    return bytes(header) + desc


def stock_dump(name, size=65536):
    """A partition dump as the phone has it: payload, vbmeta, footer in the last 64 bytes."""
    out = bytearray(size)
    out[:100] = b"stock payload".ljust(100, b".")
    vb = vbmeta(name)
    out[4096:4096 + len(vb)] = vb
    out[-64:] = b"AVBf" + struct.pack(">IIQQQ", 1, 0, 100, 4096, len(vb)) + b"\0" * 28
    return bytes(out)


class Images(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-avb-")
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        for name in ("boot", "recovery"):
            (self.dir / f"stock-{name}.img").write_bytes(stock_dump(name))
        (self.dir / "raw.img").write_bytes(b"our kernel and ramdisk" * 100)

    def made_for(self, name):
        out = self.dir / f"for-{name}.img"
        subprocess.run([sys.executable, "-I", FOOTER, self.dir / "raw.img", self.dir / f"stock-{name}.img", out],
                       check=True, capture_output=True)
        return out

    def name(self, path):
        r = subprocess.run([sys.executable, "-I", FOOTER, "--name", path], capture_output=True, text=True)
        return r.returncode, r.stdout.strip()

    def test_the_footer_names_the_partition_whose_dump_made_it(self):
        self.assertEqual(self.name(self.made_for("boot")), (0, "boot"))
        self.assertEqual(self.name(self.made_for("recovery")), (0, "recovery"))
        self.assertEqual(self.name(self.dir / "raw.img"), (1, ""))

    def test_flip_refuses_an_image_made_for_the_other_partition(self):
        # Copies of the tools, with ssh and flip-mtk replaced by recorders: nothing here can reach a phone, and a
        # write that got past the guard would show in the record.
        tools = self.dir / "tools"
        tools.mkdir()
        for name in ("flip", "flip-lib.sh", "avb-footer.py"):
            (tools / name).write_bytes((ROOT / "tools" / name).read_bytes())
        (tools / "flip").chmod(0o755)
        record = self.dir / "record"
        for fake in ("ssh", "flip-mtk"):
            (tools / fake).write_text(f"#!/bin/sh\necho {fake} \"$@\" >> {record}\nexit 1\n")
            (tools / fake).chmod(0o755)
        env = dict(os.environ, PATH=f"{tools}:{os.environ['PATH']}")
        for verb in ("flash", "mtk-flash"):
            r = subprocess.run([tools / "flip", verb, "recovery", self.made_for("boot")], capture_output=True,
                               text=True, env=env, timeout=20)
            self.assertEqual(r.returncode, 1, (verb, r.stdout, r.stderr))
            self.assertIn("is made for boot, not recovery", r.stderr)
            r = subprocess.run([tools / "flip", verb, "boot", self.dir / "raw.img"], capture_output=True,
                               text=True, env=env, timeout=20)
            self.assertEqual(r.returncode, 1)
            self.assertIn("has no AVB footer", r.stderr)
        self.assertFalse(record.exists(), record.read_text() if record.exists() else "")
        r = subprocess.run([tools / "flip", "mtk-flash", "recovery", self.made_for("recovery")], capture_output=True,
                           text=True, env=env, timeout=20)
        self.assertIn("flip-mtk w recovery", record.read_text())      # the right image gets through

    def test_stage1_refuses_before_touching_the_phone(self):
        calls = self.dir / "calls"
        control = self.dir / "control"
        control.write_text(f"#!/bin/sh\necho \"$@\" >> {calls}\n")
        control.chmod(0o755)
        rootfs = self.dir / "bringup.ext4"
        rootfs.write_bytes(b"x" * 4096)
        env = dict(os.environ, FLIP_BRINGUP_ROOTFS=str(rootfs), FLIP_RESCUE_IMG=str(self.made_for("recovery")),
                   FLIP_BOOT_IMG=str(self.made_for("boot")), FLIP_STAGE1_CONTROL=str(control),
                   PATH=f"{self.dir}:{os.environ['PATH']}")
        (self.dir / "adb").write_text(f"#!/bin/sh\necho adb \"$@\" >> {calls}\nexit 1\n")
        (self.dir / "adb").chmod(0o755)
        r = subprocess.run(["bash", ROOT / "tools/install-stage1-android.sh"], capture_output=True, text=True,
                           env=env, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("is not made for the recovery partition", r.stderr)
        self.assertFalse(calls.exists(), calls.read_text() if calls.exists() else "")

    def test_stage1_boots_the_image_made_for_recovery(self):
        text = (ROOT / "tools/install-stage1-android.sh").read_text()
        self.assertIn("BOOTIMG=$B/flip-boot-in-recovery.img", text)
        self.assertIn('write_part "$BOOTIMG" recovery 0', text)

    def test_the_build_makes_each_image_for_both_partitions(self):
        text = (ROOT / "build/mkboot.sh").read_text()
        self.assertIn('"$OUT/flip-$FLAVOUR-in-$OTHER.img"', text)
        sums = (ROOT / "build/make-images.sh").read_text()
        for image in ("flip-boot-in-recovery.img", "flip-rescue-in-boot.img"):
            self.assertIn(image, sums)


if __name__ == "__main__":
    unittest.main()

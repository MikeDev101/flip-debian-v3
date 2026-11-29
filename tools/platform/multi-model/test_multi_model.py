#!/usr/bin/env python3
"""Host tests for one image on every TCL Flip 2 model (README.md in this directory).

    python3 -I tools/platform/multi-model/test_multi_model.py -v

Synthetic tests always run. Tests marked "local" use the private stock dumps (dump/super.img, ~/flip2-variants/dumps,
the cache of extracted build.prop files named in README.md) and are skipped, with the reason, when a file is missing
or incomplete. Nothing here writes outside a temporary directory.
"""
import ctypes
import hashlib
import importlib.util
import json
import sys
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MODELS = ROOT / "build/rootfs-overlay/usr/share/flip/models"
HERE = Path(__file__).resolve().parent
FLIP_MODEL = ROOT / "build/rootfs-overlay/usr/local/sbin/flip-model"
INIT = ROOT / "build/initramfs/init"
STAGE1 = ROOT / "tools/install-stage1-android.sh"
STAGE2 = ROOT / "tools/install-stage2.sh"
MERGE = ROOT / "tools/telephony/merge-apn-db.py"
MIB, GIB, SECTOR = 1 << 20, 1 << 30, 512
SUPER = 2 * GIB
VARIANTS = Path.home() / "flip2-variants/dumps"
CACHE = Path.home() / ".cache/flip2-franken"

spec = importlib.util.spec_from_file_location("lpsuper", ROOT / "tools/lpsuper.py")
lpsuper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lpsuper)

# Real layouts (bytes: offset, length per extent), read from the complete stock supers with `lpsuper.py info`.
# Derived facts only. UPEJ-factory: vendor's three extents are from the server's LP table (flip2-matrix.md,
# frankenstein.md §4); product and system placement around them is synthetic (not recorded by the audit).
LAYOUTS = {
    "4058G-ours(UPEJ-OTA)": {"product": [(1048576, 83451904)], "vendor": [(84934656, 207618048)],
                             "system": [(292552704, 1397362688)]},
    "4058R-NH6B": {"product": [(1048576, 81485824)], "vendor": [(82837504, 205656064)],
                   "system": [(289406976, 1352949760)]},
    "4058R-NH62": {"product": [(1048576, 81485824)], "vendor": [(82837504, 205656064)],
                   "system": [(289406976, 1292185600)]},
    "4058R-NH7A": {"product": [(1048576, 82124800)], "vendor": [(83886080, 205926400)],
                   "system": [(290455552, 1356013568)]},
    "4058E-QK5Q": {"product": [(1048576, 81080320)], "vendor": [(82837504, 207433728)],
                   "system": [(290455552, 1289347072)]},
    "4058G-UPEJ-factory": {"product": [(1048576, 80740352)],
                           "vendor": [(81788928, 207278080), (1685618688, 258048), (1688731648, 81920)],
                           "system": [(289067008, 1396551680), (1688813568, 811008)]},
}
OLD_DD = {"vendor": (165888, 405504), "system": (571392, 2729224), "product": (2048, 162992)}   # HEAD's extract script


# ---------------------------------------------------------------- an independent LP writer (AOSP metadata_format.h)
def lp_metadata(parts, super_bytes=SUPER, minor=0, first_sector=2048, devices=None, part_entry=52, ext_type=None):
    pt = et = b""
    index = 0
    for name, extents in parts:
        pt += struct.pack("<36sIIII", name.encode(), 1, index, len(extents), 1)
        for e in extents:
            if e[0] == "zero":
                et += struct.pack("<QIQI", e[1] // SECTOR, 1, 0, 0)
            else:
                et += struct.pack("<QIQI", e[1] // SECTOR, ext_type or 0, e[0] // SECTOR, 0)
        index += len(extents)
    if part_entry != 52:
        pt = b"".join(pt[i:i + 52] + b"\0" * (part_entry - 52) for i in range(0, len(pt), 52))
    gt = struct.pack("<36sIQ", b"default", 0, 0) + struct.pack("<36sIQ", b"main", 0, super_bytes)
    bt = devices if devices is not None else struct.pack("<QIIQ36sI", first_sector, MIB, 0, super_bytes, b"super", 0)
    tables = pt + et + gt + bt
    nb = len(bt) // 64
    descs = struct.pack("<12I", 0, len(pt) // part_entry, part_entry, len(pt), len(et) // 24, 24,
                        len(pt) + len(et), 2, 48, len(pt) + len(et) + len(gt), nb, 64)
    size = 256 if minor >= 2 else 128
    head = struct.pack("<IHHI", 0x414C5030, 10, minor, size) + b"\0" * 32 + struct.pack("<I", len(tables)) + \
        hashlib.sha256(tables).digest() + descs + ((struct.pack("<I", 0) + b"\0" * 124) if minor >= 2 else b"")
    head = head[:12] + hashlib.sha256(head).digest() + head[44:]
    return head + tables


def geometry(max_size=65536, slots=2):
    g = struct.pack("<II32sIII", 0x616C4467, 52, b"\0" * 32, max_size, slots, 4096)
    return g[:8] + hashlib.sha256(g).digest() + g[40:]


def write_super(path, layout, super_bytes=SUPER, slots=2, slot_layouts=None, metadata=None, **kw):
    """Sparse super image: geometry (primary+backup) and every metadata slot copy. slot_layouts[i] overrides slot i."""
    with open(path, "wb") as f:
        f.truncate(super_bytes)
        for off in (4096, 8192):
            f.seek(off); f.write(geometry(slots=slots))
        for slot in range(slots):
            parts = list((slot_layouts or {}).get(slot, layout).items())
            blob = metadata if metadata is not None else lp_metadata(parts, super_bytes, **kw)
            for off in (12288 + slot * 65536, 12288 + (slots + slot) * 65536):
                f.seek(off); f.write(blob)


def fill(path, extents, data):
    """Write `data` across `extents` in order, skipping all-zero 1 MiB chunks so the file stays sparse."""
    pos = 0
    with open(path, "r+b") as f:
        for off, length in extents:
            for c in range(0, length, MIB):
                chunk = data[pos + c:pos + c + min(MIB, length - c)]
                if chunk.strip(b"\0"):
                    f.seek(off + c); f.write(chunk)
            pos += length


def sha_region(path, offset=0, length=None):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        f.seek(offset)
        left = length if length is not None else os.path.getsize(path) - offset
        while left:
            chunk = f.read(min(left, 8 * MIB))
            if not chunk:
                break
            h.update(chunk); left -= len(chunk)
    return h.hexdigest()


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="multimodel-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


# ---------------------------------------------------------------- 1. layout
class LayoutTests(Tmp):
    def test_every_real_layout_parses_exactly_and_leaves_the_bringup_slot_free(self):
        for name, layout in LAYOUTS.items():
            with self.subTest(layout=name):
                img = self.tmp / "super.img"
                write_super(img, layout)
                got = lpsuper.read_layout(img)
                self.assertEqual(got["super_bytes"], SUPER)
                parsed = {p["name"]: [(e["sector"] * SECTOR, e["sectors"] * SECTOR) for e in p["extents"]]
                          for p in got["partitions"]}
                self.assertEqual(parsed, layout)
                self.assertEqual(len(got["copies"]), 4)
                end = max(o + n for ext in layout.values() for o, n in ext)
                self.assertEqual(got["used_end"], end)
                self.assertEqual(lpsuper.bringup_offset_mib(got, SUPER, 432 * MIB), 1612)

    def test_our_phone_layout_is_exactly_what_the_old_dd_offsets_assumed(self):
        layout = LAYOUTS["4058G-ours(UPEJ-OTA)"]
        for part, (skip, count) in OLD_DD.items():
            self.assertEqual(layout[part], [(skip * SECTOR, count * SECTOR)])

    def test_upej_factory_vendor_in_three_extents_extracts_to_the_original_filesystem(self):
        if not shutil.which("mke2fs") and not Path("/usr/sbin/mke2fs").exists():
            self.skipTest("mke2fs not installed")
        layout = LAYOUTS["4058G-UPEJ-factory"]
        size = sum(n for _, n in layout["vendor"])
        tree = self.tmp / "tree"; tree.mkdir()
        (tree / "build.prop").write_text("ro.product.vendor.model=SYNTH\n")
        vendor = self.tmp / "vendor.ext4"
        r = run(["/usr/sbin/mke2fs", "-q", "-t", "ext4", "-b", "4096", "-d", str(tree), str(vendor), "16M"])
        self.assertEqual(r.returncode, 0, r.stderr)
        fs = vendor.read_bytes()
        # the rest of the partition: a distinct non-zero pattern per 4 KiB block, so any extent mix-up shows
        data = fs + b"".join(struct.pack("<I", j + 1) * 1024 for j in range(len(fs) // 4096, size // 4096))
        self.assertEqual(len(data), size)
        img = self.tmp / "super.img"
        write_super(img, layout)
        fill(img, layout["vendor"], data)
        out = self.tmp / "vendor.out"
        r = run(["python3", "-I", str(ROOT / "tools/lpsuper.py"), "extract", str(img), "vendor", str(out)])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sha_region(out), hashlib.sha256(data).hexdigest())
        self.assertIn("SYNTH", run(["debugfs", "-R", "cat /build.prop", str(out)]).stdout)
        # what HEAD's fixed dd extents would have produced from the same image: not this partition
        self.assertNotEqual(sha_region(img, OLD_DD["vendor"][0] * SECTOR, OLD_DD["vendor"][1] * SECTOR),
                            hashlib.sha256(data).hexdigest())

    def test_zero_extents_and_metadata_v10_2(self):
        img = self.tmp / "super.img"
        write_super(img, {"product": [(MIB, MIB), ("zero", 2 * MIB), (3 * MIB, MIB)]}, minor=2)
        with open(img, "r+b") as f:
            f.seek(MIB); f.write(b"A" * MIB); f.seek(3 * MIB); f.write(b"B" * MIB)
        out = self.tmp / "p.img"
        part = lpsuper.extract(str(img), "product", str(out))
        self.assertEqual(part["bytes"], 4 * MIB)
        self.assertEqual(out.read_bytes(), b"A" * MIB + b"\0" * 2 * MIB + b"B" * MIB)
        self.assertEqual(lpsuper.read_layout(img)["version"], "10.2")

    def test_corrupt_primary_copies_fall_back_to_the_backups(self):
        img = self.tmp / "super.img"
        write_super(img, LAYOUTS["4058R-NH7A"])
        with open(img, "r+b") as f:
            f.seek(4096 + 40); f.write(b"\xff")          # primary geometry field -> checksum mismatch
            f.seek(12288 + 200); f.write(b"\xff")        # slot 0 primary tables -> checksum mismatch
        got = lpsuper.read_layout(img)
        self.assertIn("slot 0 backup", got["copies"])
        self.assertNotIn("slot 0 primary", got["copies"])
        self.assertTrue(any("slot 0 primary" in e for e in got["errors"]))

    def test_intact_unsupported_copy_cannot_be_hidden_by_supported_copies(self):
        img = self.tmp / "super.img"
        variants = [
            ("new version", dict(minor=3), "unsupported LP metadata version"),
            ("new partition entry", dict(part_entry=56), "unknown entry size"),
            ("new extent", dict(ext_type=7), "unknown extent type"),
        ]
        for what, options, message in variants:
            for offset in (12288, 12288 + 65536, 12288 + 2 * 65536, 12288 + 3 * 65536):
                with self.subTest(format=what, offset=offset):
                    write_super(img, LAYOUTS["4058R-NH7A"])
                    blob = lp_metadata(list(LAYOUTS["4058R-NH7A"].items()), **options)
                    with open(img, "r+b") as f:
                        f.seek(offset); f.write(blob)
                    with self.assertRaisesRegex(lpsuper.LayoutError, message):
                        lpsuper.read_layout(img)

    def test_corrupt_version_field_does_not_disable_checksum_fallback(self):
        img = self.tmp / "super.img"
        write_super(img, LAYOUTS["4058R-NH7A"])
        with open(img, "r+b") as f:
            f.seek(12288 + 6); f.write(struct.pack("<H", 3))  # minor changed, checksum not updated
        got = lpsuper.read_layout(img)
        self.assertNotIn("slot 0 primary", got["copies"])
        self.assertIn("slot 0 backup", got["copies"])
        self.assertTrue(any("header checksum mismatch" in e for e in got["errors"]))

    def test_intact_unknown_magic_and_flags_are_not_corrupt_copy_fallbacks(self):
        img = self.tmp / "super.img"
        for case in ("magic", "flags"):
            with self.subTest(case=case):
                write_super(img, LAYOUTS["4058R-NH7A"])
                blob = bytearray(lp_metadata(list(LAYOUTS["4058R-NH7A"].items()), minor=2))
                if case == "magic":
                    struct.pack_into("<I", blob, 0, 0x414C5031)
                else:
                    struct.pack_into("<I", blob, 128, 2)
                blob[12:44] = hashlib.sha256(blob[:12] + b"\0"*32 + blob[44:256]).digest()
                with open(img, "r+b") as f:
                    f.seek(12288 + 3 * 65536); f.write(blob)
                with self.assertRaisesRegex(lpsuper.LayoutError, "unsupported header magic|unknown header flags"):
                    lpsuper.read_layout(img)

    def test_geometry_copies_must_be_supported_and_agree(self):
        img = self.tmp / "super.img"
        for case in ("new shape", "disagreement"):
            with self.subTest(case=case):
                write_super(img, LAYOUTS["4058R-NH7A"])
                blob = bytearray(geometry(slots=3 if case == "disagreement" else 2))
                if case == "new shape":
                    blob.extend(b"future-field")
                    struct.pack_into("<I", blob, 4, len(blob))
                    blob[8:40] = hashlib.sha256(blob[:8] + b"\0"*32 + blob[40:]).digest()
                with open(img, "r+b") as f:
                    f.seek(8192); f.write(blob)
                with self.assertRaisesRegex(lpsuper.LayoutError, "unsupported magic or struct size|copies disagree"):
                    lpsuper.read_layout(img)

    def test_geometry_cannot_request_unbounded_metadata_buffers(self):
        img = self.tmp / "super.img"
        write_super(img, LAYOUTS["4058R-NH7A"])
        with open(img, "r+b") as f:
            f.seek(8192); f.write(geometry(max_size=2 * MIB))
        with self.assertRaisesRegex(lpsuper.LayoutError, "unsupported metadata slot size"):
            lpsuper.read_layout(img)

    def refused(self, img, pattern, call=None):
        with self.assertRaisesRegex(lpsuper.LayoutError, pattern):
            (call or (lambda: lpsuper.read_layout(img)))()

    def test_refuses_what_it_does_not_understand(self):
        img = self.tmp / "super.img"
        layout = LAYOUTS["4058R-NH7A"]
        cases = [
            ("no geometry", lambda: write_super(img, layout, metadata=b""), "no valid LP geometry|header magic"),
            ("version 10.3", lambda: write_super(img, layout, minor=3), "unsupported LP metadata version 10.3"),
            ("two block devices", lambda: write_super(img, layout, devices=struct.pack(
                "<QIIQ36sI", 2048, MIB, 0, SUPER, b"super", 0) * 2), "2 block devices"),
            ("block device name", lambda: write_super(img, layout, devices=struct.pack(
                "<QIIQ36sI", 2048, MIB, 0, SUPER, b"super_a", 0)), "not 'super'"),
            ("overlap", lambda: write_super(img, {"a": [(MIB, 4 * MIB)], "b": [(2 * MIB, MIB)]}), "overlap"),
            ("beyond device", lambda: write_super(img, {"a": [(SUPER - MIB, 2 * MIB)]}), "outside the logical area"),
            ("inside metadata", lambda: write_super(img, {"a": [(4096, MIB)]}), "outside the logical area"),
            ("extent type", lambda: write_super(img, layout, ext_type=7), "unknown extent type"),
            ("entry size", lambda: write_super(img, layout, part_entry=56), "unknown entry size"),
        ]
        for what, build, pattern in cases:
            with self.subTest(what):
                if what == "no geometry":
                    with open(img, "wb") as f:
                        f.truncate(SUPER)
                else:
                    build()
                self.refused(img, pattern)
        write_super(img, layout)
        with open(img, "r+b") as f:                     # every metadata copy corrupt
            for off in (12288, 12288 + 65536, 12288 + 2 * 65536, 12288 + 3 * 65536):
                f.seek(off + 300); f.write(b"\xee")
        self.refused(img, "no valid metadata for slot 0")

    def test_extract_refuses_unknown_names_and_incomplete_copies(self):
        img = self.tmp / "super.img"
        write_super(img, LAYOUTS["4058E-QK5Q"])
        self.refused(img, "no logical partition 'odm'", lambda: lpsuper.extract(str(img), "odm", str(self.tmp / "o")))
        with open(img, "r+b") as f:
            f.truncate(1500 * MIB)                       # an interrupted copy of a dump
        self.refused(img, "incomplete copy", lambda: lpsuper.extract(str(img), "system", str(self.tmp / "s")))
        self.assertFalse((self.tmp / "s").exists() or (self.tmp / "s.part").exists())

    def test_bringup_slot_refusals(self):
        img = self.tmp / "super.img"
        grown = dict(LAYOUTS["4058R-NH7A"], system=[(290455552, 1356013568), (1700 * MIB, 8 * MIB)])
        write_super(img, grown)                          # OTA history put an extent in the tail
        self.refused(img, r"stock data reaches 1708\.0 MiB \(system", lambda: lpsuper.bringup_offset_mib(
            lpsuper.read_layout(img), SUPER, 432 * MIB))
        write_super(img, LAYOUTS["4058R-NH7A"], slot_layouts={1: grown})   # only another slot's copy points there
        self.refused(img, "inside the bring-up slot", lambda: lpsuper.bringup_offset_mib(
            lpsuper.read_layout(img), SUPER, 432 * MIB))
        write_super(img, LAYOUTS["4058R-NH7A"])
        layout = lpsuper.read_layout(img)
        self.refused(img, "partition table but", lambda: lpsuper.bringup_offset_mib(layout, SUPER - MIB, MIB))
        self.refused(img, "the slot is 436 MiB", lambda: lpsuper.bringup_offset_mib(layout, SUPER, 437 * MIB))
        self.assertEqual(lpsuper.bringup_offset_mib(layout, SUPER, 436 * MIB), 1612)

    def test_cli_on_the_first_mib_only_as_stage1_reads_it(self):
        img = self.tmp / "super.img"
        write_super(img, LAYOUTS["4058G-UPEJ-factory"])
        head = self.tmp / "head.bin"
        with open(img, "rb") as f:
            head.write_bytes(f.read(MIB))
        cli = ["python3", "-I", str(ROOT / "tools/lpsuper.py")]
        r = run(cli + ["bringup", str(head), "--super-bytes", str(SUPER), "--image-bytes", str(432 * MIB)])
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "1612"), r.stderr)
        r = run(cli + ["bringup", str(head), "--super-bytes", str(4 * GIB), "--image-bytes", "1"])
        self.assertEqual(r.returncode, 3)
        self.assertIn("refused", r.stderr)
        self.assertEqual(run(cli + ["info", str(head)]).returncode, 0)
        self.assertEqual(run(cli + ["frobnicate"]).returncode, 2)
        self.assertEqual(run(cli + ["info", str(self.tmp / "missing")]).returncode, 3)

    def test_one_slot_constant_everywhere(self):
        self.assertEqual(lpsuper.BRINGUP_SLOT_MIB, 436)
        self.assertIn("BRINGUP_SLOT_MIB=436\n", INIT.read_text())
        self.assertIn("last 436 MiB of super", STAGE1.read_text())
        self.assertIn("super_sectors / 2048 - 436", STAGE2.read_text())
        self.assertNotRegex(STAGE1.read_text() + INIT.read_text(), r"\b1612\b")
        self.assertNotIn("skip=165888", (ROOT / "build/extract-android-rt.sh").read_text())


# ---------------------------------------------------------------- initramfs: the same slot from the partition size
class InitTests(Tmp):
    def shell(self):
        bb = ROOT / "build/busybox.static"
        if shutil.which("qemu-arm") and bb.exists():
            return ["qemu-arm", str(bb), "sh", "-c"]            # the ramdisk's own (32-bit ARM) shell
        return ["sh", "-c"]

    def test_legacy_offset_from_super_size(self):
        text = INIT.read_text()
        func = re.search(r"^legacy_offset_mib\(\) \{.*?^\}", text, re.S | re.M).group(0)
        func = func.replace("/sys/class/block/", f"{self.tmp}/")
        (self.tmp / "mmcblk0p41").mkdir()
        for sectors, want in (("4194304", "1612"), ("8388608", str(4096 - 436)), ("4194305", None),
                              ("892928", None), ("abc", None), ("", None)):
            with self.subTest(sectors=sectors):
                (self.tmp / "mmcblk0p41/size").write_text(sectors + "\n")
                r = run(self.shell() + [f"BRINGUP_SLOT_MIB=436\n{func}\nlegacy_offset_mib /dev/mmcblk0p41"])
                self.assertEqual(r.returncode == 0 and r.stdout.strip(), want if want else False)
        self.assertRegex(text, r'legacy\) \[ -n "\$GOLD" \] && off=\$\(legacy_offset_mib "\$GOLD"\) && '
                               r'try_root legacy "\$GOLD" "\$off"')


# ---------------------------------------------------------------- stage 1 with a simulated phone
FAKE_ADB = r'''#!/bin/bash
# simulated phone for install-stage1-android.sh: block devices are files in $FAKE/dev
case "$1" in
wait-for-device) exit 0 ;;
get-serialno) echo SIMULATED-STAGE1 ;;
push) cp "$2" "$FAKE/tmp/$(basename "$3")"; exit 0 ;;
reboot)
 rm -rf "$FAKE/android-stage1.lock"   # /dev is a tmpfs: a reboot clears the Android-side installer lock
 echo "$2" > "$FAKE/bootstrapped"
 [ -z "${FAKE_AFTER_BOOT_SCRIPT:-}" ] || bash "$FAKE_AFTER_BOOT_SCRIPT"
 exit 0 ;;
shell)
	shift
	case "$*" in
	"getprop sys.boot_completed") echo 1 ;;
	"getprop ro.boot.bootloader") echo "$FAKE_LK" ;;
	"getprop ro.product.model") echo "$FAKE_MODEL" ;;
	"echo "*" | base64 -d | su -c sh")
		b=${1#echo }; b=${b%% *}; script=$(printf '%s' "$b" | base64 -d)
		[ "$script" = id ] && { echo 'uid=0(root) gid=0(root)'; exit 0; }
		script=${script//\/dev\/block\/by-name\//$FAKE/dev/}; script=${script//\/data\/local\/tmp\//$FAKE/tmp/}
		script=${script//\/dev\/flip-stage1.lock/$FAKE/android-stage1.lock}
		script=${script//blockdev --getsize64/stat -c %s}; script=${script//blockdev --flushbufs/sync}
		echo "$script" >> "$FAKE/commands"
		sh -c "$script" ;;
	*) echo "fake adb: unexpected shell $*" >&2; exit 1 ;;
	esac ;;
*) echo "fake adb: unexpected $*" >&2; exit 1 ;;
esac
'''


class Stage1Tests(Tmp):
    def phone(self, layout, lk="UUPEJ1J0CT00", model="4058G", rootfs_mib=4):
        fake = self.tmp / "phone"
        for d in ("dev", "tmp", "bin"):
            (fake / d).mkdir(parents=True, exist_ok=True)
        for marker in ("bootstrapped", "rebooted"):
            (fake / marker).unlink(missing_ok=True)
        write_super(fake / "dev/super", layout)
        with open(fake / "dev/recovery", "wb") as f:
            f.truncate(32 * MIB)
        (fake / "dev/boot").write_bytes(b"STOCK-BOOT" * 1024)  # the untouched stock boot every failure falls back to
        adb = fake / "bin/adb"
        adb.write_text(FAKE_ADB); adb.chmod(0o755)
        rootfs = self.tmp / "rootfs.ext4"
        if rootfs_mib <= 16:
            rootfs.write_bytes(os.urandom(rootfs_mib * MIB))
        else:
            with open(rootfs, "wb") as f:
                f.truncate(rootfs_mib * MIB)
        boot = self.tmp / "flip-boot-in-recovery.img"
        env = dict(os.environ, PATH=f"{fake / 'bin'}:{os.environ['PATH']}", FAKE=str(fake), FAKE_LK=lk,
                   FAKE_MODEL=model, FLIP_BRINGUP_ROOTFS=str(rootfs), FLIP_BOOT_IMG=str(boot))
        helper_spec = importlib.util.spec_from_file_location(
            "simulated_rescue", ROOT / "tools/platform/multi-model/simulated_rescue.py")
        helper = importlib.util.module_from_spec(helper_spec)
        helper_spec.loader.exec_module(helper)
        boot.write_bytes(helper.avb_image("recovery", MIB))   # recovery's footer, as stage 1 requires
        helper.install(fake, env)
        env.pop("ANDROID_SERIAL", None)
        return fake, rootfs, boot, env

    def test_installs_into_the_slot_and_leaves_stock_data_alone(self):
        for name in ("4058G-UPEJ-factory", "4058R-NH7A"):
            with self.subTest(name):
                lk, model = ("UUPEJ1J0CT00", "4058G") if name.startswith("4058G") else ("UNH7A1A0CT00", "4058R")
                fake, rootfs, boot, env = self.phone(LAYOUTS[name], lk, model)
                before = sha_region(fake / "dev/super", 0, 1612 * MIB)
                boot_before = sha_region(fake / "dev/boot")
                r = run(["bash", str(STAGE1)], env=env)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertIn(f"VERIFIED super@1612MiB", r.stdout)
                self.assertEqual(sha_region(fake / "dev/super", 0, 1612 * MIB), before)
                self.assertEqual(sha_region(fake / "dev/super", 1612 * MIB, rootfs.stat().st_size), sha_region(rootfs))
                self.assertEqual((fake / "dev/recovery").read_bytes()[:MIB], boot.read_bytes())
                self.assertEqual(sha_region(fake / "dev/boot"), boot_before, "stage 1 must never write boot")
                end = time.monotonic() + 5
                while not (fake / "rebooted").exists() and time.monotonic() < end:
                    time.sleep(.02)
                self.assertEqual((fake / "rebooted").read_text().strip(), "recovery")

    def test_refusals_write_nothing(self):
        grown = dict(LAYOUTS["4058R-NH7A"], system=[(290455552, 1356013568), (1700 * MIB, 8 * MIB)])
        cases = [("tail in use", grown, "UNH7A1A0CT00", "4058R", "no safe place"),
                 ("unknown family", LAYOUTS["4058R-NH7A"], "UZZ121A0CT00", "4058R", "family 'ZZ'"),
                 ("lk vs stock model", LAYOUTS["4058R-NH7A"], "UUPEJ1J0CT00", "4058R", "stock Android reports"),
                 ("garbage lk", LAYOUTS["4058R-NH7A"], "unknown;reboot", "4058R", "unrecognised")]
        for what, layout, lk, model, message in cases:
            with self.subTest(what):
                fake, _, _, env = self.phone(layout, lk, model)
                before = sha_region(fake / "dev/super")
                r = run(["bash", str(STAGE1)], env=env)
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(message, r.stderr)
                self.assertEqual(sha_region(fake / "dev/super"), before)
                self.assertFalse((fake / "rebooted").exists())
                self.assertFalse(any(b"of=" in line for line in
                                     ((fake / "commands").read_bytes().splitlines() if (fake / "commands").exists() else [])))
        fake, _, _, env = self.phone(LAYOUTS["4058R-NH7A"], "UNH7A1A0CT00", "4058R", rootfs_mib=437)
        r = run(["bash", str(STAGE1)], env=env)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("the slot is 436 MiB", r.stderr)


class BringupImageTests(Tmp):
    """The bring-up root build-all.sh makes for stage 1 (name, slot, margin) and stage 2 run from it."""

    def image(self, mib, files=(), features="^orphan_file,^metadata_csum_seed", inodes=None):
        tree = self.tmp / "tree"
        shutil.rmtree(tree, ignore_errors=True)
        tree.mkdir()
        for i, size in enumerate(files):
            (tree / f"f{i}").write_bytes(b"\xa5" * size)
        img = self.tmp / "rootfs.ext4"
        img.unlink(missing_ok=True)
        r = run(["/usr/sbin/mkfs.ext4", "-q", "-F", "-b", "4096", "-O", features, *(["-N", str(inodes)] if inodes else []),
                 "-d", str(tree), str(img), f"{mib}M"], env=dict(os.environ, E2FSPROGS_FAKE_TIME="1700000000"))
        self.assertEqual(r.returncode, 0, r.stderr)
        return img

    def test_build_makes_the_image_stage_1_writes_and_checks_it_against_the_slot(self):
        name = re.search(r"^ROOTFS=\$B/(\S+)$", STAGE1.read_text(), re.M).group(1)
        build_all = (ROOT / "build/build-all.sh").read_text()
        self.assertIn("./make-images.sh rootfs rootfs-bringup", build_all)      # the image step, shared with assemble.sh
        build = (ROOT / "build/make-images.sh").read_text()
        made = re.search(r'^ext4 "\$BRINGUP" out/%s (\d+)M flip-bringup$' % re.escape(name), build, re.M)
        self.assertTrue(made, f"build-all.sh does not build {name}, the image stage 1 writes")
        self.assertLessEqual(int(made.group(1)), lpsuper.BRINGUP_SLOT_MIB)
        checked = build.index(f"lpsuper.py bringup-image out/{name}")
        self.assertLess(made.start(), checked)
        self.assertLess(checked, build.index("./mkboot.sh"))           # the build stops before any boot image
        self.assertRegex(build, r"sha256sum [^>]*\b%s\b[^>]*> SHA256SUMS" % re.escape(name))
        self.assertIn("bringup-rootfs.sh rootfs rootfs-bringup", build_all)
        self.assertLess(build_all.index("configure-rootfs.sh rootfs |"), build_all.index("bringup-rootfs.sh rootfs"))

    def test_stage2_reads_the_size_of_super_wherever_it_sits_among_the_block_devices(self):
        # Found by the qemu rehearsal: the loop's status was the last device's, so stage 2 stopped silently (set -e)
        # right after formatting cache whenever super was not the last entry of /sys/class/block, as on every phone.
        remote = re.search(r"^super_sectors=\$\(\"\$F\" ssh '(.*)'\)$", STAGE2.read_text(), re.M).group(1)
        sysfs = self.tmp / "block"
        for name, part, size in (("mmcblk0p41", "super", "4194304"), ("mmcblk0p43", "userdata", "9643968"),
                                 ("zram0", "", "0")):
            (sysfs / name).mkdir(parents=True)
            (sysfs / name / "uevent").write_text(f"DEVNAME={name}\n" + (f"PARTNAME={part}\n" if part else ""))
            (sysfs / name / "size").write_text(size + "\n")
        r = run(["sh", "-c", remote.replace("/sys/class/block", str(sysfs))])
        self.assertEqual((r.returncode, r.stdout), (0, "4194304\n"), r.stderr)

    def test_stage2_clears_a_recovery_request_in_para_and_nothing_after_it(self):
        # Seen on a 4058G: stock Android had left "boot-recovery --prompt_and_wipe_data" in para, so after stage 2
        # the bootloader started recovery (the rescue image) on every boot and main never came up.
        remote = re.search(r"^\"\$F\" ssh '(.*PARTNAME=para.*)' \|\|$", STAGE2.read_text(), re.M).group(1)
        sysfs, dev = self.tmp / "block", self.tmp / "dev"
        dev.mkdir()
        for name, part in (("mmcblk0p10", "para"), ("mmcblk0p41", "super"), ("zram0", "")):
            (sysfs / name).mkdir(parents=True)
            (sysfs / name / "uevent").write_text(f"DEVNAME={name}\n" + (f"PARTNAME={part}\n" if part else ""))
        tail = bytes(range(256)) * 8
        para = dev / "mmcblk0p10"
        para.write_bytes(b"boot-recovery".ljust(64, b"\0") + b"recovery\n--prompt_and_wipe_data\n".ljust(768, b"\0")
                         + b"1/2".ljust(1216, b"\0") + tail)                        # ... stage at 832, then the tail
        cmd = remote.replace("/sys/class/block", str(sysfs)).replace("P=/dev/", f"P={dev}/")
        r = run(["sh", "-c", cmd])
        self.assertEqual((r.returncode, r.stdout), (0, "para: no recovery request\n"), r.stderr)
        self.assertEqual(para.read_bytes(), bytes(2048) + tail)
        shutil.rmtree(sysfs / "mmcblk0p10")
        self.assertNotEqual(run(["sh", "-c", cmd]).returncode, 0)   # no para: stage 2 stops before the reboot

    def test_image_with_its_margin_fits(self):
        img = self.image(32, [MIB])
        self.assertRegex(lpsuper.bringup_image(str(img)), r"^bring-up root fits: \d+ MiB of 32 MiB used")
        r = run(["python3", "-I", str(ROOT / "tools/lpsuper.py"), "bringup-image", str(img)])
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_image_without_its_margin_stops_the_build(self):
        for what, files, inodes in (("blocks", [24 * MIB], None), ("inodes", [1] * 45, 64)):
            with self.subTest(what):
                img = self.image(32, files, inodes=inodes)
                with self.assertRaisesRegex(lpsuper.LayoutError, r"too big for its slot: .*\(margin 25%\)"):
                    lpsuper.bringup_image(str(img))
                r = run(["python3", "-I", str(ROOT / "tools/lpsuper.py"), "bringup-image", str(img)])
                self.assertEqual(r.returncode, 3)
                self.assertIn("too big for its slot", r.stderr)

    def test_image_larger_than_the_slot_is_refused(self):
        with self.assertRaisesRegex(lpsuper.LayoutError, "bring-up image is 33554432 bytes; the slot is 4 MiB"):
            lpsuper.bringup_image(str(self.image(32, [MIB])), slot_mib=4)

    def test_features_the_stock_kernel_cannot_mount_rw_are_refused(self):
        for features in ("orphan_file,^metadata_csum_seed", "metadata_csum_seed,^orphan_file"):   # one at a time
            with self.subTest(features):
                img = self.image(32, [MIB], features=features)
                with self.assertRaisesRegex(lpsuper.LayoutError, "cannot mount it rw"):
                    lpsuper.bringup_image(str(img))

    def test_not_an_ext4_image_is_refused(self):
        junk = self.tmp / "junk.img"
        junk.write_bytes(os.urandom(64 * 1024))
        with self.assertRaisesRegex(lpsuper.LayoutError, "not an ext4 image"):
            lpsuper.bringup_image(str(junk))


# ---------------------------------------------------------------- 2. model detection
def proinfo(path, prefix, sentinel=b"SENTINEL-FIELD-MUST-NOT-LEAK", trace=None):
    """A proinfo of sentinels with PREFIX at 0xa6. TRACE: (date code, rest of the CUREF) as the factory writes them,
    the CUREF NUL-padded to its 20 bytes; without it the bytes before and after the prefix are sentinels or NUL."""
    data = bytearray(sentinel * (0x30000 // len(sentinel) + 1))[:0x30000]
    data[0xa3:0xa6] = b"\0\0\0"
    data[0xa6:0xa6 + len(prefix)] = prefix
    if trace:
        data[0xa3:0xa6] = trace[0]
        data[0xa6:0xba] = (prefix + trace[1]).ljust(20, b"\0")
    path.write_bytes(bytes(data))


class ModelTests(Tmp):
    def detect(self, cmdline, prefix, shell="sh", props_before=""):
        (self.tmp / "cmdline").write_text(cmdline + "\n")
        if prefix is None:
            pi = self.tmp / "absent"
        else:
            pi = self.tmp / "proinfo"; proinfo(pi, prefix)
        out = self.tmp / "dev"; props = self.tmp / "android-props"
        props.write_text(props_before)
        env = dict(os.environ, FLIP_CMDLINE=str(self.tmp / "cmdline"), FLIP_PROINFO=str(pi),
                   FLIP_MODELS_DIR=str(MODELS), FLIP_DEVICE_DIR=str(out), FLIP_ANDROID_PROPS=str(props))
        r = run([shell, str(FLIP_MODEL)], env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        envfile = dict(l.split("=", 1) for l in (out / "model.env").read_text().split())
        return (out / "model").read_text().strip(), (out / "family").read_text().strip(), envfile, \
            props.read_text(), r.stdout

    CMD = "console=tty0 androidboot.hardware=mt6739 androidboot.bootloader={} androidboot.verifiedbootstate=orange"

    def test_detection_matrix(self):
        cases = [  # lk, proinfo prefix, model, family, source, mismatch, ro.product.model served
            ("UUPEJ1J0CT00", b"4058G", "4058G", "4058G", "lk+sku", "0", "4058G"),
            ("UNH6B1B0CT00", b"4058C", "4058C", "4058R", "lk+sku", "0", "4058R"),   # 4058C runs and reports 4058R
            ("UNH7A1A0CT00", b"4058R", "4058R", "4058R", "lk+sku", "0", "4058R"),
            ("UQK5Q1Q0CT00", b"4058E", "4058E", "4058E", "lk+sku", "0", "4058E"),
            ("UPJEP1P0CT00", b"4058L", "4058L", "4058L", "lk+sku", "0", "4058L1"),   # its stock super says 4058L1
            ("UKEFS1S0CT00", b"T408D", "T408D", "T408DL", "lk+sku", "0", "T408DL"),
            ("UNH6B1B0CT00", None, "4058R", "4058R", "lk", "0", "4058R"),             # proinfo unreadable
            ("UNH6B1B0CT00", b"\xff\x00AB", "4058R", "4058R", "lk", "0", "4058R"),   # proinfo garbage
            ("UNH6B1B0CT00", b"4058G", "4058G", "4058R", "sku", "1", "4058R"),       # cross-flashed: props follow lk
            ("UNH6B1B0CT00", b"9999X", "4058R", "4058R", "lk", "0", "4058R"),        # SKU nobody knows
            ("UZZ991A0CT00", b"4058G", "4058G", "unknown", "sku", "0", None),         # unknown firmware family
            ("", b"4058G", "4058G", "unknown", "sku", "0", None),                     # no lk version at all
            ("", None, "unknown", "unknown", "none", "0", None),
            ("Uup;reboot", b"4058G", "4058G", "unknown", "sku", "0", None),            # rejected, never executed
            ("UUPEJ1J0CT00$(id)", b"4058G", "4058G", "unknown", "sku", "0", None),
        ]
        for shell in ("sh", "bash"):
            for lk, prefix, model, family, source, mismatch, served in cases:
                with self.subTest(shell=shell, lk=lk, prefix=prefix):
                    cmd = self.CMD.format(lk) if lk else "console=tty0 androidboot.hardware=mt6739"
                    m, f, env, props, log = self.detect(cmd, prefix, shell)
                    self.assertEqual((m, f, env["SOURCE"], env["MISMATCH"]), (model, family, source, mismatch))
                    self.assertTrue(props.endswith("flip.model.loaded=1\n"))
                    got = re.findall(r"^ro\.product\.model=(.*)$", props, re.M)
                    self.assertEqual(got, [served] if served else [])
                    if not served:
                        self.assertEqual(props, "flip.model.loaded=1\n")      # nothing claims a model
                    for text in (props, log, json.dumps(env)):
                        self.assertNotIn("SENTINEL", text)

    def test_loaded_once_per_boot_and_after_existing_lines(self):
        cmd = self.CMD.format("UNH7A1A0CT00")
        _, _, _, props, _ = self.detect(cmd, b"4058C", props_before="ro.hardware=mt6739\n")
        self.assertTrue(props.startswith("ro.hardware=mt6739\nro.product.model=4058R\n"))
        env = dict(os.environ, FLIP_CMDLINE=str(self.tmp / "cmdline"), FLIP_PROINFO=str(self.tmp / "proinfo"),
                   FLIP_MODELS_DIR=str(MODELS), FLIP_DEVICE_DIR=str(self.tmp / "dev"),
                   FLIP_ANDROID_PROPS=str(self.tmp / "android-props"))
        run(["sh", str(FLIP_MODEL)], env=env)
        self.assertEqual((self.tmp / "android-props").read_text(), props)

    def test_publishes_the_trace_fields_stock_init_reads(self):
        """The date code and the CUREF under stock init's property names, for the E-Label; a field of anything else
        (unwritten, NUL, garbage) is left out, and nothing around them (the sentinels: the serials) is published."""
        cmd = self.CMD.format("UUPEJ1J0CT00")
        cases = [((b"5EJ", b"-2A9CUS1"), "ro.tct.trace.datahdt=5EJ\nro.tct.curef=4058G-2A9CUS1\n", "4058G"),
                 ((b"\0\0\0", b"-2A9CUS1"), "ro.tct.curef=4058G-2A9CUS1\n", "4058G"),        # no date code
                 ((b"5e\xff", b""), "ro.tct.curef=4058G\n", "4058G")]                        # a date code of garbage
        for trace, published, model in cases:
            with self.subTest(trace=trace):
                (self.tmp / "cmdline").write_text(cmd + "\n")
                pi = self.tmp / "proinfo"; proinfo(pi, b"4058G", trace=trace)
                out = self.tmp / "dev"; shutil.rmtree(out, ignore_errors=True)
                env = dict(os.environ, FLIP_CMDLINE=str(self.tmp / "cmdline"), FLIP_PROINFO=str(pi), FLIP_MODELS_DIR=str(MODELS),
                           FLIP_DEVICE_DIR=str(out), FLIP_ANDROID_PROPS=str(self.tmp / "p"))
                r = run(["sh", str(FLIP_MODEL)], env=env)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual((out / "trace").read_text(), published)
                self.assertEqual((out / "model").read_text().strip(), model)
                self.assertNotIn("SENTINEL", (out / "trace").read_text() + (self.tmp / "p").read_text())
                (self.tmp / "p").unlink()
        _, _, _, _, _ = self.detect(cmd, None)                                          # proinfo unreadable: nothing
        self.assertEqual((self.tmp / "dev" / "trace").read_text(), "\n")

    def test_reads_exactly_the_23_proinfo_bytes_at_0xa3(self):
        if not shutil.which("strace"):
            self.skipTest("strace not installed")
        (self.tmp / "cmdline").write_text(self.CMD.format("UUPEJ1J0CT00"))
        pi = self.tmp / "proinfo"; proinfo(pi, b"4058G")
        env = dict(os.environ, FLIP_CMDLINE=str(self.tmp / "cmdline"), FLIP_PROINFO=str(pi),
                   FLIP_MODELS_DIR=str(MODELS), FLIP_DEVICE_DIR=str(self.tmp / "dev"),
                   FLIP_ANDROID_PROPS=str(self.tmp / "p"))
        trace = self.tmp / "trace"
        r = run(["strace", "-f", "-ff", "-qq", "-e", "trace=openat,read,pread64,lseek,_llseek,mmap,close",
                 "-o", str(trace), "sh", str(FLIP_MODEL)], env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        per_process = [f.read_text().splitlines() for f in self.tmp.glob("trace.*")]   # -ff: one file per process
        opens = [(calls, i) for calls in per_process for i, l in enumerate(calls) if str(pi) in l and "openat" in l]
        self.assertEqual(len(opens), 1, opens)
        calls, i = opens[0]
        fd = calls[i].rsplit("=", 1)[1].strip()
        calls = calls[i + 1:]
        end = next((j for j, l in enumerate(calls) if re.search(rf"\bclose\({fd}\)", l)), len(calls))
        mine = [l for l in calls[:end] if re.search(rf"\b(read|pread64|lseek|_llseek|mmap)\({fd}\b", l)]
        reads = [int(l.rsplit("=", 1)[1]) for l in mine if re.search(rf"\b(p?read(64)?)\({fd},", l)]
        self.assertTrue(any(re.search(rf"lseek\({fd}, 163, SEEK_(CUR|SET)\)", l) for l in mine), mine)
        self.assertEqual(sum(reads), 23, mine)                  # the date code and the CUREF (with the SKU prefix)
        self.assertFalse([l for l in mine if "mmap" in l])

    def overlay_run(self, lk, sku, mount_status=0, overlay_families=("4058L",)):
        rt = self.tmp / "rt"; vendor = rt / "vendor"; models = rt / "models"
        shutil.rmtree(rt, ignore_errors=True); vendor.mkdir(parents=True); models.mkdir()
        (models / "base").write_text("4058G\n")
        for f, ref in (("4058G", "UPEJ"), ("4058L", "PJEP"), ("4058E", "QK6V")):
            (models / f).mkdir(exist_ok=True); (models / f / "reference").write_text(ref + "\n")
        for f in overlay_families:
            (models / f / "vendor/lib").mkdir(parents=True); (models / f / "vendor/lib/libmtk-ril.so").write_text(f)
        for f, b in (("4058L", "PJE6"), ("4058G", "UPBO")):          # older builds: their deltas and their own values
            (models / f / "builds" / b / "vendor/lib").mkdir(parents=True)
            (models / f / "builds" / b / "vendor/lib/libmtk-ril.so").write_text(b)
            (models / f / "builds" / b / "props").write_text(f"ro.build.version.incremental={b}\n")
        log = self.tmp / "mount.log"; log.unlink(missing_ok=True)
        fake = self.tmp / "fake-mount"
        fake.write_text(f'#!/bin/sh\necho "$@" >> {log}\nexit {mount_status}\n'); fake.chmod(0o755)
        (self.tmp / "cmdline").write_text(self.CMD.format(lk) + "\n")
        pi = self.tmp / "proinfo"; proinfo(pi, sku)
        out = self.tmp / "dev"; shutil.rmtree(out, ignore_errors=True)
        env = dict(os.environ, FLIP_CMDLINE=str(self.tmp / "cmdline"), FLIP_PROINFO=str(pi), FLIP_MODELS_DIR=str(MODELS),
                   FLIP_DEVICE_DIR=str(out), FLIP_ANDROID_PROPS=str(self.tmp / "p"), FLIP_VENDOR_DIR=str(vendor),
                   FLIP_RUNTIME_MODELS=str(models), FLIP_MOUNT=str(fake))
        r = run(["sh", str(FLIP_MODEL)], env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.env_now = dict(l.split("=", 1) for l in (out / "model.env").read_text().split())
        self.props_now = (self.tmp / "p").read_text()
        (self.tmp / "p").unlink()
        return self.env_now["VENDOR"], log.read_text().split() if log.exists() else [], vendor, models, r.stderr

    def test_each_family_gets_its_own_vendor_files(self):
        state, args, vendor, models, _ = self.overlay_run("UPJEP1P0CT00", b"4058L")      # its family's newest build
        self.assertEqual(state, "overlay")
        self.assertEqual(args, ["-t", "overlay", "overlay", "-o", f"ro,lowerdir={models}/4058L/vendor:{vendor}", str(vendor)])
        self.assertEqual((self.env_now["BUILD"], self.env_now["BUILD_DATA"]), ("PJEP", "own"))
        state, args, vendor, models, _ = self.overlay_run("UPJE6160CT00", b"4058L")      # an older build: its delta on top
        self.assertEqual(args[-2:], [f"ro,lowerdir={models}/4058L/builds/PJE6/vendor:{models}/4058L/vendor:{vendor}", str(vendor)])
        self.assertEqual((self.env_now["BUILD"], self.env_now["BUILD_DATA"]), ("PJE6", "own"))
        served = re.findall(r"^ro\.build\.version\.incremental=(.*)$", self.props_now, re.M)
        self.assertEqual(served[-1], "PJE6")                                             # its own value wins (later line)
        state, args, vendor, models, _ = self.overlay_run("UUPBO1B0CT00", b"4058G")      # the base family's older build
        self.assertEqual(args[-2:], [f"ro,lowerdir={models}/4058G/builds/UPBO/vendor:{vendor}", str(vendor)])
        state, args, vendor, models, _ = self.overlay_run("UPJZZ1Z0CT00", b"4058L")      # a build no dump showed
        self.assertEqual(args[-2:], [f"ro,lowerdir={models}/4058L/vendor:{vendor}", str(vendor)])
        self.assertEqual(self.env_now["BUILD_DATA"], "newest")
        state, args, *_ = self.overlay_run("UUPEJ1J0CT00", b"4058G")                  # the base: its files are the shared ones
        self.assertEqual((state, args), ("shared", [])); self.assertEqual(self.env_now["BUILD_DATA"], "own")
        state, args, *_ = self.overlay_run("UZZ991A0CT00", b"4058G")                  # unknown firmware: nothing claimed
        self.assertEqual((state, args), ("shared", []))
        state, args, *_, err = self.overlay_run("UQK6V1V0CT00", b"4058E")             # an image without that family's files
        self.assertEqual((state, args), ("missing", [])); self.assertIn("4058E's own vendor files are missing", err)
        state, args, *_, err = self.overlay_run("UPJEP1P0CT00", b"4058L", mount_status=32)
        self.assertEqual(state, "failed"); self.assertIn("are failed", err)

    def test_emergency_lists_are_merged_once_each(self):
        spec = importlib.util.spec_from_file_location("model_data", HERE / "model-data.py")
        md = importlib.util.module_from_spec(spec); spec.loader.exec_module(md)
        a = '<EccTable>\n    <EccEntry Ecc="911" Category="0" Condition="0"/>\n</EccTable>\n'
        b = '<EccTable>\n<EccEntry Ecc="911"  Category="0" Condition="0"/>\n<EccEntry Ecc="*272911" Category="0" Condition="1" Plmn="311 580"/>\n</EccTable>\n'
        merged = md.ecc_union([a, b, b])
        self.assertEqual(merged.count("*272911"), 1); self.assertEqual(merged.count('Ecc="911"'), 1)
        self.assertTrue(merged.startswith(a[:-len("</EccTable>\n")])); self.assertTrue(merged.endswith("</EccTable>\n"))
        self.assertEqual(md.ecc_union([a]), a)

    @unittest.skipUnless((Path.home() / "flip2-variants/dumps").is_dir() and (ROOT / "dump/super.img").is_file()
                         and (ROOT / "build/android-rt/models/base").is_file(), "needs the stock supers and a built runtime")
    def test_every_family_is_read_from_its_own_stock_super_reproducibly(self):
        done = run([sys.executable, "-I", str(HERE / "model-data.py"), str(ROOT / "build/android-rt"), "--check-only"])
        self.assertEqual(done.returncode, 0, done.stderr)
        listing = (HERE / "overlays.sha256").read_text()
        for build in ("4058G/builds/UP2H", "4058R/builds/NH62", "4058E/builds/QK5Q", "4058L/builds/PJE6", "T408DL/builds/KEE7"):
            self.assertIn(f"models/{build}/props", listing)                                # older builds: their own values
        for family in ("4058R", "4058E", "4058L", "T408DL"):
            self.assertIn(f"models/{family}/vendor/lib/libmtk-ril.so", listing)           # each its own RIL
            self.assertIn(f"models/{family}/vendor/app/mcRegistry/", listing)             # and its own TEE trustlets
        self.assertNotIn("/vendor/lib/modules/", listing.replace("  vendor/", ""))         # modules pair with our kernel
        for family in ("4058G", "4058R", "4058E", "4058L", "T408DL"):                      # the tracked props are generated
            self.assertIn(hashlib.sha256((ROOT / f"build/rootfs-overlay/usr/share/flip/models/{family}.props").read_bytes()).hexdigest()
                          + f"  props/{family}.props", listing)

    def test_family_table_and_sets(self):
        rows = [l.split("\t") for l in (MODELS / "models.tsv").read_text().splitlines() if l and not l.startswith("#")]
        self.assertEqual([r[0] for r in rows], ["UP", "NH", "QK", "PJ", "KE"])
        self.assertEqual({r[0]: r[3] for r in rows}, {"UP": "E", "NH": "E", "QK": "E", "PJ": "E", "KE": "E"})   # PJ: 4058L1 lk, 2026-11-18; KE: T408DL lk, 2026-11-19
        allowed = {  # key -> who reads it (README §3)
            "ro.product.model", "ro.product.device", "ro.build.version.incremental", "ro.vendor.tct.svn",
            "persist.vendor.disab2G", "ro.vendor.mtk_log_hide_gps", "ro.vendor.tct.custom.testsim.sbpid",
            "ro.product.publicname"}
        exclude = [re.compile(l) for l in (MODELS / "shared-exclude.txt").read_text().splitlines()
                   if l and not l.startswith("#")]
        identities = {}
        for r in rows:
            props = {}
            for line in (MODELS / f"{r[1]}.props").read_text().splitlines():
                if line.startswith("#"):
                    continue
                self.assertRegex(line, r"^[A-Za-z0-9_.-]{1,96}=.{1,91}$")
                k, v = line.split("=", 1)
                self.assertNotIn(k, props)
                props[k] = v
                self.assertIn(k, allowed)
                self.assertTrue(any(p.match(line) for p in exclude), f"{k} would also stay in the shared defaults")
            self.assertEqual(props["ro.product.model"], {"4058L": "4058L1"}.get(r[1], r[1]))   # 4058L firmware says 4058L1
            identities[r[1]] = props["ro.product.device"]
        self.assertEqual(len(set(identities.values())), len(identities))
        # what the matrix and the real build.prop files say (README §3)
        want = {"4058G": ("Gflip6_NA_OM", "UPEJ", "3", "0"), "4058R": ("Gflip6_ATT", "NH7A", "1", "1"),
                "4058E": ("Gflip6_CAN", "QK6V", "3", "0"), "4058L": ("Gflip6_USCC", "PJEP", "3", "0"),
                "T408DL": ("Gflip6_TF", "KEFS", None, "1")}
        for fam, (device, inc, disab, gps) in want.items():
            p = dict(l.split("=", 1) for l in (MODELS / f"{fam}.props").read_text().splitlines() if "=" in l and l[0] != "#")
            self.assertEqual((p["ro.product.device"], p["ro.build.version.incremental"], p.get("persist.vendor.disab2G"),
                              p["ro.vendor.mtk_log_hide_gps"]), (device, inc, disab, gps), fam)
        matrix = json.loads((ROOT / "docs/audit/variants/flip2-matrix.json").read_text())
        for m in matrix["models"]:
            if "device" in m and m["model"] in identities and "(" not in m["device"]:
                self.assertEqual(identities[m["model"]], m["device"])


# ---------------------------------------------------------------- 3. what the vendor stack sees (the real propshim)
class PropshimTests(Tmp):
    def shim(self, run_props, defaults):
        src = (ROOT / "build/tools/propshim.c").read_text()
        # each path is one named constant in propshim.c (vendor-log-floor change), so one replacement redirects it
        self.assertEqual(src.count('"/run/android-props"'), 1)
        self.assertEqual(src.count('"/etc/android-props.defaults"'), 1)
        (self.tmp / "run").write_text(run_props); (self.tmp / "def").write_text(defaults)
        src = src.replace('"/run/android-props"', f'"{self.tmp}/run"').replace(
            '"/etc/android-props.defaults"', f'"{self.tmp}/def"')
        c = self.tmp / "shim.c"; c.write_text(src)
        lib = self.tmp / f"shim{len(list(self.tmp.glob('*.so')))}.so"
        r = run(["gcc", "-shared", "-fPIC", "-O1", "-DFLIP_PROPS_HOST_TEST", "-o", str(lib), str(c)])
        self.assertEqual(r.returncode, 0, r.stderr)
        so = ctypes.CDLL(str(lib))

        def get(name):
            buf = ctypes.create_string_buffer(92)
            getattr(so, "__system_property_get")(name.encode(), buf)
            return buf.value.decode()
        return get

    DEFAULTS = ("ro.product.odm.model=4058G\nro.product.vendor.model=4058G\nro.product.odm.device=Gflip6_NA_OM\n"
                "ro.product.odm.manufacturer=TCL\nro.build.version.incremental=UPEJ\nro.vendor.mtk_log_hide_gps=0\n"
                "ro.build.version.sdk=30\n")

    def stripped(self):
        exclude = [re.compile(l) for l in (MODELS / "shared-exclude.txt").read_text().splitlines()
                   if l and not l.startswith("#")]
        return "".join(l + "\n" for l in self.DEFAULTS.splitlines() if not any(p.match(l) for p in exclude))

    def test_running_model_reaches_the_vendor_stack(self):
        fam = (MODELS / "4058R.props").read_text() + "flip.model.loaded=1\n"
        get = self.shim("ro.hardware=mt6739\n" + fam, self.stripped())
        self.assertEqual((get("ro.product.model"), get("ro.product.device"), get("ro.build.version.incremental"),
                          get("ro.vendor.mtk_log_hide_gps"), get("ro.product.manufacturer"), get("ro.build.version.sdk")),
                         ("4058R", "Gflip6_ATT", "NH7A", "1", "TCL", "30"))

    def test_unknown_model_claims_nothing(self):
        get = self.shim("flip.model.loaded=1\n", self.stripped())
        self.assertEqual((get("ro.product.model"), get("ro.product.device"), get("ro.build.version.incremental")),
                         ("", "", ""))
        self.assertEqual(get("ro.product.manufacturer"), "TCL")      # true of every Flip 2
        # the leak the stripping prevents: the old shared file answers 4058G through propshim's alias
        get_old = self.shim("flip.model.loaded=1\n", self.DEFAULTS)
        self.assertEqual(get_old("ro.product.model"), "4058G")


# ---------------------------------------------------------------- 4. carrier data union (APN networks)
APN_XML = '<?xml version="1.0"?><apns version="8">{}</apns>'


def apn(mcc, mnc, name, **kw):
    attrs = " ".join(f'{k}="{v}"' for k, v in dict(carrier=name, mcc=mcc, mnc=mnc, apn=name.lower(), type="default", **kw).items())
    return f"<apn {attrs} />"


class ApnUnionTests(Tmp):
    def merge(self, files, db):
        out = self.tmp / "out.json"
        r = run(["python3", "-I", str(MERGE)] + files + [str(db), str(out)])
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(out.read_text()), out

    def test_newest_first_by_network_never_mixed_and_idempotent(self):
        ours = self.tmp / "ours.xml"; ours.write_text(APN_XML.format(apn("310", "260", "A1") + apn("310", "260", "A2")))
        other = self.tmp / "other.xml"
        other.write_text(APN_XML.format(apn("310", "260", "B1") + apn("708", "02", "TIGO", authtype="1")))
        db = self.tmp / "db.json"
        db.write_text(json.dumps({"apns": [{"carrier": "AOSP-260", "mcc": "310", "mnc": "260"},
                                           {"carrier": "AOSP-708", "mcc": "708", "mnc": "02"},
                                           {"carrier": "AOSP-999", "mcc": "999", "mnc": "99"},
                                           {"carrier": "cid-only", "carrier_id": "5"}], "carriers": [1]}))
        out, path = self.merge([str(ours), f"{other}=4058R NH7A"], db)
        names = [a["carrier"] for a in out["apns"]]
        self.assertEqual(names, ["A1", "A2", "TIGO", "AOSP-999", "cid-only"])
        self.assertEqual(out["apns"][2]["stock_build"], "4058R NH7A")
        self.assertNotIn("stock_build", out["apns"][0])
        self.assertEqual(out["merge"], {"stock_rows": 3, "aosp_rows_kept": 2, "stock_networks": 2})
        self.assertEqual(out["carriers"], [1])
        again, path2 = self.merge([str(ours), f"{other}=4058R NH7A"], path)
        self.assertEqual(again, out)

    @unittest.skipUnless((Path.home() / "flip2-variants/dumps").is_dir() and (ROOT / "dump/super.img").is_file(),
                         "needs every stock super (FLIP_MODEL_DUMPS) and ours")
    def test_committed_database_is_the_merge_of_every_build_local(self):
        """From scratch: AOSP rows, then ours, then every other build (merge-apns.sh), equals the committed file."""
        done = run(["bash", str(HERE / "merge-apns.sh"), "--check"])
        self.assertEqual(done.returncode, 0, done.stderr)
        want = json.loads((ROOT / "build/rootfs-overlay/usr/share/flip/carriers.json").read_text())
        added = {(a["mcc"], a["mnc"], a["stock_build"]) for a in want["apns"] if a.get("stock_build")}
        self.assertEqual(added, {("708", "02", "4058R NH7A"), ("312", "140", "T408DL KEFS")})

# ---------------------------------------------------------------- local: the real images
def complete_supers():
    found = {"4058G-ours(UPEJ-OTA)": ROOT / "dump/super.img",
             "4058R-NH6B": next(iter(VARIANTS.glob("4058C/MT6739_*/super.img")), None),
             "4058R-NH62": next(iter(VARIANTS.glob("4058C/NH62/*/super.img")), None),
             "4058R-NH7A": next(iter(VARIANTS.glob("4058C/NH7A/*/super.img")), None),
             "4058E-QK5Q": next(iter(VARIANTS.glob("4058E/Stock ROM dumps/QK5Q/MT6739_*/super.img")), CACHE / "e/super.img")}
    return {k: v for k, v in found.items() if v and v.exists() and v.stat().st_size == SUPER}


class LocalDumpTests(unittest.TestCase):
    def test_synthetic_layouts_are_the_real_ones_local(self):
        supers = complete_supers()
        if not supers:
            self.skipTest("local: no complete stock super on this host")
        for name, path in supers.items():
            with self.subTest(name):
                got = lpsuper.read_layout(path)
                parsed = {p["name"]: [(e["sector"] * SECTOR, e["sectors"] * SECTOR) for e in p["extents"]]
                          for p in got["partitions"]}
                self.assertEqual(parsed, LAYOUTS[name])
        self.assertEqual(len(supers), 5, f"only {sorted(supers)} present")

    def test_shared_defaults_lose_only_identity_local(self):
        old = ROOT / "build/android-rt/android-props.defaults"
        if not old.exists():
            self.skipTest("local: build/android-rt not present")
        exclude = [re.compile(l) for l in (MODELS / "shared-exclude.txt").read_text().splitlines()
                   if l and not l.startswith("#")]
        lines = old.read_text().splitlines()
        if not any(p.match(l) for l in lines for p in exclude):
            self.skipTest("local: android-rt was already extracted with the exclusions")
        kept = [l for l in lines if not any(p.match(l) for p in exclude)]
        self.assertFalse([l for l in kept if re.search(r"4058|T408|Gflip6_|gflip6(naom|att|can|uscc|tf)|UPEJ|PEJ", l)])
        removed = {l.split("=", 1)[0] for l in lines} - {l.split("=", 1)[0] for l in kept}
        family = {l.split("=", 1)[0] for l in (MODELS / "4058G.props").read_text().splitlines() if "=" in l and l[0] != "#"}
        # removed and not re-served for 4058G: identity/version keys no stock vendor binary reads (README §3)
        self.assertEqual(sorted(removed - family), sorted([
            "ro.bootimage.build.fingerprint", "ro.build.description", "ro.build.display.id", "ro.build.flavor",
            "ro.build.product", "ro.build.sw_version", "ro.build.tf_modelnumber", "ro.odm.build.fingerprint",
            "ro.odm.build.version.incremental", "ro.product.odm.device", "ro.product.odm.model", "ro.product.odm.name",
            "ro.product.system.device", "ro.product.system.model", "ro.product.system.name",
            "ro.product.vendor.device", "ro.product.vendor.model", "ro.product.vendor.name",
            "ro.system.build.fingerprint", "ro.system.build.version.incremental", "ro.tct.sys.ver",
            "ro.vendor.build.fingerprint", "ro.vendor.build.version.incremental", "ro.vendor.tct.cdma.less.device",
            "ro.vendor.tct.ver.system", "ro.vendor.tct.ver.vendor"]))
        old_map = dict(l.split("=", 1) for l in lines)
        fam = dict(l.split("=", 1) for l in (MODELS / "4058G.props").read_text().splitlines() if "=" in l and l[0] != "#")
        for k, v in fam.items():
            if k in old_map:
                self.assertEqual(old_map[k], v, k)               # 4058G keeps every value it had
        # and what propshim answered for the aliases before (ro.product.odm.* via its fallback) is still the answer
        self.assertEqual((old_map["ro.product.odm.model"], old_map["ro.product.odm.device"]),
                         (fam["ro.product.model"], fam["ro.product.device"]))


if __name__ == "__main__":
    unittest.main()

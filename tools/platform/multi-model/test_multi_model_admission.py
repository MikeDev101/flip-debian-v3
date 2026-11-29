#!/usr/bin/env python3
"""Offline stage-1 admission and rescue-writer contracts; never uses real adb.

These tests assert safe refusal. The reviewed baseline fails two of them.
Synthetic LP construction and the adb simulator are shared with the existing
multi-model suite rather than copied. No private dumps or handset are read.
"""
import hashlib
import importlib.util
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    "multi_model_fixture", ROOT / "tools/platform/multi-model/test_multi_model.py")
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)
lp = fixture.lpsuper
MIB = fixture.MIB
SUPER = fixture.SUPER
TAIL = 1612 * MIB
BASE = {"system": [(MIB, 8 * MIB)]}
OCCUPIED = dict(BASE, updated=[(TAIL, 4 * MIB)])


class MetadataAdmission(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="flip-model-review-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.image = self.root / "super.img"

    def test_known_metadata_allows_safe_tail_control(self):
        fixture.write_super(self.image, BASE)
        self.assertEqual(lp.bringup_offset_mib(
            lp.read_layout(self.image), SUPER, 4 * MIB), 1612)

    def test_supported_occupied_backup_refuses_control(self):
        fixture.write_super(self.image, BASE)
        blob = fixture.lp_metadata(list(OCCUPIED.items()))
        with self.image.open("r+b") as image:
            image.seek(12288 + 3 * 65536)  # slot 1 backup only
            image.write(blob)
        with self.assertRaises(lp.LayoutError):
            lp.bringup_offset_mib(lp.read_layout(self.image), SUPER, 4 * MIB)

    def test_checksum_corrupt_backup_still_allows_valid_copies_control(self):
        fixture.write_super(self.image, BASE)
        with self.image.open("r+b") as image:
            image.seek(12288 + 3 * 65536 + 12)
            image.write(b"\xff" * 32)
        layout = lp.read_layout(self.image)
        self.assertEqual(len(layout["copies"]), 3)
        self.assertTrue(any("checksum mismatch" in error for error in layout["errors"]))
        self.assertEqual(lp.bringup_offset_mib(layout, SUPER, 4 * MIB), 1612)

    def test_checksum_valid_unknown_backup_never_authorizes_a_write(self):
        fixture.write_super(self.image, BASE)
        blob = fixture.lp_metadata(list(OCCUPIED.items()), minor=3)
        # This is intact, checksummed metadata of an unsupported version,
        # rather than a torn or empty copy. The parser must not guess its use.
        self.assertEqual(hashlib.sha256(blob[:12] + b"\0" * 32 +
                                        blob[44:256]).digest(), blob[12:44])
        with self.image.open("r+b") as image:
            image.seek(12288 + 3 * 65536)
            image.write(blob)
        with self.assertRaises(lp.LayoutError,
                               msg="unsupported valid copy was discarded and tail write approved"):
            lp.bringup_offset_mib(lp.read_layout(self.image), SUPER, 4 * MIB)

    def test_changed_layout_during_upload_is_refused_before_data_write(self):
        # Reuse only the synthetic setup, never any tests that read stock dumps.
        simulator = fixture.Stage1Tests()
        simulator.tmp = self.root
        fake, rootfs, _, env = simulator.phone(BASE)
        new_image = self.root / "new-layout.img"
        fixture.write_super(new_image, OCCUPIED)
        new_metadata = self.root / "new-metadata"
        with new_image.open("rb") as image:
            new_metadata.write_bytes(image.read(MIB))
        env["REVIEW_NEW_METADATA"] = str(new_metadata)

        # Simulate a stock-side allocation after inspection, during the upload.
        # Every adb invocation, including the installer writes, stays in FAKE.
        before = 'push) cp "$2" "$FAKE/tmp/$(basename "$3")"; exit 0 ;;'
        after = '''push)
 cp "$2" "$FAKE/tmp/$(basename "$3")" || exit 1
 if [ ! -e "$FAKE/layout-changed" ]; then
   dd if="$REVIEW_NEW_METADATA" of="$FAKE/dev/super" bs=1048576 count=1 conv=notrunc status=none || exit 1
   touch "$FAKE/layout-changed"
 fi
 exit 0 ;;'''
        adb = fake / "bin/adb"
        text = adb.read_text()
        self.assertEqual(text.count(before), 1)
        adb.write_text(text.replace(before, after))
        sentinel = b"STOCK-EXTENT-PRESERVE" * 100
        with (fake / "dev/super").open("r+b") as image:
            image.seek(TAIL)
            image.write(sentinel)

        completed = subprocess.run(["bash", str(fixture.STAGE1)], env=env,
                                   capture_output=True, text=True, timeout=20)
        self.assertNotEqual(completed.returncode, 0, completed.stdout)
        self.assertIn("LP metadata of super changed", completed.stderr)
        self.assertTrue((fake / "layout-changed").exists(), "layout change not injected")
        self.assertFalse((fake / "rebooted").exists())
        with (fake / "dev/super").open("rb") as image:
            image.seek(TAIL)
            actual = image.read(len(sentinel))
        self.assertTrue(actual == sentinel,
                        "installer detected metadata change only after overwriting the newly occupied tail")


class RescueAdmission(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="flip-rescue-review-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def phone(self, name="case"):
        simulator = fixture.Stage1Tests()
        simulator.tmp = self.root / name
        simulator.tmp.mkdir()
        return simulator.phone(BASE)

    @staticmethod
    def tail(fake):
        with (fake / "dev/super").open("rb") as image:
            image.seek(TAIL)
            return image.read(4 * MIB)

    @staticmethod
    def install(env):
        return subprocess.run(["bash", str(fixture.STAGE1)], env=env,
                              capture_output=True, text=True, timeout=30)

    def test_nonminimal_or_wrong_rescue_never_writes_super(self):
        cases = [
            ("not rescue", '', {"FAKE_RESCUE_STATE": "debian"}),
            ("missing marker", 'rm "$FAKE/run/flip-rescue"', {}),
            ("existing root", 'touch "$FAKE/run/flip-root"', {}),
            ("disk root", 'echo "disk / ext4 rw 0 0" > "$FAKE/proc/mounts"', {}),
            ("android init", 'ln -sfn /system/bin/init "$FAKE/proc/1/exe"', {}),
            ("property socket", 'touch "$FAKE/dev/socket/property_service"', {}),
            ("different unit", 'echo ffeeddccbbaa99887766554433221100 > "$FAKE/sys/class/block/mmcblk0/device/cid"', {}),
            ("different size", f'truncate -s {SUPER-MIB} "$FAKE/dev/super"', {}),
            ("ambiguous super", 'mkdir "$FAKE/sys/class/block/mmcblk0p42"; echo PARTNAME=super > "$FAKE/sys/class/block/mmcblk0p42/uevent"', {}),
        ]
        for index, (name, hook, changes) in enumerate(cases):
            with self.subTest(name=name):
                fake, _, _, env = self.phone(str(index))
                before = self.tail(fake)
                if hook:
                    script = fake / "after-boot.sh"
                    script.write_text(hook + "\n")
                    env["FAKE_AFTER_BOOT_SCRIPT"] = str(script)
                env.update(changes)
                result = self.install(env)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(self.tail(fake), before)
                self.assertFalse((fake / "rebooted").exists())

    def test_competing_installer_lock_is_preserved(self):
        fake, _, _, env = self.phone()
        lock = fake / "run/flip-stage1"
        lock.mkdir(mode=0o700)
        (lock / "owner").write_text("another-installer\n")
        before = self.tail(fake)
        result = self.install(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((lock / "owner").read_text(), "another-installer\n")
        self.assertEqual(self.tail(fake), before)
        self.assertFalse((fake / "rebooted").exists())

    def test_images_must_fit_before_bootstrap(self):
        for kind in ("rescue", "boot"):
            with self.subTest(image=kind):
                fake, _, boot, env = self.phone(kind)
                if kind == "rescue":
                    (fake / "dev/recovery").write_bytes(b"small")
                else:
                    sys.path.insert(0, str(ROOT / "tests"))
                    from test_avb_partition import stock_dump
                    boot.write_bytes(stock_dump("recovery", 33 * MIB))   # made for recovery, but too large
                result = self.install(env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("does not fit recovery", result.stderr)
                self.assertFalse((fake / "bootstrapped").exists())

    def test_invalid_console_output_cannot_pass_identity_checks(self):
        fake, _, _, env = self.phone()
        control = fake / "bin/unframed-control"
        control.write_text('#!/bin/bash\nif [ "$1" = rescue-sh ]; then echo UNFRAMED; exit 0; fi\nexec "$FAKE/bin/control" "$@"\n')
        control.chmod(0o755)
        env["FLIP_STAGE1_CONTROL"] = str(control)
        before = self.tail(fake)
        result = self.install(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.tail(fake), before)
        self.assertFalse((fake / "rebooted").exists())

    def test_failed_transfer_never_reboots_and_leaves_no_receiver(self):
        for fault in ("before", "partial", "corrupt", "interrupt", "orphan"):
            with self.subTest(fault=fault):
                fake, _, _, env = self.phone(fault)
                env["FAKE_TRANSFER_FAULT"] = fault
                result = self.install(env)
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                if fault == "interrupt":
                    self.assertTrue((fake / "interrupted").exists(), result.stderr)
                    self.assertEqual(result.returncode, 143, result.stderr)
                if fault == "orphan":
                    self.assertTrue((fake / "orphaned").exists(), result.stderr)
                self.assertFalse((fake / "rebooted").exists())
                self.assertFalse((fake / "run/flip-stage1").exists(), result.stderr)
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                    probe.settimeout(.5)
                    self.assertNotEqual(probe.connect_ex(("127.0.0.1", int(env["FAKE_RESCUE_PORT"]))), 0,
                                        "orphan receiver still listening after failed transfer")

    def test_unreadable_live_worker_preserves_lock_then_recovers(self):
        fake, _, _, env = self.phone()
        env.update(FAKE_TRANSFER_FAULT="before", FAKE_PROC_READ_ERROR="1")
        result = self.install(env)
        cleanup = [path for path in (fake / "tmp").glob("remote-*.sh")
                   if "owned_groups()" in path.read_text()]
        try:
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue((fake / "proc-read-error-injected").exists(), result.stderr)
            self.assertTrue((fake / "run/flip-stage1/owner").exists(), result.stderr)
            self.assertIn("lock is retained", result.stderr)
            self.assertFalse((fake / "rebooted").exists())
        finally:
            # Repair only the private proc view and replay the actual captured
            # cleanup, so the test itself never leaves a receiver behind.
            env.pop("FAKE_PROC_READ_ERROR", None)
            marker = fake / "proc-read-error-injected"
            if marker.exists():
                pid = marker.read_text().strip()
                entry = fake / "proc-view" / pid / "environ"
                entry.unlink(missing_ok=True)
                entry.symlink_to(f"/proc/{pid}/environ")
            self.assertTrue(cleanup, "actual cleanup script was not captured")
            repaired = subprocess.run([str(fake / "bin/sh"), str(cleanup[-1])],
                                      env=env, capture_output=True, text=True, timeout=15)
            self.assertEqual(repaired.returncode, 0, repaired.stderr)
            self.assertFalse((fake / "run/flip-stage1").exists())

    def test_wrong_receiver_greeting_sends_no_image(self):
        fake, _, _, env = self.phone()
        env["FAKE_BAD_HELLO"] = "1"
        before = self.tail(fake)
        result = self.install(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unexpected receiver transfer identity", result.stderr)
        self.assertEqual(self.tail(fake), before)
        self.assertFalse((fake / "rebooted").exists())
        self.assertFalse((fake / "run/flip-stage1").exists(), result.stderr)

    def test_extra_sender_bytes_cannot_cross_image_boundary(self):
        fake, rootfs, _, env = self.phone()
        sentinel = b"KEEP-OUTSIDE-IMAGE" * 256
        with (fake / "dev/super").open("r+b") as image:
            image.seek(TAIL + rootfs.stat().st_size)
            image.write(sentinel)
        env["FAKE_TRANSFER_FAULT"] = "extra"
        result = self.install(env)
        self.assertNotEqual(result.returncode, 0)
        with (fake / "dev/super").open("rb") as image:
            image.seek(TAIL + rootfs.stat().st_size)
            self.assertEqual(image.read(len(sentinel)), sentinel)
        self.assertFalse((fake / "rebooted").exists())
        self.assertFalse((fake / "run/flip-stage1").exists(), result.stderr)

    @staticmethod
    def stock(fake):
        """Everything stock boots from: the boot partition and super below the bring-up slot."""
        return fixture.sha_region(fake / "dev/boot"), fixture.sha_region(fake / "dev/super", 0, TAIL)

    def test_android_side_lock_refuses_a_second_installer(self):
        fake, _, _, env = self.phone()
        lock = fake / "android-stage1.lock"
        lock.mkdir(mode=0o700)
        (lock / "owner").write_text("another-installer\n")
        recovery = fixture.sha_region(fake / "dev/recovery")
        result = self.install(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("another installer is writing this handset", result.stderr)
        self.assertEqual((lock / "owner").read_text(), "another-installer\n")
        self.assertEqual(fixture.sha_region(fake / "dev/recovery"), recovery)
        self.assertFalse((fake / "bootstrapped").exists())

    def test_interrupt_during_android_upload_releases_lock_and_writes_nothing(self):
        fake, _, _, env = self.phone()
        adb = fake / "bin/adb"
        text = adb.read_text()
        before = 'push) cp "$2" "$FAKE/tmp/$(basename "$3")"; exit 0 ;;'
        self.assertEqual(text.count(before), 1)
        adb.write_text(text.replace(before, 'push) cp "$2" "$FAKE/tmp/$(basename "$3")"; kill -TERM $PPID; exit 0 ;;'))
        recovery, stock = fixture.sha_region(fake / "dev/recovery"), self.stock(fake)
        result = self.install(env)
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertIn("No final reboot requested", result.stderr)
        self.assertEqual(fixture.sha_region(fake / "dev/recovery"), recovery)
        self.assertEqual(self.stock(fake), stock)
        self.assertFalse((fake / "android-stage1.lock").exists(), "Android lock left behind")
        self.assertEqual(list((fake / "tmp").glob("*.img")), [], "staged image left behind")
        self.assertFalse((fake / "bootstrapped").exists())

    def test_failed_recovery_write_after_tail_leaves_stock_bootable(self):
        fake, rootfs, boot, env = self.phone()
        env["FAKE_TRANSFER_FAULT"] = "corrupt-recovery"
        stock = self.stock(fake)
        result = self.install(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("VERIFIED super@1612MiB", result.stdout)
        self.assertIn("rescue recovery write not verified", result.stderr)
        self.assertIn("No final reboot requested", result.stderr)
        self.assertEqual(self.stock(fake), stock, "stock boot or stock super changed")
        self.assertFalse((fake / "rebooted").exists())
        self.assertFalse((fake / "run/flip-stage1").exists(), result.stderr)

    def test_metadata_change_during_rescue_write_is_never_rebooted(self):
        fake, _, _, env = self.phone()
        env["FAKE_TRANSFER_FAULT"] = "metadata-changed"
        result = self.install(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("LP metadata of super changed", result.stdout + result.stderr)
        self.assertNotIn("VERIFIED super", result.stdout)
        self.assertFalse((fake / "rebooted").exists())
        self.assertFalse((fake / "run/flip-stage1").exists(), result.stderr)

    def test_console_loss_mid_write_keeps_lock_then_rerun_after_power_loss_installs(self):
        fake, rootfs, boot, env = self.phone()
        env["FAKE_TRANSFER_FAULT"] = "console-lost"
        stock = self.stock(fake)
        result = self.install(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("lost rescue control while writing super", result.stderr)
        self.assertIn("lock is retained", result.stderr)
        self.assertIn("Do not reboot or retry", result.stderr)
        self.assertTrue((fake / "run/flip-stage1/owner").exists())
        self.assertFalse((fake / "rebooted").exists())
        # The unreachable phone's receiver still finishes on its own; then the power is cut (RAM state gone).
        deadline = time.monotonic() + 15
        while not (fake / "run/flip-stage1/result").exists() and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertTrue((fake / "run/flip-stage1/result").exists(), "receiver did not finish")
        shutil.rmtree(fake / "run/flip-stage1")
        (fake / "console-lost").unlink()
        (fake / "bootstrapped").unlink()
        self.assertEqual(self.stock(fake), stock)
        # Stock boots again (boot untouched); running stage 1 from the start converges.
        env.pop("FAKE_TRANSFER_FAULT")
        result = self.install(env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(self.stock(fake), stock)
        self.assertEqual(fixture.sha_region(fake / "dev/super", TAIL, rootfs.stat().st_size),
                         fixture.sha_region(rootfs))
        self.assertIn("VERIFIED bring-up root", result.stdout)

    def test_wrong_arrived_root_is_not_reported_as_success(self):
        fake, _, _, env = self.phone()
        env["FAKE_ARRIVED_ROOT"] = "main"
        result = self.install(env)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((fake / "rebooted").exists())
        self.assertIn("unexpected handset or root", result.stderr)
        self.assertIn("Final reboot request was attempted", result.stderr)
        self.assertNotIn("VERIFIED bring-up root", result.stdout)

    def test_lost_reboot_ack_is_resolved_by_verified_root_arrival(self):
        fake, _, _, env = self.phone()
        env["FAKE_LOSE_REBOOT_ACK"] = "1"
        result = self.install(env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertTrue((fake / "reboot-ack-lost").exists())
        self.assertTrue((fake / "rebooted").exists())
        self.assertIn("Reboot acknowledgement was lost", result.stderr)
        self.assertIn("VERIFIED bring-up root", result.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)

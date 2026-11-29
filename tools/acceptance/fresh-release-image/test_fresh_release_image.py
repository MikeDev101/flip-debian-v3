#!/usr/bin/env python3
"""Host-only fixture and negative tests for tools/acceptance/fresh-release-image/.

Covers:
  - End-to-end CLI rehearsal (rehearse.sh) with zero device/sudo/network/credential access
  - Two-run bit-for-bit reproducibility of rootfs-1g.ext4, flip-boot.img,
    flip-rescue.img, SHA256SUMS, and release-manifest.json
  - Both access policies: USB-only operator pubkey and FLIP_NO_REMOTE_ACCESS=1
  - Fresh-clone and bit-for-bit gates of the tracked build scripts against a copy of the working tree's
    tracked files, with a mutated mkboot.sh as the control (real make, mkboot.sh, mkfs.ext4, and audit)
  - Stage-2 partition room (cache, super, userdata resize2fs, 1612 MiB window,
    and 14 R/P/N sentinel partition hashes)
  - Real build/initramfs/init 3+3+rescue boot-attempt rollback cascade,
    flip-bootok / flip-commit, and install-power-provenance.py rollback
  - 12 must-fail fault injections across manifests, AVB footers/rollback, ext4
    4.14 flags, partition boundaries, rootfs room, credential leaks, devmode,
    and initramfs rollback logic.

Run:
    PYTHONDONTWRITEBYTECODE=1 python3 -I -B tools/acceptance/fresh-release-image/test_fresh_release_image.py
"""
import sys

sys.dont_write_bytecode = True

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
REHEARSE_SH = HERE / "rehearse.sh"
REHEARSE_PY = HERE / "rehearse.py"


def _load_rehearse():
    spec = importlib.util.spec_from_file_location("fresh_release_rehearse", REHEARSE_PY)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rehearse = _load_rehearse()


def _parse_report(stdout: str) -> dict[str, tuple[str, str]]:
    items: dict[str, tuple[str, str]] = {}
    for line in stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split(None, 2)
        if len(parts) >= 2 and parts[0] in rehearse.STATUSES:
            if parts[1] in items:
                raise AssertionError(f"duplicate item {parts[1]} in output:\n{stdout}")
            items[parts[1]] = (parts[0], parts[2] if len(parts) > 2 else "")
    return items


class FreshReleaseImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shared_tmp = tempfile.TemporaryDirectory(prefix="flip-fresh-rel-suite-")
        cls.shared_dir = Path(cls.shared_tmp.name)
        cls.empty_home = cls.shared_dir / "empty-home"
        cls.empty_home.mkdir(parents=True, exist_ok=True)

        # Compile tracked ARM userland once for fast per-test reuse; CLI test also exercises full compilation
        cls.arm_bins = rehearse.compile_arm_userland(
            REPO_ROOT,
            cls.shared_dir / "shared-arm-bin",
            cls.empty_home,
        )

        # Generate sanitized operator public key; delete private half immediately
        kdir = cls.shared_dir / "key"
        kdir.mkdir(mode=0o700)
        priv = kdir / "op_ed25519"
        cls.pubkey = kdir / "op_ed25519.pub"
        subprocess.run(
            [
                rehearse._find_tool("ssh-keygen"),
                "-q", "-t", "ed25519", "-N", "",
                "-C", "suite-op@example.invalid",
                "-f", str(priv),
            ],
            env=rehearse._clean_env(cls.empty_home),
            check=True,
        )
        priv.unlink()

        # Shared baseline build for fast mutation/verification tests
        cls.base_out = cls.shared_dir / "base-out"
        cls.base_build = rehearse.build_rehearsal_images(
            repo_root=REPO_ROOT,
            work_dir=cls.shared_dir / "base-work",
            out_dir=cls.base_out,
            access_mode="usb-key",
            pubkey_file=cls.pubkey,
            epoch=rehearse.DEFAULT_EPOCH,
            seed_label="suite-base-v1",
            arm_bins=cls.arm_bins,
        )

    @classmethod
    def tearDownClass(cls):
        cls.shared_tmp.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-fresh-rel-case-")
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)

    def _copy_base_out(self, dst_name: str = "out-copy") -> Path:
        dst = self.work / dst_name
        dst.mkdir(parents=True, exist_ok=True)
        cp_bin = rehearse._find_tool("cp")
        for item in self.base_out.iterdir():
            subprocess.run(
                [cp_bin, "--sparse=always", str(item), str(dst / item.name)],
                env=rehearse._clean_env(self.empty_home),
                check=True,
            )
        return dst

    def _export_tracked_repo_subset(self, dest: Path) -> Path:
        """The working tree's tracked build/ and tools/ files: what a fresh clone of this change contains."""
        listing = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--", "build", "tools"],
            capture_output=True, env=rehearse._clean_env(self.empty_home), check=True,
        ).stdout.split(b"\0")
        for rel in (r.decode() for r in listing if r):
            src = REPO_ROOT / rel
            if not src.exists() and not src.is_symlink():
                continue                                   # deleted in the working tree
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dest / rel, follow_symlinks=False)
        return dest

    def test_cli_end_to_end_rehearse_sh_leaves_no_temp_files(self):
        isolated_tmp = self.work / "cli-tmp"
        isolated_tmp.mkdir()
        env = rehearse._clean_env(self.empty_home, {"TMPDIR": str(isolated_tmp)})
        res = subprocess.run(
            ["/bin/sh", str(REHEARSE_SH)],
            capture_output=True,
            text=True,
            env=env,
            timeout=90,
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}")
        parsed = _parse_report(res.stdout)
        fails = [k for k, (st, _) in parsed.items() if st == "FAIL"]
        self.assertEqual(fails, [], msg=res.stdout)
        for expected_pass in (
            "source-tracked-closure",
            "source-credential-contract",
            "source-ext4-414-flags",
            "source-partition-discipline",
            "source-avb-and-cascade",
            "arm-userland-build",
            "rootfs-provisioning-and-hygiene",
            "rootfs-image-and-room",
            "boot-and-rescue-images-room",
            "reproducible-manifests",
            "partition-layout-and-room",
            "rollback-cascade-and-commit",
            "power-provenance-rollback",
        ):
            self.assertIn(expected_pass, parsed)
            self.assertEqual(parsed[expected_pass][0], "PASS", msg=f"{expected_pass}: {parsed[expected_pass]}")
        self.assertEqual(parsed["handset-install-verification"][0], "TODO")
        self.assertEqual(list(isolated_tmp.iterdir()), [], "rehearse.sh left stray files in TMPDIR")

    def test_two_run_bit_for_bit_reproducibility_and_seed_sensitivity(self):
        out_b = self.work / "out-b"
        rehearse.build_rehearsal_images(
            repo_root=REPO_ROOT,
            work_dir=self.work / "work-b",
            out_dir=out_b,
            access_mode="usb-key",
            pubkey_file=self.pubkey,
            epoch=rehearse.DEFAULT_EPOCH,
            seed_label="suite-base-v1",
            arm_bins=self.arm_bins,
        )
        for fname in (
            "rootfs-1g.ext4",
            "flip-boot.img",
            "flip-rescue.img",
            "SHA256SUMS",
            "release-manifest.json",
        ):
            self.assertEqual(
                rehearse._sha256_file(self.base_out / fname),
                rehearse._sha256_file(out_b / fname),
                f"non-reproducible output {fname}",
            )

        # Changing seed_label deterministically changes rootfs UUID and manifest hash
        out_c = self.work / "out-c"
        rehearse.build_rehearsal_images(
            repo_root=REPO_ROOT,
            work_dir=self.work / "work-c",
            out_dir=out_c,
            access_mode="usb-key",
            pubkey_file=self.pubkey,
            epoch=rehearse.DEFAULT_EPOCH,
            seed_label="suite-base-v2",
            arm_bins=self.arm_bins,
        )
        self.assertNotEqual(
            rehearse._sha256_file(self.base_out / "rootfs-1g.ext4"),
            rehearse._sha256_file(out_c / "rootfs-1g.ext4"),
        )
        rehearse.verify_release_manifest(out_c, self.empty_home)

    def test_no_remote_access_mode_blocks_ssh_root_everywhere(self):
        out_none = self.work / "out-none"
        built = rehearse.build_rehearsal_images(
            repo_root=REPO_ROOT,
            work_dir=self.work / "work-none",
            out_dir=out_none,
            access_mode="none",
            pubkey_file=None,
            epoch=rehearse.DEFAULT_EPOCH,
            seed_label="no-ssh-v1",
            arm_bins=self.arm_bins,
        )
        self.assertEqual(built["ssh_policy"]["usb_permitrootlogin"], "no")
        self.assertEqual(built["ssh_policy"]["wifi_permitrootlogin"], "no")
        self.assertFalse((built["rootfs_dir"] / "root/.ssh/authorized_keys").exists())
        rehearse.verify_release_manifest(out_none, self.empty_home)

    def test_fresh_clone_and_bit_for_bit_build_scripts(self):
        """The six fresh-clone/reproducibility gates hold in the tracked scripts; a mutated mkboot.sh fails them."""
        repo = self._export_tracked_repo_subset(self.work / "repo")
        repo2 = self._export_tracked_repo_subset(self.work / "repo-2")
        mutated = self._export_tracked_repo_subset(self.work / "mutated")
        mutated2 = self._export_tracked_repo_subset(self.work / "mutated-2")
        for tree in (mutated, mutated2):          # the old ramdisk command: host times, inode order, gzip stamp
            mk = tree / "build/mkboot.sh"
            mk.write_text(mk.read_text().replace(" --reproducible", "").replace("gzip -9 -n", "gzip -9")
                          .replace('find "$OUT/rd" -exec touch', ': find "$OUT/rd" -exec touch'))

        # 1. Fresh clone: the recovery console builds from the repository alone (libvterm vendored in build/gui/vterm,
        #    the Terminus fonts committed in build/gui/font_terminus.h), never from the rootfs; without the committed
        #    fonts it cannot build (the control).
        plan = subprocess.run(["make", "-n", "-C", str(repo / "build/flipterm")], capture_output=True, text=True,
                              env=rehearse._clean_env(self.empty_home))
        self.assertEqual(plan.returncode, 0, msg=plan.stderr)
        self.assertIn("gui/vterm/src", plan.stdout)
        self.assertNotIn("rootfs", plan.stdout)
        (mutated2 / "build/gui/font_terminus.h").unlink()
        broken = subprocess.run(["make", "-n", "-C", str(mutated2 / "build/flipterm")], capture_output=True, text=True,
                                env=rehearse._clean_env(self.empty_home))
        self.assertNotEqual(broken.returncode, 0)
        self.assertIn("font_terminus.h", broken.stderr)

        # 2. Strict script audit: the tracked scripts pass, the mutated mkboot.sh fails exactly that gate
        rep = rehearse.Reporter()
        rehearse.source_audit(repo, rep, require_reproducible_scripts=True)
        self.assertEqual(rep.fail_count, 0, msg=rep.format_output())
        bad = rehearse.Reporter()
        rehearse.source_audit(mutated, bad, require_reproducible_scripts=True)
        self.assertEqual(bad.fail_count, 1, msg=bad.format_output())

        # 3. Real build/mkboot.sh in two trees at different wall times: identical; the mutated control diverges
        def prep_mkboot_tree(tree_root: Path):
            bdir = tree_root / "build"
            (bdir / "busybox.static").write_bytes(rehearse._make_elf32_arm_placeholder("bb", 65536))
            (bdir / "busybox.static").chmod(0o755)
            for h in ("fbkeys", "reboot2", "flip-bootanim"):
                shutil.copyfile(self.arm_bins[h], bdir / "tools" / h)
                (bdir / "tools" / h).chmod(0o755)
            sdir = tree_root / "stock"
            (sdir / "unpack/boot").mkdir(parents=True, exist_ok=True)
            (sdir / "unpack/recovery").mkdir(parents=True, exist_ok=True)
            (sdir / "unpack/boot/kernel").write_bytes(rehearse._deterministic_bytes("k-small", 131072, b"SYNTH\n"))
            (sdir / "unpack/boot/dtb").write_bytes(
                rehearse._deterministic_bytes("dtb", rehearse.SYNTH_DTB_BYTES, b"\xd0\x0d\xfe\xed")
            )
            (sdir / "unpack/recovery/recovery_dtbo").write_bytes(
                rehearse._deterministic_bytes("rdtbo", rehearse.SYNTH_RDTBO_BYTES, b"\xd7\xb7\xab\x1e")
            )
            (sdir / "boot.img").write_bytes(
                rehearse._make_synthetic_avb_stock_image("boot", rehearse.BOOT_PART_BYTES, 5, 1600)
            )
            (sdir / "recovery.img").write_bytes(
                rehearse._make_synthetic_avb_stock_image("recovery", rehearse.BOOT_PART_BYTES, 0, 1472)
            )

        for tree in (repo, repo2, mutated, mutated2):
            prep_mkboot_tree(tree)
        mk_env = rehearse._clean_env(self.empty_home, {"SOURCE_DATE_EPOCH": str(rehearse.DEFAULT_EPOCH)})
        for first, second in ((repo, mutated), (repo2, mutated2)):
            for tree in (first, second):
                subprocess.run(["/bin/bash", "./mkboot.sh"], cwd=str(tree / "build"), env=mk_env,
                               stdout=subprocess.DEVNULL, check=True)
            time.sleep(1.1)
        self.assertEqual(
            rehearse._sha256_file(repo / "build/out/flip-boot.img"),
            rehearse._sha256_file(repo2 / "build/out/flip-boot.img"),
        )
        self.assertNotEqual(
            rehearse._sha256_file(mutated / "build/out/flip-boot.img"),
            rehearse._sha256_file(mutated2 / "build/out/flip-boot.img"),
        )
        meta = rehearse.parse_boot_and_avb(repo / "build/out/flip-boot.img")
        control = rehearse.parse_boot_and_avb(mutated / "build/out/flip-boot.img")
        self.assertEqual(meta["avb_rollback_index"], control["avb_rollback_index"])
        self.assertEqual(set(meta["ramdisk_entries"].keys()), set(control["ramdisk_entries"].keys()))

        # 4. Raw mkfs.ext4 (control) vs the deterministic one build-all.sh uses on identical staged rootfs directories
        r1 = self.work / "r1"; r2 = self.work / "r2"
        (r1 / "etc").mkdir(parents=True); (r2 / "etc").mkdir(parents=True)
        (r1 / "etc/hostname").write_text("flip\n"); time.sleep(1.1); (r2 / "etc/hostname").write_text("flip\n")
        mkfs_bin = rehearse._find_tool("mkfs.ext4")
        subprocess.run(
            [mkfs_bin, "-q", "-F", "-L", "flip-root", "-O", "^orphan_file,^metadata_csum_seed", "-E", "root_owner=0:0", "-d", str(r1), str(self.work / "old1.ext4"), "16M"],
            env=rehearse._clean_env(self.empty_home), check=True,
        )
        subprocess.run(
            [mkfs_bin, "-q", "-F", "-L", "flip-root", "-O", "^orphan_file,^metadata_csum_seed", "-E", "root_owner=0:0", "-d", str(r2), str(self.work / "old2.ext4"), "16M"],
            env=rehearse._clean_env(self.empty_home), check=True,
        )
        self.assertNotEqual(rehearse._sha256_file(self.work / "old1.ext4"), rehearse._sha256_file(self.work / "old2.ext4"))

        u1, s1 = rehearse._deterministic_uuids("ctrl", rehearse.DEFAULT_EPOCH)
        rehearse._mkfs_ext4_deterministic(r1, self.work / "new1.ext4", "16M", "flip-root", u1, s1, rehearse.DEFAULT_EPOCH, self.empty_home)
        rehearse._mkfs_ext4_deterministic(r2, self.work / "new2.ext4", "16M", "flip-root", u1, s1, rehearse.DEFAULT_EPOCH, self.empty_home)
        self.assertEqual(rehearse._sha256_file(self.work / "new1.ext4"), rehearse._sha256_file(self.work / "new2.ext4"))

    def test_partition_layout_and_rollback_cascade_direct(self):
        lay = rehearse.rehearse_partition_layout(self.base_out, self.work / "lay", self.empty_home)
        self.assertEqual(lay["cache_meta"]["volume_name"], "flip-state")
        self.assertEqual(lay["super_meta"]["volume_name"], "flip-golden")
        self.assertEqual(lay["userdata_meta"]["block_count"], rehearse.USERDATA_PART_BYTES // 4096)
        self.assertEqual(lay["sentinels_verified"], 14)

        rb = rehearse.rehearse_rollback_cascade(
            REPO_ROOT,
            self.base_build["rootfs_dir"],
            self.work / "rb",
            self.empty_home,
        )
        self.assertEqual(
            rb["sequence"],
            [(1, "main"), (2, "main"), (3, "main"), (4, "golden"), (5, "golden"), (6, "golden"), (7, "rescue")],
        )
        self.assertTrue(rb["provenance_rolled_back"])

    def test_must_fail_tampered_artifact_hash(self):
        out_bad = self._copy_base_out("out-tamper")
        with (out_bad / "flip-boot.img").open("r+b") as fh:
            fh.seek(4096)
            orig = fh.read(1)
            fh.seek(4096)
            fh.write(bytes([orig[0] ^ 0xFF]))
        with self.assertRaisesRegex(rehearse.RehearsalError, "SHA-256 mismatch"):
            rehearse.verify_release_manifest(out_bad, self.empty_home)

        cli = subprocess.run(
            [sys.executable, "-I", "-B", str(REHEARSE_PY), "verify-manifest", "--out-dir", str(out_bad)],
            capture_output=True,
            text=True,
            env=rehearse._clean_env(self.empty_home),
            check=False,
        )
        self.assertEqual(cli.returncode, 1)
        self.assertIn("FAIL  verify-manifest", cli.stdout)

    def test_must_fail_raw_unfootered_boot_image_or_missing_avbf(self):
        out_leaked = self._copy_base_out("out-raw-leak")
        (out_leaked / "flip-boot.raw.img").write_bytes(b"ANDROID!" + (b"\x00" * 4096))
        with self.assertRaisesRegex(rehearse.RehearsalError, "raw un-footered"):
            rehearse.verify_release_manifest(out_leaked, self.empty_home)

        out_nofoot = self._copy_base_out("out-nofoot")
        with (out_nofoot / "flip-boot.img").open("r+b") as fh:
            fh.seek(-64, os.SEEK_END)
            fh.write(b"\x00" * 64)
        # Recompute SHA256SUMS/manifest so check reaches AVBf parser
        new_sha = rehearse._sha256_file(out_nofoot / "flip-boot.img")
        man = json.loads((out_nofoot / "release-manifest.json").read_text())
        for art in man["artifacts"]:
            if art["name"] == "flip-boot.img":
                art["sha256"] = new_sha
        (out_nofoot / "release-manifest.json").write_text(json.dumps(man, indent=2, sort_keys=True) + "\n")
        sums = (out_nofoot / "SHA256SUMS").read_text()
        (out_nofoot / "SHA256SUMS").write_text(
            "\n".join(
                f"{new_sha}  flip-boot.img" if ln.endswith("  flip-boot.img") else ln
                for ln in sums.splitlines()
            ) + "\n"
        )
        with self.assertRaisesRegex(rehearse.RehearsalError, "missing AVBf footer"):
            rehearse.verify_release_manifest(out_nofoot, self.empty_home)

    def test_must_fail_swapped_boot_and_rescue_flavours(self):
        out_swap = self._copy_base_out("out-swap")
        shutil.copyfile(self.base_out / "flip-rescue.img", out_swap / "flip-boot.img")
        shutil.copyfile(self.base_out / "flip-boot.img", out_swap / "flip-rescue.img")
        man = json.loads((out_swap / "release-manifest.json").read_text())
        sha_lines = []
        for art in man["artifacts"]:
            s = rehearse._sha256_file(out_swap / art["name"])
            art["sha256"] = s
            sha_lines.append(f"{s}  {art['name']}\n")
        (out_swap / "release-manifest.json").write_text(json.dumps(man, indent=2, sort_keys=True) + "\n")
        (out_swap / "SHA256SUMS").write_text("".join(sha_lines))
        with self.assertRaisesRegex(rehearse.RehearsalError, "rollback_index|FLAVOUR=boot"):
            rehearse.verify_release_manifest(out_swap, self.empty_home)

    def test_must_fail_oversized_kernel_violates_boot_room_floor(self):
        out_bigk = self.work / "out-bigk"
        # 16 MiB kernel leaves (24 - ~17.7) / 24 = ~26% free < 40% MIN_BOOT_FREE_RATIO
        rehearse.build_rehearsal_images(
            repo_root=REPO_ROOT,
            work_dir=self.work / "work-bigk",
            out_dir=out_bigk,
            access_mode="none",
            arm_bins=self.arm_bins,
            kernel_bytes=16 * 1024 * 1024,
        )
        with self.assertRaisesRegex(rehearse.RehearsalError, "free partition room"):
            rehearse.verify_release_manifest(out_bigk, self.empty_home)

    def test_must_fail_oversized_rootfs_violates_headroom_floor(self):
        out_full = self.work / "out-full"
        # 800 MiB filler inside 1024 MiB ext4 leaves < 20% free blocks (< 25% floor)
        rehearse.build_rehearsal_images(
            repo_root=REPO_ROOT,
            work_dir=self.work / "work-full",
            out_dir=out_full,
            access_mode="none",
            arm_bins=self.arm_bins,
            rootfs_extra_bytes=800 * 1024 * 1024,
        )
        with self.assertRaisesRegex(rehearse.RehearsalError, "free block ratio"):
            rehearse.verify_release_manifest(out_full, self.empty_home)

    def test_must_fail_ext4_incompatible_414_features(self):
        out_feat = self._copy_base_out("out-feat")
        rdir = self.work / "mini-r"
        rdir.mkdir()
        u, s = rehearse._deterministic_uuids("bad-feat", rehearse.DEFAULT_EPOCH)
        rehearse._mkfs_ext4_deterministic(
            source_dir=rdir,
            image_path=out_feat / "rootfs-1g.ext4",
            size_spec="1G",
            label="flip-root",
            uuid_str=u,
            hash_seed=s,
            epoch=rehearse.DEFAULT_EPOCH,
            empty_home=self.empty_home,
            extra_features="metadata_csum_seed",
        )
        new_sha = rehearse._sha256_file(out_feat / "rootfs-1g.ext4")
        man = json.loads((out_feat / "release-manifest.json").read_text())
        for art in man["artifacts"]:
            if art["name"] == "rootfs-1g.ext4":
                art["sha256"] = new_sha
        (out_feat / "release-manifest.json").write_text(json.dumps(man, indent=2, sort_keys=True) + "\n")
        sums = (out_feat / "SHA256SUMS").read_text()
        (out_feat / "SHA256SUMS").write_text(
            "\n".join(
                f"{new_sha}  rootfs-1g.ext4" if ln.endswith("  rootfs-1g.ext4") else ln
                for ln in sums.splitlines()
            ) + "\n"
        )
        with self.assertRaisesRegex(rehearse.RehearsalError, "kernel-4.14-incompatible ext4 features"):
            rehearse.verify_release_manifest(out_feat, self.empty_home)

    def test_must_fail_forbidden_partition_or_android_fallback_in_scripts(self):
        mut_repo = self._export_tracked_repo_subset(self.work / "mut-part-repo")
        s2 = mut_repo / "tools/install-stage2.sh"
        s2.write_text(s2.read_text() + '\n"$F" flash protect1 "$B/rootfs-1g.ext4"\n')
        rep = rehearse.Reporter()
        rehearse.source_audit(mut_repo, rep)
        parsed = {item: (st, det) for st, item, det in rep.lines}
        self.assertEqual(parsed["source-partition-discipline"][0], "FAIL")
        self.assertIn("protect1", parsed["source-partition-discipline"][1])

        mut_brom = self._export_tracked_repo_subset(self.work / "mut-brom-repo")
        bc = mut_brom / "tools/brom-catcher.sh"
        bc.write_text(bc.read_text() + '\n"$MTK" w boot stock/boot.img\n')
        rep2 = rehearse.Reporter()
        rehearse.source_audit(mut_brom, rep2)
        parsed2 = {item: (st, det) for st, item, det in rep2.lines}
        self.assertEqual(parsed2["source-partition-discipline"][0], "FAIL")

    def test_must_fail_credential_leaks_and_devmode_in_release_cache(self):
        # 1. Private key inside staged rootfs
        bad_root = self.work / "bad-rootfs"
        shutil.copytree(self.base_build["rootfs_dir"], bad_root, symlinks=True)
        (bad_root / "etc/leaked.pem").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nsynthetic\n")
        with self.assertRaisesRegex(rehearse.RehearsalError, "private key material"):
            rehearse.verify_staged_rootfs_hygiene(bad_root, "usb-key", self.empty_home)
        (bad_root / "etc/leaked.pem").unlink()

        # 2. Shared SSH host private key inside staged rootfs
        (bad_root / "etc/ssh/ssh_host_ed25519_key").write_text("hostkey\n")
        with self.assertRaisesRegex(rehearse.RehearsalError, "shared SSH host private key"):
            rehearse.verify_staged_rootfs_hygiene(bad_root, "usb-key", self.empty_home)
        (bad_root / "etc/ssh/ssh_host_ed25519_key").unlink()

        # 3. Non-synthetic phone number in tracked script fails source-tracked-closure
        mut_secret = self._export_tracked_repo_subset(self.work / "mut-secret")
        cfg = mut_secret / "build/configure-rootfs.sh"
        cfg.write_text(cfg.read_text() + "\n# leaked +1 212-345-6789\n")
        rep = rehearse.Reporter()
        rehearse.source_audit(mut_secret, rep)
        parsed = {item: st for st, item, _ in rep.lines}
        self.assertEqual(parsed["source-tracked-closure"], "FAIL")

        # 4. /state/devmode left on release cache partition fails rehearse_partition_layout
        with self.assertRaisesRegex(rehearse.RehearsalError, "/state/devmode"):
            rehearse.rehearse_partition_layout(
                self.base_out,
                self.work / "lay-devmode",
                self.empty_home,
                create_devmode=True,
                allow_devmode=False,
            )

    def test_must_fail_avb_rollback_index_below_floor(self):
        out_rb = self._copy_base_out("out-rb-low")
        # Rebuild flip-boot.img against a synthetic stock boot dump with rollback_index=4 (< floor 5)
        low_stock = self.work / "low-boot.img"
        low_stock.write_bytes(
            rehearse._make_synthetic_avb_stock_image("boot", rehearse.BOOT_PART_BYTES, 4, 1600)
        )
        raw_payload_len = rehearse.parse_boot_and_avb(self.base_out / "flip-boot.img")["payload_bytes"]
        raw_boot = self.work / "raw-boot.img"
        with (self.base_out / "flip-boot.img").open("rb") as fh:
            raw_boot.write_bytes(fh.read(raw_payload_len))
        subprocess.run(
            [
                sys.executable, "-I", "-B",
                str(REPO_ROOT / "tools/avb-footer.py"),
                str(raw_boot),
                str(low_stock),
                str(out_rb / "flip-boot.img"),
            ],
            env=rehearse._clean_env(self.empty_home),
            stdout=subprocess.DEVNULL,
            check=True,
        )
        new_sha = rehearse._sha256_file(out_rb / "flip-boot.img")
        man = json.loads((out_rb / "release-manifest.json").read_text())
        for art in man["artifacts"]:
            if art["name"] == "flip-boot.img":
                art["sha256"] = new_sha
        (out_rb / "release-manifest.json").write_text(json.dumps(man, indent=2, sort_keys=True) + "\n")
        sums = (out_rb / "SHA256SUMS").read_text()
        (out_rb / "SHA256SUMS").write_text(
            "\n".join(
                f"{new_sha}  flip-boot.img" if ln.endswith("  flip-boot.img") else ln
                for ln in sums.splitlines()
            ) + "\n"
        )
        with self.assertRaisesRegex(rehearse.RehearsalError, "AVB rollback_index 4 < floor 5"):
            rehearse.verify_release_manifest(out_rb, self.empty_home)

    def test_stage1_1612m_bringup_window_geometry_and_plan_storage_otp_guard(self):
        # Verify super @ 1612 MiB fits the 432 MiB bring-up image (4 MiB spare) and rejects 1024 MiB image (+588 MiB overflow)
        tail_room = rehearse.SUPER_PART_BYTES - (rehearse.STAGE1_LEGACY_SEEK_MIB * 1024 * 1024)
        self.assertEqual(tail_room, 436 * 1024 * 1024)
        self.assertLessEqual(rehearse.STAGE1_LEGACY_OLD_MIB * 1024 * 1024, tail_room)
        self.assertGreater(rehearse.ROOTFS_IMAGE_BYTES, tail_room)

        # Mutating plan-storage.py to remove OTP overlap check must fail source-partition-discipline
        mut_plan = self._export_tracked_repo_subset(self.work / "mut-plan")
        ps = mut_plan / "tools/plan-storage.py"
        ps.write_text(ps.read_text().replace('bounds["userdata"][1] >= parts["otp"]["start"]', "False", 1))
        rep = rehearse.Reporter()
        rehearse.source_audit(mut_plan, rep)
        parsed = {item: st for st, item, _ in rep.lines}
        self.assertEqual(parsed["source-partition-discipline"], "FAIL")

    def test_must_fail_broken_initramfs_rollback_cascade_and_cli_usage(self):
        mut_init = self._export_tracked_repo_subset(self.work / "mut-init")
        ini = mut_init / "build/initramfs/init"
        ini.write_text(ini.read_text().replace("MAX_MAIN=3", "MAX_MAIN=5", 1))
        with self.assertRaisesRegex(rehearse.RehearsalError, "attempt 4: expected golden rollback"):
            rehearse.rehearse_rollback_cascade(mut_init, None, self.work / "rb-bad", self.empty_home)

        bad_cli = subprocess.run(
            [sys.executable, "-I", "-B", str(REHEARSE_PY), "build"],
            capture_output=True,
            text=True,
            env=rehearse._clean_env(self.empty_home),
            check=False,
        )
        self.assertEqual(bad_cli.returncode, 2)


if __name__ == "__main__":
    unittest.main()

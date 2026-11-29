"""Host-only fixture tests for root SSH and password provisioning."""
import base64
import errno
import hashlib
import ipaddress
import os
import runpy
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
CONFIGURE_SCRIPT = ROOT / "build/configure-rootfs.sh"
HELPER_SCRIPT = ROOT / "build/provision-rootfs-access.py"

DEFAULT_PASSWD = (
    "root:x:0:0:root:/root:/bin/bash\n"
    "daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin\n"
    "sshd:x:104:65534::/run/sshd:/usr/sbin/nologin\n"
)

DEFAULT_SHADOW = (
    "root:*:20000:0:99999:7:::\n"
    "daemon:*:20000:0:99999:7:::\n"
    "sshd:!:20000::::::\n"
)

DEFAULT_SSHD_CONFIG = (
    "Include /etc/ssh/sshd_config.d/*.conf\n"
    "#Port 22\n"
    "#PermitRootLogin prohibit-password\n"
    "#PasswordAuthentication yes\n"
    "KbdInteractiveAuthentication no\n"
    "UsePAM yes\n"
    "Subsystem\tsftp\t/usr/lib/openssh/sftp-server\n"
)

SYNTHETIC_CRYPT_HASH = (
    "$6$fixtureonlysalt$0123456789abcdef0123456789abcdef0123456789abcdef"
)


def _ssh_str(data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + data


def _ssh_mpint(val: int) -> bytes:
    length = (val.bit_length() + 8) // 8
    return _ssh_str(val.to_bytes(length, "big"))


def _craft_rsa_pubkey_line(bits: int) -> str:
    modulus = (1 << (bits - 1)) | 1
    blob = _ssh_str(b"ssh-rsa") + _ssh_mpint(65537) + _ssh_mpint(modulus)
    return f"ssh-rsa {base64.b64encode(blob).decode('ascii')} synthetic-rsa-{bits}\n"


def _craft_ecdsa_uncompressed_zero_pubkey(
    curve: str = "nistp256",
    coord_len: int = 32,
    comment: str = "synth-zero-point@example.invalid",
) -> tuple[str, str]:
    key_type = f"ecdsa-sha2-{curve}"
    point = b"\x04" + (b"\x00" * (2 * coord_len))
    blob = (
        _ssh_str(key_type.encode("ascii"))
        + _ssh_str(curve.encode("ascii"))
        + _ssh_str(point)
    )
    b64 = base64.b64encode(blob).decode("ascii")
    return f"{key_type} {b64} {comment}\n", b64


def _find_sshd_binary() -> str | None:
    found = shutil.which("sshd")
    if found:
        return found
    for candidate in ("/usr/sbin/sshd", "/sbin/sshd"):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


def _tree_snapshot(base: Path) -> list[tuple]:
    entries = []
    for dirpath, dirnames, filenames in os.walk(base, followlinks=False):
        dirnames.sort()
        filenames.sort()
        rel_dir = os.path.relpath(dirpath, base)
        dir_st = os.lstat(dirpath)
        entries.append((
            rel_dir,
            "dir",
            stat.S_IMODE(dir_st.st_mode),
            dir_st.st_mtime_ns,
            None,
        ))
        for name in dirnames + filenames:
            full = Path(dirpath) / name
            st = os.lstat(full)
            rel = os.path.relpath(full, base)
            if stat.S_ISLNK(st.st_mode):
                entries.append((
                    rel,
                    "symlink",
                    0,
                    0,
                    os.readlink(full),
                ))
            elif stat.S_ISREG(st.st_mode):
                raw = full.read_bytes()
                entries.append((
                    rel,
                    "file",
                    stat.S_IMODE(st.st_mode),
                    st.st_mtime_ns,
                    (len(raw), hashlib.sha256(raw).hexdigest(), raw),
                ))
    entries.sort(key=lambda item: (item[0], item[1]))
    return entries


class RootfsProvisioningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ssh-keygen"):
            raise RuntimeError("ssh-keygen is required on the host to generate test keys")
        cls.key_tmp = tempfile.TemporaryDirectory(prefix="flip-prov-keys-")
        kdir = Path(cls.key_tmp.name)

        cls.ed_priv = kdir / "id_ed25519"
        cls.ed_pub = kdir / "id_ed25519.pub"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "op1@example.invalid", "-f", str(cls.ed_priv)],
            check=True,
        )

        cls.ecdsa_priv = kdir / "id_ecdsa"
        cls.ecdsa_pub = kdir / "id_ecdsa.pub"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ecdsa", "-b", "256", "-N", "", "-C", "op2@example.invalid", "-f", str(cls.ecdsa_priv)],
            check=True,
        )

        cls.ecdsa521_priv = kdir / "id_ecdsa521"
        cls.ecdsa521_pub = kdir / "id_ecdsa521.pub"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ecdsa", "-b", "521", "-N", "", "-C", "op3 device key", "-f", str(cls.ecdsa521_priv)],
            check=True,
        )

        cls.rsa_priv = kdir / "id_rsa"
        cls.rsa_pub = kdir / "id_rsa.pub"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "rsa", "-b", "2048", "-N", "", "-C", "op4@example.invalid", "-f", str(cls.rsa_priv)],
            check=True,
        )

        cls.old_priv = kdir / "old_ed25519"
        cls.old_pub = kdir / "old_ed25519.pub"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "stale@example.invalid", "-f", str(cls.old_priv)],
            check=True,
        )

        cls.host_key = kdir / "ssh_host_ed25519_key"
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "host@example.invalid", "-f", str(cls.host_key)],
            check=True,
        )
        cls.ssh_keygen_bin = shutil.which("ssh-keygen")
        cls.sshd_bin = _find_sshd_binary()
        cls._sshd_missing_noted = False

    @classmethod
    def tearDownClass(cls):
        cls.key_tmp.cleanup()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="flip-rootfs-prov-")
        self.addCleanup(self.tmp.cleanup)
        self.work = Path(self.tmp.name)
        self.rootfs = self.work / "rootfs"
        self._build_fresh_fixture(self.rootfs)

        self.fake_home = self.work / "fake-home"
        (self.fake_home / ".ssh").mkdir(parents=True)
        shutil.copyfile(self.old_pub, self.fake_home / ".ssh/id_ed25519.pub")

    def _build_fresh_fixture(self, root: Path):
        (root / "etc/ssh/sshd_config.d").mkdir(parents=True)
        (root / "sbin").mkdir(parents=True)
        (root / "root").mkdir(mode=0o700)
        init_bin = root / "sbin/init"
        init_bin.write_text("#!/bin/sh\nexit 0\n")
        init_bin.chmod(0o755)
        (root / "etc/passwd").write_text(DEFAULT_PASSWD)
        (root / "etc/passwd").chmod(0o644)
        (root / "etc/shadow").write_text(DEFAULT_SHADOW)
        (root / "etc/shadow").chmod(0o640)
        (root / "etc/ssh/sshd_config").write_text(DEFAULT_SSHD_CONFIG)
        (root / "etc/ssh/sshd_config").chmod(0o644)

    def _run_helper(self, mode="--apply", target=None, **env_overrides):
        if target is None:
            target = self.rootfs
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.fake_home),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        for key, value in env_overrides.items():
            if value is not None:
                env[key] = str(value)
        return subprocess.run(
            [sys.executable, "-I", str(HELPER_SCRIPT), mode, str(target)],
            capture_output=True,
            text=True,
            env=env,
            cwd=str(self.work),
            timeout=10,
        )

    def _assert_refused_untouched(self, **env_overrides):
        before = _tree_snapshot(self.rootfs)
        res = self._run_helper("--apply", **env_overrides)
        after = _tree_snapshot(self.rootfs)
        self.assertNotEqual(res.returncode, 0, msg=f"unexpected success: {res.stdout} {res.stderr}")
        self.assertTrue(res.stderr.strip(), "expected diagnostic message on stderr")
        self.assertEqual(before, after, "fixture tree changed on refused provisioning input")
        return res

    def _assert_sshd_disallows_password_login(self, sshd_text: str, expect_usb_key_match: bool):
        active = [
            ln.strip()
            for ln in sshd_text.splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        ]
        self.assertNotIn("PasswordAuthentication yes", active)
        self.assertNotIn("KbdInteractiveAuthentication yes", active)
        self.assertNotIn("ChallengeResponseAuthentication yes", active)
        self.assertNotIn("PermitEmptyPasswords yes", active)
        self.assertNotIn("PermitRootLogin yes", active)
        self.assertIn("PermitRootLogin no", active)
        self.assertIn("PasswordAuthentication no", active)
        self.assertIn("KbdInteractiveAuthentication no", active)
        self.assertIn("PermitEmptyPasswords no", active)
        if expect_usb_key_match:
            self.assertIn("Match Address 172.16.42.0/24 LocalAddress 172.16.42.1", active)
            self.assertIn("PermitRootLogin prohibit-password", active)
            self.assertIn("PubkeyAuthentication yes", active)
        else:
            self.assertFalse(
                any(ln.lower().startswith("match ") for ln in active),
                f"unexpected Match block in opt-out sshd_config: {active}",
            )

    def test_valid_single_key_provisions_keys_locks_root_and_hardens_sshd(self):
        no_nl = self.work / "single-no-nl.pub"
        no_nl.write_text(self.ed_pub.read_text().rstrip("\n"))

        before_check = _tree_snapshot(self.rootfs)
        chk = self._run_helper("--check", FLIP_ROOT_AUTHORIZED_KEYS=no_nl)
        self.assertEqual(chk.returncode, 0, chk.stderr)
        self.assertEqual(before_check, _tree_snapshot(self.rootfs))

        res = self._run_helper("--apply", FLIP_ROOT_AUTHORIZED_KEYS=no_nl)
        self.assertEqual(res.returncode, 0, res.stderr)

        ssh_dir = self.rootfs / "root/.ssh"
        auth = ssh_dir / "authorized_keys"
        self.assertEqual(stat.S_IMODE(ssh_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(auth.stat().st_mode), 0o600)
        self.assertEqual(auth.read_text(), self.ed_pub.read_text())

        shadow_lines = (self.rootfs / "etc/shadow").read_text().splitlines()
        root_shadow = [ln for ln in shadow_lines if ln.startswith("root:")]
        self.assertEqual(len(root_shadow), 1)
        self.assertEqual(root_shadow[0].split(":")[1], "!")

        self._assert_sshd_disallows_password_login(
            (self.rootfs / "etc/ssh/sshd_config").read_text(),
            expect_usb_key_match=True,
        )

    def test_valid_multiple_keys_with_comments_and_blank_lines(self):
        multi = self.work / "multi.pub"
        multi.write_text(
            "# Operator keys\n\n"
            + self.ed_pub.read_text()
            + "   # Secondary keys\n"
            + self.ecdsa_pub.read_text()
            + "\n"
            + self.ecdsa521_pub.read_text()
            + self.rsa_pub.read_text()
        )
        res = self._run_helper("--apply", FLIP_ROOT_AUTHORIZED_KEYS=multi)
        self.assertEqual(res.returncode, 0, res.stderr)

        expected = (
            self.ed_pub.read_text()
            + self.ecdsa_pub.read_text()
            + self.ecdsa521_pub.read_text()
            + self.rsa_pub.read_text()
        )
        auth = self.rootfs / "root/.ssh/authorized_keys"
        self.assertEqual(auth.read_text(), expected)
        self.assertEqual(stat.S_IMODE(auth.stat().st_mode), 0o600)

    def test_missing_variable_never_falls_back_to_home_ssh(self):
        self.assertTrue((self.fake_home / ".ssh/id_ed25519.pub").is_file())
        self._assert_refused_untouched()
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS="")
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS="   ")
        self._assert_refused_untouched(FLIP_NO_REMOTE_ACCESS="0")
        self._assert_refused_untouched(FLIP_NO_REMOTE_ACCESS="yes")
        self._assert_refused_untouched(
            FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub,
            FLIP_NO_REMOTE_ACCESS="1",
        )
        self.assertFalse((self.rootfs / "root/.ssh/authorized_keys").exists())

    def test_missing_file_is_refused(self):
        self._assert_refused_untouched(
            FLIP_ROOT_AUTHORIZED_KEYS=self.work / "does-not-exist.pub"
        )

    def test_empty_and_comment_only_files_are_refused(self):
        empty = self.work / "empty.pub"
        empty.write_bytes(b"")
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=empty)

        comments = self.work / "comments-only.pub"
        comments.write_text("# comment 1\n   \n\t# comment 2\n")
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=comments)

    def test_directory_and_fifo_inputs_are_refused(self):
        key_dir = self.work / "keys.d"
        key_dir.mkdir()
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=key_dir)

        fifo = self.work / "keys.fifo"
        os.mkfifo(fifo)
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=fifo)

    def test_symlinks_are_refused_for_key_file_parent_and_target_tree(self):
        key_link = self.work / "linked.pub"
        key_link.symlink_to(self.ed_pub)
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=key_link)

        real_dir = self.work / "real-keys"
        real_dir.mkdir()
        copied = real_dir / "op.pub"
        shutil.copyfile(self.ed_pub, copied)
        dir_link = self.work / "link-keys"
        dir_link.symlink_to(real_dir)
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=dir_link / "op.pub")
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS="link-keys/op.pub")

        inside = self.rootfs / "etc/inside.pub"
        shutil.copyfile(self.ed_pub, inside)
        res = self._run_helper("--apply", FLIP_ROOT_AUTHORIZED_KEYS=inside)
        self.assertNotEqual(res.returncode, 0)
        inside.unlink()

        outside_victim = self.work / "outside-target"
        outside_victim.write_text("do-not-overwrite\n")
        (self.rootfs / "root/.ssh").mkdir(mode=0o700)
        (self.rootfs / "root/.ssh/authorized_keys").symlink_to(outside_victim)
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub)
        self.assertEqual(outside_victim.read_text(), "do-not-overwrite\n")

    @unittest.skipIf(os.geteuid() == 0, "DAC 0000 readability check requires non-root execution")
    def test_unreadable_key_file_is_refused(self):
        unreadable = self.work / "unreadable.pub"
        shutil.copyfile(self.ed_pub, unreadable)
        unreadable.chmod(0o000)
        self.addCleanup(lambda: unreadable.chmod(0o600))
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=unreadable)

    def test_private_key_is_refused_loudly_without_echoing_contents(self):
        priv_lines = [
            ln.strip()
            for ln in self.ed_priv.read_text().splitlines()
            if len(ln.strip()) >= 12
        ]
        res = self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=self.ed_priv)
        combined = res.stdout + res.stderr
        self.assertIn("private key", combined.lower())
        for secret_line in priv_lines:
            self.assertNotIn(secret_line, combined)

        mixed = self.work / "mixed-priv.pub"
        mixed.write_text(self.ed_pub.read_text() + self.rsa_priv.read_text())
        res2 = self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=mixed)
        combined2 = res2.stdout + res2.stderr
        self.assertIn("private key", combined2.lower())
        for secret_line in self.rsa_priv.read_text().splitlines():
            if len(secret_line.strip()) >= 12:
                self.assertNotIn(secret_line.strip(), combined2)

    def test_garbage_and_malformed_public_keys_are_refused_without_echo(self):
        ed_parts = self.ed_pub.read_text().split()
        rsa_parts = self.rsa_pub.read_text().split()
        short_ed_blob = base64.b64encode(
            _ssh_str(b"ssh-ed25519") + _ssh_str(b"\x11" * 31)
        ).decode("ascii")
        trailing_ed_blob = base64.b64encode(
            base64.b64decode(ed_parts[1]) + b"\x99"
        ).decode("ascii")
        dss_blob = base64.b64encode(_ssh_str(b"ssh-dss") + _ssh_str(b"\x22" * 64)).decode("ascii")

        bad_cases = {
            "plain-garbage": "not-a-public-key SYNTHETIC_CANARY_ONE\n",
            "valid-then-garbage": self.ed_pub.read_text() + "second-line-garbage SYNTHETIC_CANARY_TWO\n",
            "missing-blob": "ssh-ed25519\n",
            "bad-base64": "ssh-ed25519 !!!notbase64!!! comment\n",
            "dss-rejected": f"ssh-dss {dss_blob} legacy@example.invalid\n",
            "weak-rsa-1024": _craft_rsa_pubkey_line(1024),
            "header-blob-mismatch": f"ssh-ed25519 {rsa_parts[1]} mismatch@example.invalid\n",
            "wrong-ed25519-len": f"ssh-ed25519 {short_ed_blob} badlen@example.invalid\n",
            "trailing-blob-bytes": f"ssh-ed25519 {trailing_ed_blob} trailing@example.invalid\n",
            "options-prefix": f'command="/bin/true" {self.ed_pub.read_text()}',
            "crlf-line": self.ed_pub.read_text().rstrip("\n") + "\r\n",
        }
        for name, content in bad_cases.items():
            with self.subTest(case=name):
                bad_file = self.work / f"bad-{name}.pub"
                bad_file.write_text(content)
                res = self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=bad_file)
                combined = res.stdout + res.stderr
                self.assertNotIn("SYNTHETIC_CANARY_ONE", combined)
                self.assertNotIn("SYNTHETIC_CANARY_TWO", combined)

    def test_oversize_file_is_refused(self):
        base_key = self.ed_pub.read_text().split()[0] + " " + self.ed_pub.read_text().split()[1] + " "
        pad_len = 65536 - len(base_key) - 1
        exact_limit = self.work / "exact-64k.pub"
        exact_limit.write_text(base_key + ("a" * pad_len) + "\n")
        self.assertEqual(exact_limit.stat().st_size, 65536)
        ok_res = self._run_helper("--check", FLIP_ROOT_AUTHORIZED_KEYS=exact_limit)
        self.assertEqual(ok_res.returncode, 0, ok_res.stderr)

        one_over = self.work / "over-64k-by-one.pub"
        one_over.write_text(base_key + ("a" * (pad_len + 1)) + "\n")
        self.assertEqual(one_over.stat().st_size, 65537)
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=one_over)

    def test_sk_hardware_keys_and_target_sshd_dropin_hazards(self):
        sk_blob = base64.b64encode(
            _ssh_str(b"sk-ssh-ed25519@openssh.com")
            + _ssh_str(b"\x42" * 32)
            + _ssh_str(b"ssh:")
        ).decode("ascii")
        sk_good = self.work / "sk-good.pub"
        sk_good.write_text(f"sk-ssh-ed25519@openssh.com {sk_blob} hwkey@example.invalid\n")
        self.assertEqual(
            self._run_helper("--check", FLIP_ROOT_AUTHORIZED_KEYS=sk_good).returncode,
            0,
        )

        sk_bad_blob = base64.b64encode(
            _ssh_str(b"sk-ssh-ed25519@openssh.com")
            + _ssh_str(b"\x42" * 32)
            + _ssh_str(b"")
        ).decode("ascii")
        sk_bad = self.work / "sk-bad.pub"
        sk_bad.write_text(f"sk-ssh-ed25519@openssh.com {sk_bad_blob} hwkey@example.invalid\n")
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=sk_bad)

        dropin = self.rootfs / "etc/ssh/sshd_config.d/50-bad.conf"
        dropin.write_text("PasswordAuthentication yes\n")
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub)
        dropin.unlink()

        orig_sshd = (self.rootfs / "etc/ssh/sshd_config").read_text()
        (self.rootfs / "etc/ssh/sshd_config").write_text(
            orig_sshd + "\nMatch User daemon\n\tX11Forwarding no\n"
        )
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub)

    def test_nul_byte_is_refused(self):
        nul_file = self.work / "with-nul.pub"
        nul_file.write_bytes(self.ed_pub.read_bytes().rstrip(b"\n") + b" c\x00mment\n")
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=nul_file)

    def test_opt_out_removes_keys_locks_password_and_disables_root_ssh(self):
        ssh_dir = self.rootfs / "root/.ssh"
        ssh_dir.mkdir(mode=0o755)
        (ssh_dir / "authorized_keys").write_text(self.old_pub.read_text())
        (ssh_dir / "authorized_keys2").write_text(self.old_pub.read_text())
        (self.rootfs / "etc/shadow").write_text(
            f"root:{SYNTHETIC_CRYPT_HASH}:20000:0:99999:7:::\n"
            "daemon:*:20000:0:99999:7:::\n"
        )

        res = self._run_helper("--apply", FLIP_NO_REMOTE_ACCESS="1")
        self.assertEqual(res.returncode, 0, res.stderr)

        self.assertFalse((ssh_dir / "authorized_keys").exists())
        self.assertFalse((ssh_dir / "authorized_keys2").exists())
        self.assertEqual(stat.S_IMODE(ssh_dir.stat().st_mode), 0o700)

        shadow_text = (self.rootfs / "etc/shadow").read_text()
        self.assertNotIn(SYNTHETIC_CRYPT_HASH, shadow_text)
        self.assertIn("root:!:20000:0:99999:7:::", shadow_text)

        self._assert_sshd_disallows_password_login(
            (self.rootfs / "etc/ssh/sshd_config").read_text(),
            expect_usb_key_match=False,
        )

    def test_existing_image_replaces_keys_scrubs_hashes_fixes_modes_and_is_idempotent(self):
        (self.rootfs / "root").chmod(0o777)
        ssh_dir = self.rootfs / "root/.ssh"
        ssh_dir.mkdir(mode=0o755)
        auth = ssh_dir / "authorized_keys"
        auth.write_text(self.old_pub.read_text())
        auth.chmod(0o644)
        auth2 = ssh_dir / "authorized_keys2"
        auth2.write_text(self.old_pub.read_text())

        (self.rootfs / "etc/passwd").write_text(
            "root::0:0:root:/root:/bin/bash\n"
            "daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin\n"
        )
        (self.rootfs / "etc/shadow").write_text(
            f"root:{SYNTHETIC_CRYPT_HASH}:20001:0:99999:7:::\n"
            "daemon:*:20000:0:99999:7:::\n"
        )
        (self.rootfs / "etc/shadow").chmod(0o644)
        (self.rootfs / "etc/shadow-").write_text(
            f"root:{SYNTHETIC_CRYPT_HASH}:19999:0:99999:7:::\n"
        )
        (self.rootfs / "etc/shadow-").chmod(0o644)
        (self.rootfs / "etc/security").mkdir(parents=True)
        (self.rootfs / "etc/security/opasswd").write_text(
            f"root:0:1:{SYNTHETIC_CRYPT_HASH}\n"
            "other:1000:1:$6$keep$keep\n"
        )
        (self.rootfs / "etc/ssh/sshd_config").write_text(
            DEFAULT_SSHD_CONFIG
            + "ListenAddress 0.0.0.0\n"
            + "PermitRootLogin yes\n"
            + "PasswordAuthentication yes\n"
            + "# flip2-ssh-begin\n"
            + "PasswordAuthentication no\n"
            + "Match Address 172.16.42.0/24\n"
            + "\tPermitRootLogin yes\n"
            + "\tPasswordAuthentication yes\n"
            + "# flip2-ssh-end\n"
        )

        res = self._run_helper("--apply", FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub)
        self.assertEqual(res.returncode, 0, res.stderr)

        self.assertEqual(auth.read_text(), self.ed_pub.read_text())
        self.assertNotIn("stale@example.invalid", auth.read_text())
        self.assertFalse(auth2.exists())
        self.assertEqual(stat.S_IMODE((self.rootfs / "root").stat().st_mode) & 0o022, 0)
        self.assertEqual(stat.S_IMODE(ssh_dir.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(auth.stat().st_mode), 0o600)

        passwd_text = (self.rootfs / "etc/passwd").read_text()
        self.assertIn("root:x:0:0:root:/root:/bin/bash\n", passwd_text)

        for shadow_name in ("etc/shadow", "etc/shadow-"):
            s_path = self.rootfs / shadow_name
            s_text = s_path.read_text()
            self.assertNotIn(SYNTHETIC_CRYPT_HASH, s_text)
            self.assertTrue(s_text.startswith("root:!:"))
            self.assertEqual(stat.S_IMODE(s_path.stat().st_mode) & 0o137, 0)

        opasswd_text = (self.rootfs / "etc/security/opasswd").read_text()
        self.assertNotIn(SYNTHETIC_CRYPT_HASH, opasswd_text)
        self.assertEqual(opasswd_text, "other:1000:1:$6$keep$keep\n")
        self.assertEqual(
            stat.S_IMODE((self.rootfs / "etc/security/opasswd").stat().st_mode),
            0o600,
        )

        sshd_after_first = (self.rootfs / "etc/ssh/sshd_config").read_text()
        self._assert_sshd_disallows_password_login(sshd_after_first, expect_usb_key_match=True)
        self.assertNotIn("ListenAddress", sshd_after_first)

        res2 = self._run_helper("--apply", FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub)
        self.assertEqual(res2.returncode, 0, res2.stderr)
        self.assertEqual((self.rootfs / "etc/ssh/sshd_config").read_text(), sshd_after_first)
        self.assertEqual(auth.read_text(), self.ed_pub.read_text())

    def test_configure_rootfs_script_validates_early_and_contains_no_static_credentials(self):
        syntax = subprocess.run(["bash", "-n", str(CONFIGURE_SCRIPT)], capture_output=True, text=True)
        self.assertEqual(syntax.returncode, 0, syntax.stderr)

        script = CONFIGURE_SCRIPT.read_text()
        self.assertNotIn("chpasswd", script)
        self.assertNotIn("/home/", script)
        self.assertNotIn("id_*.pub", script)
        self.assertNotIn("PasswordAuthentication yes", script)

        lines = [
            ln.strip()
            for ln in script.splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        ]
        check_line = 'python3 "$HERE/provision-rootfs-access.py" --check "$R"'
        apply_line = 'python3 "$HERE/provision-rootfs-access.py" --apply "$R"'
        self.assertIn(check_line, lines)
        self.assertIn(apply_line, lines)

        check_idx = lines.index(check_line)
        apply_idx = lines.index(apply_line)
        self.assertLess(check_idx, apply_idx)

        mutating_prefixes = ("chroot ", "install ", "cp ", "sed ", "cat ", "echo ", "ln ", "mkdir ", "rm ", "chmod ", "touch ", "make ")
        first_mutation_idx = next(
            i for i, ln in enumerate(lines)
            if ln.startswith(mutating_prefixes) or '> "$R/' in ln or '>> "$R/' in ln
        )
        self.assertLess(
            check_idx,
            first_mutation_idx,
            "provisioning validation must run before any command that modifies $R",
        )

    def _evaluate_sshd_policy_for_connection(
        self,
        rootfs_dir: Path,
        *,
        user: str = "root",
        host: str,
        addr: str,
        laddr: str,
        lport: int = 22,
    ) -> dict[str, str]:
        sshd_cfg_path = rootfs_dir / "etc/ssh/sshd_config"
        orig_bytes = sshd_cfg_path.read_bytes()
        orig_text = orig_bytes.decode("utf-8")

        if self.sshd_bin is not None:
            with tempfile.TemporaryDirectory(prefix="flip-sshd-eval-") as eval_tmp:
                os.chmod(eval_tmp, 0o700)
                eval_dir = Path(eval_tmp)
                src_dropin = rootfs_dir / "etc/ssh/sshd_config.d"
                dst_dropin = eval_dir / "sshd_config.d"
                if src_dropin.is_dir():
                    shutil.copytree(src_dropin, dst_dropin)
                else:
                    dst_dropin.mkdir(mode=0o700)

                rewritten_lines = [f"HostKey {self.host_key}"]
                for raw_line in orig_text.splitlines():
                    stripped = raw_line.strip()
                    if stripped.lower().startswith("include /etc/ssh/sshd_config.d/"):
                        suffix = stripped.split("/etc/ssh/sshd_config.d/", 1)[1]
                        rewritten_lines.append(f"Include {dst_dropin}/{suffix}")
                    else:
                        rewritten_lines.append(raw_line)

                temp_cfg = eval_dir / "sshd_config"
                temp_cfg.write_text("\n".join(rewritten_lines) + "\n")
                temp_cfg.chmod(0o600)

                conn_spec = (
                    f"user={user},host={host},addr={addr},laddr={laddr},lport={lport}"
                )
                proc = subprocess.run(
                    [self.sshd_bin, "-T", "-f", str(temp_cfg), "-C", conn_spec],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    env={
                        "PATH": os.environ.get("PATH", "/usr/sbin:/sbin:/usr/bin:/bin"),
                        "LC_ALL": "C",
                    },
                    timeout=5,
                )
                self.assertEqual(
                    proc.returncode,
                    0,
                    msg=f"sshd -T failed for {conn_spec}: {proc.stderr}",
                )
                self.assertEqual(proc.stderr, "", msg=f"unexpected sshd -T stderr: {proc.stderr}")

            self.assertEqual(sshd_cfg_path.read_bytes(), orig_bytes)
            self.assertNotIn(str(self.host_key), sshd_cfg_path.read_text())

            parsed: dict[str, str] = {}
            for line in proc.stdout.splitlines():
                key, sep, val = line.partition(" ")
                if sep and key not in parsed:
                    parsed[key] = val
            return parsed

        if not RootfsProvisioningTests._sshd_missing_noted:
            sys.stderr.write(
                "NOTE: sshd binary not installed on host; evaluating produced sshd_config with fallback parser\n"
            )
            RootfsProvisioningTests._sshd_missing_noted = True

        effective: dict[str, str] = {
            "pubkeyauthentication": "yes",
            "hostbasedauthentication": "no",
            "gssapiauthentication": "no",
            "kerberosauthentication": "no",
        }
        in_match = False
        match_applies = False
        for raw_line in orig_text.splitlines():
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            tokens = stripped.split()
            kw = tokens[0].lower()
            if kw == "match":
                in_match = True
                peer_ip = ipaddress.ip_address(addr)
                local_ip = ipaddress.ip_address(laddr)
                match_applies = (
                    tokens == ["Match", "Address", "172.16.42.0/24", "LocalAddress", "172.16.42.1"]
                    and peer_ip in ipaddress.ip_network("172.16.42.0/24")
                    and local_ip == ipaddress.ip_address("172.16.42.1")
                )
                continue
            if not in_match:
                if kw not in effective:
                    effective[kw] = " ".join(tokens[1:])
            elif match_applies:
                effective[kw] = " ".join(tokens[1:])
        self.assertEqual(sshd_cfg_path.read_bytes(), orig_bytes)
        return effective

    def test_invalid_ecdsa_curve_points_rejected_per_record_before_write(self):
        p256_zero_line, p256_zero_b64 = _craft_ecdsa_uncompressed_zero_pubkey(
            "nistp256", 32, "CANARY_ZERO_P256"
        )
        one_line_probe = self.work / "probe-zero-p256.pub"
        one_line_probe.write_text(p256_zero_line)
        probe = subprocess.run(
            [self.ssh_keygen_bin, "-l", "-f", str(one_line_probe)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LC_ALL": "C"},
            timeout=5,
        )
        self.assertNotEqual(
            probe.returncode,
            0,
            "host ssh-keygen -l -f must reject synthetic all-zero P-256 point",
        )

        before_chk = _tree_snapshot(self.rootfs)
        chk_res = self._run_helper("--check", FLIP_ROOT_AUTHORIZED_KEYS=one_line_probe)
        self.assertNotEqual(chk_res.returncode, 0)
        self.assertEqual(before_chk, _tree_snapshot(self.rootfs))
        self.assertIn("FLIP_ROOT_AUTHORIZED_KEYS:1:", chk_res.stderr)
        self.assertNotIn(p256_zero_b64, chk_res.stdout + chk_res.stderr)
        self.assertNotIn("CANARY_ZERO_P256", chk_res.stdout + chk_res.stderr)

        apply_res = self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=one_line_probe)
        self.assertIn("FLIP_ROOT_AUTHORIZED_KEYS:1:", apply_res.stderr)
        self.assertNotIn(p256_zero_b64, apply_res.stdout + apply_res.stderr)
        self.assertNotIn("CANARY_ZERO_P256", apply_res.stdout + apply_res.stderr)

        # Multi-record file: record 1 (line 2) is valid, record 2 (line 4) has the all-zero P-256 point.
        # Whole-file `ssh-keygen -l -f` exits 0 here because record 1 succeeds; per-record validation must reject.
        multi_bad = self.work / "valid-then-zero-p256.pub"
        multi_bad.write_text(
            "# primary operator key\n"
            + self.ed_pub.read_text()
            + "\n"
            + p256_zero_line
        )
        res_multi = self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=multi_bad)
        self.assertIn("FLIP_ROOT_AUTHORIZED_KEYS:4:", res_multi.stderr)
        self.assertNotIn(p256_zero_b64, res_multi.stdout + res_multi.stderr)
        self.assertNotIn("CANARY_ZERO_P256", res_multi.stdout + res_multi.stderr)
        self.assertNotIn(self.ed_pub.read_text().split()[1], res_multi.stdout + res_multi.stderr)

        p384_zero_line, p384_zero_b64 = _craft_ecdsa_uncompressed_zero_pubkey(
            "nistp384", 48, "CANARY_ZERO_P384"
        )
        p521_zero_line, p521_zero_b64 = _craft_ecdsa_uncompressed_zero_pubkey(
            "nistp521", 66, "CANARY_ZERO_P521"
        )
        offcurve_p256_blob = (
            _ssh_str(b"ecdsa-sha2-nistp256")
            + _ssh_str(b"nistp256")
            + _ssh_str(b"\x04" + (b"\x00" * 31 + b"\x01") * 2)
        )
        offcurve_p256_b64 = base64.b64encode(offcurve_p256_blob).decode("ascii")
        sk_p256_zero_blob = (
            _ssh_str(b"sk-ecdsa-sha2-nistp256@openssh.com")
            + _ssh_str(b"nistp256")
            + _ssh_str(b"\x04" + b"\x00" * 64)
            + _ssh_str(b"ssh:")
        )
        sk_p256_zero_b64 = base64.b64encode(sk_p256_zero_blob).decode("ascii")

        for name, line_text, secret_b64 in (
            ("p384-zero", p384_zero_line, p384_zero_b64),
            ("p521-zero", p521_zero_line, p521_zero_b64),
            (
                "p256-offcurve-one",
                f"ecdsa-sha2-nistp256 {offcurve_p256_b64} CANARY_OFFCURVE\n",
                offcurve_p256_b64,
            ),
            (
                "sk-p256-zero",
                f"sk-ecdsa-sha2-nistp256@openssh.com {sk_p256_zero_b64} CANARY_SK_ZERO\n",
                sk_p256_zero_b64,
            ),
        ):
            with self.subTest(case=name):
                p = self.work / f"{name}.pub"
                p.write_text(line_text)
                r = self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=p)
                self.assertIn("FLIP_ROOT_AUTHORIZED_KEYS:1:", r.stderr)
                self.assertNotIn(secret_b64, r.stdout + r.stderr)
                self.assertNotIn("CANARY_", r.stdout + r.stderr)

    def test_truncated_trailing_and_mismatched_wire_blobs_rejected_before_write(self):
        synth_rsa2048_blob = (
            _ssh_str(b"ssh-rsa")
            + _ssh_mpint(65537)
            + _ssh_mpint((1 << 2047) | 1)
        )
        synth_rsa2048_b64 = base64.b64encode(synth_rsa2048_blob).decode("ascii")

        synth_p256_full = (
            _ssh_str(b"ecdsa-sha2-nistp256")
            + _ssh_str(b"nistp256")
            + _ssh_str(b"\x04" + b"\x11" * 64)
        )
        truncated_p256_b64 = base64.b64encode(synth_p256_full[:-7]).decode("ascii")
        truncated_len_b64 = base64.b64encode(b"\x00\x00").decode("ascii")
        truncated_ed_b64 = base64.b64encode(_ssh_str(b"ssh-ed25519")).decode("ascii")

        valid_ed_blob = base64.b64decode(self.ed_pub.read_text().split()[1])
        trailing_ed_b64 = base64.b64encode(valid_ed_blob + b"EXTRA_WIRE_BYTES").decode("ascii")
        trailing_rsa_b64 = base64.b64encode(synth_rsa2048_blob + b"\x00").decode("ascii")

        cases = (
            (
                "truncated-ecdsa-point-field",
                f"ecdsa-sha2-nistp256 {truncated_p256_b64} CANARY_TRUNC_EC\n",
                truncated_p256_b64,
            ),
            (
                "truncated-ssh-string-header",
                f"ssh-ed25519 {truncated_len_b64} CANARY_TRUNC_HDR\n",
                truncated_len_b64,
            ),
            (
                "truncated-ed25519-missing-pk",
                f"ssh-ed25519 {truncated_ed_b64} CANARY_TRUNC_ED\n",
                truncated_ed_b64,
            ),
            (
                "trailing-garbage-ed25519",
                f"ssh-ed25519 {trailing_ed_b64} CANARY_TRAIL_ED\n",
                trailing_ed_b64,
            ),
            (
                "trailing-garbage-rsa",
                f"ssh-rsa {trailing_rsa_b64} CANARY_TRAIL_RSA\n",
                trailing_rsa_b64,
            ),
            (
                "ed25519-header-with-synth-rsa-body",
                f"ssh-ed25519 {synth_rsa2048_b64} CANARY_MISMATCH_SYNTH\n",
                synth_rsa2048_b64,
            ),
            (
                "ed25519-header-with-generated-rsa-body",
                f"ssh-ed25519 {self.rsa_pub.read_text().split()[1]} CANARY_MISMATCH_GEN\n",
                self.rsa_pub.read_text().split()[1],
            ),
        )
        for name, content, blob_b64 in cases:
            with self.subTest(case=name):
                bad_path = self.work / f"wire-{name}.pub"
                bad_path.write_text(content)

                before = _tree_snapshot(self.rootfs)
                chk = self._run_helper("--check", FLIP_ROOT_AUTHORIZED_KEYS=bad_path)
                self.assertNotEqual(chk.returncode, 0)
                self.assertEqual(before, _tree_snapshot(self.rootfs))

                res = self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=bad_path)
                combined = res.stdout + res.stderr
                self.assertIn("FLIP_ROOT_AUTHORIZED_KEYS:1:", res.stderr)
                self.assertNotIn(blob_b64, combined)
                self.assertNotIn("CANARY_", combined)

    def test_ssh_keygen_missing_failure_modes_per_record_isolation_and_temp_cleanup(self):
        empty_bin = self.work / "empty-bin"
        empty_bin.mkdir()
        missing_res = self._assert_refused_untouched(
            FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub,
            PATH=str(empty_bin),
        )
        self.assertIn("ssh-keygen", missing_res.stderr)

        # Verify per-record mode-0600 file in mode-0700 private dir, exact argv, LC_ALL=C, and cleanup.
        audit_bin = self.work / "audit-bin"
        audit_bin.mkdir()
        audit_log = self.work / "audit-calls.txt"
        wrapper = audit_bin / "ssh-keygen"
        wrapper.write_text(
            f"#!{sys.executable}\n"
            "import os, stat, subprocess, sys\n"
            "args = sys.argv[1:]\n"
            "if len(args) != 3 or args[0] != '-l' or args[1] != '-f':\n"
            "    sys.exit(91)\n"
            "if os.environ.get('LC_ALL') != 'C':\n"
            "    sys.exit(92)\n"
            "target = args[2]\n"
            "fst = os.lstat(target)\n"
            "dst = os.lstat(os.path.dirname(target))\n"
            "if not stat.S_ISREG(fst.st_mode) or stat.S_IMODE(fst.st_mode) != 0o600:\n"
            "    sys.exit(93)\n"
            "if not stat.S_ISDIR(dst.st_mode) or stat.S_IMODE(dst.st_mode) != 0o700:\n"
            "    sys.exit(94)\n"
            "data = open(target, 'rb').read()\n"
            "if data.count(b'\\n') != 1:\n"
            "    sys.exit(95)\n"
            f"open({str(audit_log)!r}, 'a').write('ok\\n')\n"
            f"raise SystemExit(subprocess.call([{self.ssh_keygen_bin!r}] + args))\n"
        )
        wrapper.chmod(0o755)

        three_keys = self.work / "three.pub"
        three_keys.write_text(
            "# comment\n"
            + self.ed_pub.read_text()
            + self.ecdsa_pub.read_text()
            + self.rsa_pub.read_text()
        )
        isolated_tmp = self.work / "isolated-tmp"
        isolated_tmp.mkdir(mode=0o700)

        ok_res = self._run_helper(
            "--check",
            FLIP_ROOT_AUTHORIZED_KEYS=three_keys,
            PATH=str(audit_bin),
            TMPDIR=str(isolated_tmp),
        )
        self.assertEqual(ok_res.returncode, 0, ok_res.stderr)
        self.assertEqual(audit_log.read_text().splitlines(), ["ok", "ok", "ok"])
        self.assertEqual(list(isolated_tmp.iterdir()), [])

        # Failing validation also leaves TMPDIR completely empty.
        p256_zero_line, _ = _craft_ecdsa_uncompressed_zero_pubkey()
        bad_tmp_key = self.work / "bad-tmp.pub"
        bad_tmp_key.write_text(p256_zero_line)
        bad_res = self._assert_refused_untouched(
            FLIP_ROOT_AUTHORIZED_KEYS=bad_tmp_key,
            PATH=str(audit_bin),
            TMPDIR=str(isolated_tmp),
        )
        self.assertNotEqual(bad_res.returncode, 0)
        self.assertEqual(list(isolated_tmp.iterdir()), [])

        # Unexpected output (exit 0 with empty stdout, wrong fingerprint, or stderr noise) and timeout.
        for stub_name, body, expect_substr in (
            ("empty-stdout", "import sys\nsys.exit(0)\n", "FLIP_ROOT_AUTHORIZED_KEYS:1:"),
            (
                "wrong-fp",
                "import sys\nsys.stdout.write('256 SHA256:' + 'A'*43 + ' c (ED25519)\\n')\n",
                "FLIP_ROOT_AUTHORIZED_KEYS:1:",
            ),
            (
                "stderr-noise",
                f"import subprocess, sys\nsys.stderr.write('CANARY_STDERR\\n')\nraise SystemExit(subprocess.call([{self.ssh_keygen_bin!r}] + sys.argv[1:]))\n",
                "FLIP_ROOT_AUTHORIZED_KEYS:1:",
            ),
            (
                "timeout",
                "import time\ntime.sleep(4.0)\n",
                "timed out",
            ),
        ):
            with self.subTest(stub=stub_name):
                sbin = self.work / f"stub-{stub_name}"
                sbin.mkdir()
                sscript = sbin / "ssh-keygen"
                sscript.write_text(f"#!{sys.executable}\n{body}")
                sscript.chmod(0o755)
                r = self._assert_refused_untouched(
                    FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub,
                    PATH=str(sbin),
                )
                self.assertIn(expect_substr, r.stderr)
                self.assertNotIn("CANARY_STDERR", r.stdout + r.stderr)

    def test_sshd_effective_root_policy_matrix_usb_only_key_only(self):
        if os.path.exists("/usr/sbin/sshd"):
            self.assertIsNotNone(self.sshd_bin)

        res = self._run_helper("--apply", FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub)
        self.assertEqual(res.returncode, 0, res.stderr)

        usb_cases = (
            ("usb-rndis-default", "172.16.42.2", "172.16.42.2", "172.16.42.1"),
            ("usb-rndis-dhcp-peer", "usbpeer.example.invalid", "172.16.42.254", "172.16.42.1"),
        )
        for label, host, addr, laddr in usb_cases:
            with self.subTest(mode="key-provisioned", case=label):
                eff = self._evaluate_sshd_policy_for_connection(
                    self.rootfs, host=host, addr=addr, laddr=laddr, lport=22
                )
                self.assertIn(
                    eff.get("permitrootlogin"),
                    ("prohibit-password", "without-password"),
                )
                self.assertEqual(eff.get("pubkeyauthentication"), "yes")
                self.assertEqual(eff.get("passwordauthentication"), "no")
                self.assertEqual(eff.get("kbdinteractiveauthentication"), "no")
                self.assertEqual(eff.get("permitemptypasswords"), "no")
                self.assertEqual(eff.get("hostbasedauthentication"), "no")
                self.assertEqual(eff.get("gssapiauthentication"), "no")
                self.assertEqual(eff.get("kerberosauthentication"), "no")

        denied_cases = (
            ("wifi-lan", "192.168.1.50", "192.168.1.50", "192.168.1.10"),
            ("wifi-peer-to-usb-laddr", "192.168.1.50", "192.168.1.50", "172.16.42.1"),
            ("usb-addr-with-wifi-laddr", "172.16.42.2", "172.16.42.2", "192.168.1.10"),
            ("usb-addr-with-non-gadget-usb-laddr", "172.16.42.2", "172.16.42.2", "172.16.42.2"),
            ("adjacent-172-subnet", "172.16.43.2", "172.16.43.2", "172.16.42.1"),
            ("wwan-cgnat", "100.64.0.25", "100.64.0.25", "100.64.0.2"),
            ("ipv4-loopback", "localhost", "127.0.0.1", "127.0.0.1"),
            ("ipv6-link-local", "fe80::2", "fe80::2", "fe80::1"),
            ("ipv6-ula", "fd00::2", "fd00::2", "fd00::1"),
            ("ipv6-doc", "2001:db8::50", "2001:db8::50", "2001:db8::10"),
            ("ipv6-loopback", "localhost", "::1", "::1"),
            ("ipv6-v4mapped-usb", "::ffff:172.16.42.2", "::ffff:172.16.42.2", "::ffff:172.16.42.1"),
        )
        for label, host, addr, laddr in denied_cases:
            with self.subTest(mode="key-provisioned", case=label):
                eff = self._evaluate_sshd_policy_for_connection(
                    self.rootfs, host=host, addr=addr, laddr=laddr, lport=22
                )
                self.assertEqual(eff.get("permitrootlogin"), "no")
                self.assertEqual(eff.get("passwordauthentication"), "no")
                self.assertEqual(eff.get("kbdinteractiveauthentication"), "no")
                self.assertEqual(eff.get("permitemptypasswords"), "no")

        # Under FLIP_NO_REMOTE_ACCESS=1, root SSH login is denied even on USB RNDIS.
        optout_root = self.work / "rootfs-optout"
        self._build_fresh_fixture(optout_root)
        res_opt = self._run_helper("--apply", target=optout_root, FLIP_NO_REMOTE_ACCESS="1")
        self.assertEqual(res_opt.returncode, 0, res_opt.stderr)
        for label, host, addr, laddr in usb_cases + denied_cases[:3] + denied_cases[7:9]:
            with self.subTest(mode="opt-out", case=label):
                eff = self._evaluate_sshd_policy_for_connection(
                    optout_root, host=host, addr=addr, laddr=laddr, lport=22
                )
                self.assertEqual(eff.get("permitrootlogin"), "no")
                self.assertEqual(eff.get("passwordauthentication"), "no")
                self.assertEqual(eff.get("kbdinteractiveauthentication"), "no")
                self.assertEqual(eff.get("permitemptypasswords"), "no")

    def test_sshd_equals_and_quoted_directives_are_stripped_or_refused(self):
        (self.rootfs / "etc/ssh/sshd_config").write_text(
            DEFAULT_SSHD_CONFIG
            + "PermitRootLogin=yes\n"
            + '"PasswordAuthentication" yes\n'
            + "KbdInteractiveAuthentication = yes\n"
            + "PubkeyAuthentication=no\n"
            + "ListenAddress=0.0.0.0\n"
        )
        res = self._run_helper("--apply", FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub)
        self.assertEqual(res.returncode, 0, res.stderr)

        usb_eff = self._evaluate_sshd_policy_for_connection(
            self.rootfs, host="172.16.42.2", addr="172.16.42.2", laddr="172.16.42.1", lport=22
        )
        self.assertIn(usb_eff.get("permitrootlogin"), ("prohibit-password", "without-password"))
        self.assertEqual(usb_eff.get("pubkeyauthentication"), "yes")
        self.assertEqual(usb_eff.get("passwordauthentication"), "no")
        self.assertEqual(usb_eff.get("kbdinteractiveauthentication"), "no")

        wifi_eff = self._evaluate_sshd_policy_for_connection(
            self.rootfs, host="192.168.1.50", addr="192.168.1.50", laddr="192.168.1.10", lport=22
        )
        self.assertEqual(wifi_eff.get("permitrootlogin"), "no")
        self.assertEqual(wifi_eff.get("passwordauthentication"), "no")

        # Drop-in with '=' or quoted auth/Match directive must be refused before write.
        eq_dropin = self.rootfs / "etc/ssh/sshd_config.d/50-eq.conf"
        eq_dropin.write_text("PermitRootLogin=yes\n")
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub)
        eq_dropin.write_text('"Match" All\n')
        self._assert_refused_untouched(FLIP_ROOT_AUTHORIZED_KEYS=self.ed_pub)


    def test_uninspected_include_is_refused_before_write(self):
        ssh = self.rootfs / "etc/ssh"
        unmanaged = ssh / "example.conf"
        unmanaged.write_text("PermitRootLogin yes\n")
        config = ssh / "sshd_config"
        dropin = ssh / "sshd_config.d/00-extra.conf"
        for path, content in (
            (config, DEFAULT_SSHD_CONFIG + "Include /etc/ssh/example.conf\n"),
            (dropin, "Include /etc/ssh/example.conf\n"),
            (dropin, '"Include"=/etc/ssh/example.conf\n'),
        ):
            with self.subTest(path=path.name, content=content):
                config.write_text(DEFAULT_SSHD_CONFIG)
                dropin.unlink(missing_ok=True)
                path.write_text(content)
                self._assert_refused_untouched(FLIP_NO_REMOTE_ACCESS="1")


    def test_packaged_include_spellings_are_normalized(self):
        config = self.rootfs / "etc/ssh/sshd_config"
        config.write_text(DEFAULT_SSHD_CONFIG.replace(
            "Include /etc/ssh/sshd_config.d/*.conf",
            '"Include" = "/etc/ssh/sshd_config.d/*.conf" # packaged drop-ins',
        ))
        result = self._run_helper("--apply", FLIP_NO_REMOTE_ACCESS="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Include /etc/ssh/sshd_config.d/*.conf\n", config.read_text())
        effective = self._evaluate_sshd_policy_for_connection(
            self.rootfs, host="fixture", addr="192.0.2.4", laddr="192.0.2.5", lport=22
        )
        self.assertEqual(effective["permitrootlogin"], "no")

    def test_write_all_handles_short_writes_and_refuses_zero_progress(self):
        write_all = runpy.run_path(str(HELPER_SCRIPT))["_write_all"]
        with patch.object(os, "write", side_effect=[1, 2]) as write:
            write_all(6, b"abc")
            self.assertEqual([bytes(c.args[1]) for c in write.call_args_list], [b"abc", b"bc"])
        with patch.object(os, "write", side_effect=[0, AssertionError("retried without progress")]):
            with self.assertRaises(OSError) as raised:
                write_all(6, b"abc")
        self.assertEqual(raised.exception.errno, errno.EIO)


if __name__ == "__main__":
    unittest.main()

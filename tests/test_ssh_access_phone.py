"""tools/platform/ssh-access/access.sh, the phone side of provision-phone.sh, on a fixture tree holding the
development configuration a pre-provisioning phone kept: apply provisions it with the build's own code
(build/provision-rootfs-access.py); the guard keeps the change only when confirmed and otherwise puts back the old
files byte for byte; every refusal (no key, a configuration that would not let root in with a key, sshd not
reloadable) changes nothing and leaves no stage behind."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
ACCESS = ROOT / "tools/platform/ssh-access/access.sh"
PROVISION = ROOT / "build/provision-rootfs-access.py"
DEV_SSHD = """Include /etc/ssh/sshd_config.d/*.conf
PermitRootLogin no
KbdInteractiveAuthentication no
UsePAM yes
Subsystem\tsftp\t/usr/lib/openssh/sftp-server
# flip2-ssh-begin
PasswordAuthentication no
Match Address 172.16.42.0/24
\tPermitRootLogin yes
\tPasswordAuthentication yes
# flip2-ssh-end
"""
HASH = "$y$j9T$fixturesaltfixture$fixturehashfixturehashfixturehash0"
# sshd -T as the provisioned configuration answers it (OpenSSH prints prohibit-password as without-password), unless the fixture says otherwise ("bad")
SSHD = """#!/bin/sh
[ -e "$FLIP_ROOT/sshd-bad" ] && { echo "permitrootlogin no"; echo "pubkeyauthentication yes"; exit 0; }
grep -q "LocalAddress 172.16.42.1" "$3" && { echo "permitrootlogin without-password"; echo "pubkeyauthentication yes"; exit 0; }
echo "permitrootlogin yes"; echo "pubkeyauthentication yes"
"""
ACCESS_FILES = ("etc/passwd", "etc/shadow", "etc/shadow-", "etc/security/opasswd", "etc/ssh/sshd_config")


@unittest.skipUnless(shutil.which("ssh-keygen") and shutil.which("setsid"), "needs ssh-keygen and setsid")
class AccessOnThePhone(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ssh-access-"); self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.work = base / "work"; self.work.mkdir()               # what tools/flip run copies to the phone
        shutil.copy(ACCESS, self.work); shutil.copy(PROVISION, self.work)
        self.root = base / "phone"
        for directory in ("run", "etc/ssh/sshd_config.d", "etc/security", "root/.ssh"):
            (self.root / directory).mkdir(parents=True)
        self.put("etc/passwd", "root:x:0:0:root:/root:/bin/bash\ndaemon:x:1:1::/usr/sbin:/usr/sbin/nologin\n", 0o644)
        self.put("etc/shadow", f"root:{HASH}:20400:0:99999:7:::\ndaemon:*:20400:0:99999:7:::\n", 0o640)
        self.put("etc/shadow-", f"root:{HASH}:20400:0:99999:7:::\n", 0o640)
        self.put("etc/security/opasswd", "", 0o600)
        self.put("etc/ssh/sshd_config", DEV_SSHD, 0o644)
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "fixture", "-f", str(base / "key")], check=True)
        self.put("root/.ssh/authorized_keys", (base / "key.pub").read_text(), 0o600)
        self.sshd = base / "sshd"; self.sshd.write_text(SSHD); self.sshd.chmod(0o755)
        self.reloads = base / "reloads"
        self.before = self.snapshot()

    def put(self, relative, text, mode):
        path = self.root / relative; path.write_text(text); path.chmod(mode)

    def snapshot(self):
        return {f: ((self.root / f).read_bytes(), (self.root / f).stat().st_mode) for f in ACCESS_FILES}

    def access(self, *args, guard="1", reload=None):
        env = dict(os.environ, FLIP_ROOT=str(self.root), FLIP_SSHD=str(self.sshd), FLIP_ACCESS_GUARD=guard,
                   FLIP_RELOAD=reload or f"echo reload >> {self.reloads}")
        return subprocess.run(["sh", "./access.sh", *args], cwd=self.work, env=env, capture_output=True, text=True, timeout=60)

    def stages(self):
        return sorted(p.name for p in (self.root / "run").glob("flip-access.*") if p.is_dir())

    def wait_for_guard(self):
        for _ in range(100):
            if not self.stages():
                return (self.root / "run/flip-access.last").read_text().strip()
            time.sleep(0.1)
        self.fail("the guard did not finish")

    def test_apply_confirmed_is_the_builds_policy(self):
        done = self.access("apply", guard="20")
        self.assertEqual(done.returncode, 0, done.stderr)
        stage = Path(done.stdout.strip().removeprefix("stage="))
        self.assertTrue(stage.is_dir()); self.assertEqual(stage.stat().st_mode & 0o777, 0o700)
        sshd = (self.root / "etc/ssh/sshd_config").read_text()
        self.assertIn("Match Address 172.16.42.0/24 LocalAddress 172.16.42.1\n\tPermitRootLogin prohibit-password", sshd)
        self.assertNotIn("PermitRootLogin yes", sshd); self.assertNotIn("PasswordAuthentication yes", sshd)
        self.assertTrue((self.root / "etc/shadow").read_text().startswith("root:!"))
        self.assertNotIn(HASH, (self.root / "etc/shadow").read_text() + (self.root / "etc/shadow-").read_text())
        self.assertEqual((self.root / "etc/shadow").stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.reloads.read_text(), "reload\n")
        (stage / "confirmed").touch()
        self.assertEqual(self.wait_for_guard(), "kept")
        self.assertIn("LocalAddress 172.16.42.1", (self.root / "etc/ssh/sshd_config").read_text())
        self.assertFalse(stage.exists())                    # the stage held the old password hash

    def test_unconfirmed_puts_the_old_files_back(self):
        done = self.access("apply", guard="1")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.wait_for_guard(), "restored")
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual(self.reloads.read_text(), "reload\nreload\n")

    def assert_refused(self, done, words):
        self.assertNotEqual(done.returncode, 0); self.assertIn(words, done.stderr)
        self.assertEqual(self.snapshot(), self.before); self.assertEqual(self.stages(), [])
        self.assertFalse(self.reloads.exists())                 # sshd was never told to reload

    def test_no_key_changes_nothing(self):
        (self.root / "root/.ssh/authorized_keys").write_text("")
        self.assert_refused(self.access("apply"), "no authorized key")

    def test_a_config_that_would_lock_root_out_changes_nothing(self):
        (self.root / "sshd-bad").touch()
        self.assert_refused(self.access("apply"), "would not let root in with a key")

    def test_provisioning_refusal_changes_nothing(self):
        self.put("etc/ssh/sshd_config", DEV_SSHD + "Match User nobody\n\tX11Forwarding no\n", 0o644)
        self.before = self.snapshot()
        self.assert_refused(self.access("apply"), "provisioning refused")

    def test_reload_failure_puts_the_old_files_back(self):
        done = self.access("apply", reload="exit 1")
        self.assertNotEqual(done.returncode, 0); self.assertIn("old files are back", done.stderr)
        self.assertEqual(self.snapshot(), self.before); self.assertEqual(self.stages(), [])


if __name__ == "__main__":
    unittest.main()

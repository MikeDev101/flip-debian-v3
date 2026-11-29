"""Root's fixed names in /run: the C, shell and Python helpers (build/tools/flip-run-file.h,
usr/local/lib/flip/flip-run.sh, flip_run.py) never write through a link, FIFO or another user's entry and count only
root's markers; the sites that use them (the dead-man, flip-commit, the ramdisk's stage-2 watchdog); and a lint that
no root script or daemon goes back to a raw write or check of a fixed /run name.

The test's own user stands for root. "Another user's" entry is one whose owner is not the trusted one: the helpers'
test seam (FLIP_RUN_OWNER, FLIP_TEST_RUN_OWNER) names a trusted uid other than the test's, so the test's own files
are someone else's."""
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
OVERLAY = ROOT / "build/rootfs-overlay"
HEADER = ROOT / "build/tools/flip-run-file.h"
SHELL = OVERLAY / "usr/local/lib/flip/flip-run.sh"
sys.path.insert(0, str(OVERLAY / "usr/local/lib/flip"))
import flip_run  # noqa: E402

UID = os.getuid()
OTHER = str(UID + 1)                      # trusted owner that is not the test's own user: its files are "another's"
HARNESS = r'''
#include "flip-run-file.h"
int main(int argc, char **argv)
{
	if (argc == 3 && !strcmp(argv[1], "marker")) { puts(flip_run_marker(argv[2]) ? "1" : "0"); return 0; }
	int fd = flip_run_open(argv[2], O_RDWR | O_APPEND, 0600);
	if (fd < 0) { printf("refused %d\n", errno); return 1; }
	if (write(fd, "ours\n", 5) != 5) return 2;
	struct stat st; fstat(fd, &st);
	printf("open %d %o\n", (int)st.st_uid, (unsigned)(st.st_mode & 07777));
	return 0;
}
'''


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="run-file-"); self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.target = self.dir / "target"; self.target.write_text("precious\n")

    def link(self, name):
        path = self.dir / name; path.symlink_to(self.target); return path

    def fifo(self, name):
        path = self.dir / name; os.mkfifo(path); return path

    def untouched(self):
        self.assertEqual(self.target.read_text(), "precious\n")
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o664 & ~self.umask() | 0o000 or 0o644)

    @staticmethod
    def umask():
        mask = os.umask(0); os.umask(mask); return mask


class CHelper(Fixture):
    @classmethod
    def setUpClass(cls):
        cls.build = tempfile.TemporaryDirectory(prefix="run-file-c-")
        source = Path(cls.build.name) / "harness.c"; source.write_text(HARNESS)
        cls.binary = str(Path(cls.build.name) / "harness")
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-I", str(HEADER.parent),
                        "-DFLIP_RUN_SELF=flip_run_env_owner()", "-DFLIP_RUN_ROOT=flip_run_env_owner()",
                        "-o", cls.binary, str(source)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.build.cleanup()

    def run_c(self, *args, owner=None):
        env = dict(os.environ, **({"FLIP_TEST_RUN_OWNER": owner} if owner else {}))
        return subprocess.run([self.binary, *args], env=env, capture_output=True, text=True, timeout=10)

    def test_new_and_own(self):
        path = self.dir / "lock"
        done = self.run_c("open", str(path)); self.assertEqual(done.stdout, "open %d 600\n" % UID)
        done = self.run_c("open", str(path)); self.assertEqual(done.returncode, 0)            # ours: kept, appended
        self.assertEqual(path.read_text(), "ours\nours\n"); self.assertEqual(done.stderr, "")

    def test_link_fifo_and_anothers_file_are_never_used(self):
        for make in (self.link, self.fifo):
            path = make("lock-" + make.__name__)
            done = self.run_c("open", str(path))
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertTrue(stat.S_ISREG(path.lstat().st_mode)); self.assertEqual(path.read_text(), "ours\n")
            self.assertIn("removed: not this user's regular file", done.stderr)
        self.assertEqual(self.target.read_text(), "precious\n")
        theirs = self.dir / "theirs"; theirs.write_text("theirs\n")
        kept = os.open(theirs, os.O_RDONLY)                                  # their inode, to look at afterwards
        self.addCleanup(os.close, kept)
        done = self.run_c("open", str(theirs), owner=OTHER)                  # its owner is not the trusted one
        self.assertEqual(done.returncode, 0); self.assertIn("removed", done.stderr)   # made anew, exclusively
        self.assertEqual(os.pread(kept, 64, 0), b"theirs\n")                # never written through
        self.assertEqual(theirs.read_text(), "ours\n")

    def test_a_directory_is_refused(self):
        path = self.dir / "dir"; path.mkdir(); (path / "inside").write_text("x")
        done = self.run_c("open", str(path))
        self.assertEqual(done.returncode, 1); self.assertIn("refused", done.stderr)
        self.assertEqual((path / "inside").read_text(), "x")

    def test_marker(self):
        own = self.dir / "own"; own.write_text("")
        self.assertEqual(self.run_c("marker", str(own)).stdout, "1\n")
        self.assertEqual(self.run_c("marker", str(own), owner=OTHER).stdout, "0\n")      # another user's
        self.assertEqual(self.run_c("marker", str(self.link("l"))).stdout, "0\n")         # a link to root's file
        self.assertEqual(self.run_c("marker", str(self.fifo("f"))).stdout, "0\n")
        self.assertEqual(self.run_c("marker", str(self.dir)).stdout, "0\n")
        self.assertEqual(self.run_c("marker", str(self.dir / "absent")).stdout, "0\n")


def shell(script, *args, owner=None):
    env = dict(os.environ, **({"FLIP_RUN_OWNER": owner} if owner else {}))
    return subprocess.run(["sh", "-c", '. "$0"; ' + script, str(SHELL), *args], env=env, capture_output=True,
                          text=True, timeout=10)


class ShellHelper(Fixture):
    def test_marker(self):
        own = self.dir / "own"; own.write_text("x")
        self.assertEqual(shell('run_marker "$1"', str(own)).returncode, 0)
        self.assertEqual(shell('run_marker "$1"', str(self.dir / "empty")).returncode, 1)
        (self.dir / "empty").write_text(""); self.assertEqual(shell('run_marker "$1"', str(self.dir / "empty")).returncode, 0)
        self.assertEqual(shell('run_marker "$1"', str(own), owner=OTHER).returncode, 1)
        self.assertEqual(shell('run_marker "$1"', str(self.link("l"))).returncode, 1)
        self.assertEqual(shell('run_marker "$1"', str(self.fifo("f"))).returncode, 1)
        self.assertEqual(shell('run_marker "$1"', str(self.dir)).returncode, 1)

    def test_write_replaces_never_writes_through(self):
        for make in (self.link, self.fifo):
            path = make("w-" + make.__name__)
            done = shell('printf new | run_write "$1" 0640', str(path))
            self.assertEqual(done.returncode, 0, done.stderr); self.assertIn("replaced", done.stderr)
            self.assertTrue(stat.S_ISREG(path.lstat().st_mode)); self.assertEqual(path.read_text(), "new")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
        self.assertEqual(self.target.read_text(), "precious\n")
        theirs = self.dir / "theirs"; theirs.write_text("theirs\n")
        kept = os.open(theirs, os.O_RDONLY); self.addCleanup(os.close, kept)
        done = shell('printf new | run_write "$1" 0644', str(theirs), owner=OTHER)
        self.assertEqual(done.returncode, 0); self.assertIn("replaced", done.stderr)
        self.assertEqual(os.pread(kept, 64, 0), b"theirs\n"); self.assertEqual(theirs.read_text(), "new")
        own = self.dir / "own"; own.write_text("old")
        done = shell('printf new | run_write "$1" 0644', str(own)); self.assertEqual(done.stderr, "")
        self.assertEqual(own.read_text(), "new")
        directory = self.dir / "d"; directory.mkdir()
        done = shell('printf new | run_write "$1" 0644', str(directory))
        self.assertEqual(done.returncode, 1); self.assertIn("refused: a directory", done.stderr)
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith(".")], [])     # no temporary left

    def test_mark(self):
        own = self.dir / "own"; own.write_text("keep")
        os.utime(own, (1000, 1000))
        self.assertEqual(shell('run_mark "$1"', str(own)).returncode, 0)
        self.assertEqual(own.read_text(), "keep"); self.assertGreater(own.stat().st_mtime, 1000)   # refreshed
        link = self.link("m")
        self.assertEqual(shell('run_mark "$1"', str(link)).returncode, 0)
        self.assertTrue(stat.S_ISREG(link.lstat().st_mode)); self.assertEqual(self.target.read_text(), "precious\n")

    def test_dir(self):
        path = self.dir / "folder"
        self.assertEqual(shell('run_dir "$1" 0750', str(path)).returncode, 0)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o750)
        self.assertEqual(shell('run_dir "$1" 0700 "$(id -u)"', str(path)).returncode, 0)      # given to OWNER
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
        elsewhere = self.dir / "elsewhere"; elsewhere.mkdir(mode=0o755)
        link = self.dir / "dlink"; link.symlink_to(elsewhere)
        done = shell('run_dir "$1" 0700', str(link))
        self.assertEqual(done.returncode, 1); self.assertIn("refused: a link", done.stderr)
        self.assertEqual(stat.S_IMODE(elsewhere.stat().st_mode), 0o755)                         # not followed
        done = shell('run_dir "$1" 0700', str(path), owner=OTHER)                              # another user's
        self.assertEqual(done.returncode, 1); self.assertIn("not a directory of root's", done.stderr)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700)
        self.assertEqual(shell('run_dir "$1" 0700', str(self.target)).returncode, 1)          # a file

    def test_dir_full_mode_drops_an_inherited_setgid(self):
        # a folder made in a setgid parent (/var/lib/flip is 3771) inherits S_ISGID; GNU chmod keeps it under 0700 and
        # drops it under 00700 (flip-android's persist/: 2700 on a new install's first boot)
        parent = self.dir / "store"; parent.mkdir(); os.chmod(parent, 0o3771)
        for name, before in (("made", None), ("there", 0o2700)):
            path = parent / name
            if before is not None: path.mkdir(); os.chmod(path, before)
            done = shell('run_dir "$1" 00700 "$(id -u):$(id -g)"', str(path))
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o700, name)
        kept = parent / "kept"; kept.mkdir(); os.chmod(kept, 0o2700)
        self.assertEqual(shell('run_dir "$1" 0700', str(kept)).returncode, 0)
        self.assertEqual(stat.S_IMODE(kept.stat().st_mode), 0o2700)                             # why the full mode


class PythonHelper(Fixture):
    def setUp(self):
        super().setUp()
        self.env = os.environ.pop("FLIP_RUN_OWNER", None)
        self.addCleanup(self.restore)

    def restore(self):
        os.environ.pop("FLIP_RUN_OWNER", None)
        if self.env is not None:
            os.environ["FLIP_RUN_OWNER"] = self.env

    def test_marker(self):
        own = self.dir / "own"; own.write_text("")
        self.assertTrue(flip_run.marker(own))
        self.assertFalse(flip_run.marker(self.link("l"))); self.assertFalse(flip_run.marker(self.fifo("f")))
        self.assertFalse(flip_run.marker(self.dir)); self.assertFalse(flip_run.marker(self.dir / "absent"))
        os.environ["FLIP_RUN_OWNER"] = OTHER; self.assertFalse(flip_run.marker(own))

    def test_write(self):
        for make in (self.link, self.fifo):
            path = make("p-" + make.__name__)
            flip_run.write(path, "new\n", 0o640)
            self.assertTrue(stat.S_ISREG(path.lstat().st_mode)); self.assertEqual(path.read_text(), "new\n")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
        self.assertEqual(self.target.read_text(), "precious\n")
        theirs = self.dir / "theirs"; theirs.write_text("theirs\n")
        kept = os.open(theirs, os.O_RDONLY); self.addCleanup(os.close, kept)
        os.environ["FLIP_RUN_OWNER"] = OTHER
        flip_run.write(theirs, b"new\n", 0o600)
        self.assertEqual(os.pread(kept, 64, 0), b"theirs\n"); self.assertEqual(theirs.read_text(), "new\n")
        os.environ.pop("FLIP_RUN_OWNER")
        directory = self.dir / "d"; directory.mkdir()
        with self.assertRaises(flip_run.Refused):
            flip_run.write(directory, "x")
        self.assertEqual([p.name for p in self.dir.iterdir() if p.name.startswith(".")], [])

    def test_directory(self):
        path = self.dir / "folder"
        self.assertEqual(flip_run.directory(path, 0o700), path); self.assertTrue(path.is_dir())
        self.assertEqual(flip_run.directory(path, 0o700), path)                                # there: fine
        elsewhere = self.dir / "elsewhere"; elsewhere.mkdir()
        link = self.dir / "dlink"; link.symlink_to(elsewhere)
        with self.assertRaises(flip_run.Refused):
            flip_run.directory(link, 0o700)
        os.environ["FLIP_RUN_OWNER"] = OTHER
        with self.assertRaises(flip_run.Refused):
            flip_run.directory(path, 0o700)


class Deadman(Fixture):
    """flip-deadman counts only root's commit and heartbeat: another user's file or a link is neither."""
    SCRIPT = OVERLAY / "usr/local/sbin/flip-deadman"

    def deadman(self, owner=None):
        run = self.dir / "run"; run.mkdir(exist_ok=True)
        state = self.dir / "state"; (state / "logs").mkdir(parents=True, exist_ok=True)
        (self.dir / "uptime").write_text("0.00 0.00\n")
        reboot = self.dir / "reboot"; reboot.write_text('#!/bin/sh\necho reboot >> "%s"\n' % (self.dir / "reboots"))
        reboot.chmod(0o755)
        env = dict(os.environ, FLIP_DEADMAN_RUN=str(run), FLIP_DEADMAN_STATE=str(state),
                   FLIP_DEADMAN_UPTIME=str(self.dir / "uptime"), FLIP_DEADMAN_KMSG="/dev/null",
                   FLIP_DEADMAN_REBOOT=str(reboot), FLIP_DEADMAN_FORCE_REBOOT=str(reboot), FLIP_DEADMAN_FORCE_DELAY=".01",
                   FLIP_DEADMAN_COMMIT_POLL=".01", FLIP_DEADMAN_HEARTBEAT_POLL=".01", COMMIT_TIMEOUT="0",
                   HEARTBEAT_TIMEOUT="1000", **({"FLIP_RUN_OWNER": owner} if owner else {}))
        proc = subprocess.Popen(["sh", str(self.SCRIPT)], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and proc.poll() is None:
            if "boot committed" in ((state / "logs/deadman.log").read_text() if (state / "logs/deadman.log").exists() else ""):
                break
            time.sleep(.02)
        if proc.poll() is None:
            proc.terminate()
        proc.wait(timeout=5)
        return (state / "logs/deadman.log").read_text()

    def test_only_roots_commit_counts(self):
        run = self.dir / "run"; run.mkdir()
        (run / "flip-committed").symlink_to(self.target)
        self.assertIn("REBOOT: boot not committed", self.deadman())
        (run / "flip-committed").unlink(); (run / "flip-committed").write_text("")
        self.assertIn("REBOOT: boot not committed", self.deadman(owner=OTHER))           # another user's
        self.assertIn("boot committed", self.deadman())                                  # root's
        self.assertEqual(self.target.read_text(), "precious\n")


class Commit(Fixture):
    SCRIPT = OVERLAY / "usr/local/sbin/flip-commit"

    def test_markers_are_roots_never_through_a_link(self):
        run = self.dir / "run"; run.mkdir()
        (run / "flip-heartbeat").symlink_to(self.target); os.mkfifo(run / "flip-committed")
        done = subprocess.run(["sh", str(self.SCRIPT)], env=dict(os.environ, FLIP_COMMIT_RUN=str(run)),
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(done.returncode, 0, done.stderr)
        for name in ("flip-heartbeat", "flip-committed"):
            self.assertTrue(stat.S_ISREG((run / name).lstat().st_mode), name)
        self.assertEqual(self.target.read_text(), "precious\n")
        self.assertEqual(done.stderr.count("replaced"), 2)


class RamdiskWatchdog(Fixture):
    """The stage-2 watchdog (build/initramfs/init) stands down for root's commit or dead-man pid file only."""
    INIT = ROOT / "build/initramfs/init"

    def loop(self, deadline=0):
        text = self.INIT.read_text()
        body = re.search(r"""busybox sh -c "\$FLIP_RUN_SH"'(.*?)' &\n""", text, re.S).group(1)
        body = body.replace("'$BOOT_DEADLINE'", str(deadline)).replace("FLIP_RUN_OWNER=0", "FLIP_RUN_OWNER=%d" % UID)
        return SHELL.read_text() + body

    def watchdog(self, owner=None):
        root = self.dir / "new"; (root / "run/flip-wd").mkdir(parents=True, exist_ok=True); (root / "dev").mkdir(exist_ok=True)
        busybox = root / "run/flip-wd/busybox"
        busybox.write_text('#!/bin/sh\ncase "$1" in reboot) echo reboot >> "%s"; kill $PPID;; sleep|sync) ;; '
                           '*) exec "$@";; esac\n' % (self.dir / "reboots"))
        busybox.chmod(0o755)
        script = self.loop()
        if owner:
            script = script.replace("FLIP_RUN_OWNER=%d" % UID, "FLIP_RUN_OWNER=%s" % owner)
        done = subprocess.run(["sh", "-c", script], cwd=root, capture_output=True, text=True, timeout=10)
        reboots = (self.dir / "reboots").read_text() if (self.dir / "reboots").exists() else ""
        (self.dir / "reboots").unlink(missing_ok=True)
        return done.returncode, reboots

    def test_only_roots_markers_stand_it_down(self):
        run = self.dir / "new/run"; run.mkdir(parents=True)
        (self.dir / "new/run/flip-committed").symlink_to(self.target)
        self.assertEqual(self.watchdog()[1], "reboot\n")                                  # a link: rebooted
        (run / "flip-committed").unlink(); (run / "flip-deadman.pid").write_text("12\n")
        self.assertEqual(self.watchdog(owner=OTHER)[1], "reboot\n")                       # another user's
        self.assertEqual(self.watchdog(), (0, ""))                                       # root's: stood down
        (run / "flip-deadman.pid").unlink(); (run / "flip-committed").write_text("")
        self.assertEqual(self.watchdog(), (0, ""))

    def test_it_stands_down_instead_of_spinning_when_its_busybox_cannot_run(self):
        """Debian remounts /run noexec: on /run itself the watchdog's every command failed at once and it spun on one
        core from every boot. It has its own tmpfs, and should its programs fail anyway it says so
        and stands down: no reboot, no loop."""
        self.assertIn("mount -t tmpfs -o mode=0700,size=2m flip-wd /run/flip-wd", self.INIT.read_text())
        root = self.dir / "new"; (root / "run/flip-wd").mkdir(parents=True); (root / "dev").mkdir()
        busybox = root / "run/flip-wd/busybox"
        busybox.write_text("#!/bin/sh\nexit 0\n"); busybox.chmod(0o644)              # as on a noexec mount
        done = subprocess.run(["sh", "-c", self.loop(deadline=300)], cwd=root, capture_output=True, text=True, timeout=10)
        self.assertEqual(done.returncode, 1)
        self.assertIn("cannot run run/flip-wd/busybox - standing down", (root / "dev/kmsg").read_text())

    def test_the_ramdisk_carries_the_helper(self):
        self.assertIn('install -D -m 0644 rootfs-overlay/usr/local/lib/flip/flip-run.sh "$OUT/rd/lib/flip/flip-run.sh"',
                      (ROOT / "build/mkboot.sh").read_text())
        self.assertIn("FLIP_RUN_SH=$(cat /lib/flip/flip-run.sh", self.INIT.read_text())


class Bootanim(Fixture):
    """The ramdisk's animation stops for the GUI's ready marker only when it is root's (flip-run-file.h)."""
    def test_only_roots_ready_marker_stops_it(self):
        binary = self.dir / "bootanim"
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-DFLIP_RUN_ROOT=flip_run_env_owner()", "-o",
                        str(binary), str(ROOT / "build/tools/flip-bootanim.c")], check=True)
        ready = self.dir / "ready"

        def frames():
            dump = self.dir / "frames"; shutil.rmtree(dump, ignore_errors=True); dump.mkdir()
            subprocess.run([str(binary), "--fake", str(self.dir / "fb"), "--ready", str(ready), "--frames", "2",
                            "--dump", str(dump), "--timeout", "30"], check=True, timeout=30)
            return len(list(dump.iterdir()))
        ready.symlink_to(self.target)
        self.assertEqual(frames(), 2)                                       # a link: it keeps animating
        ready.unlink(); ready.write_text("")
        self.assertEqual(frames(), 0)                                       # root's: it stops at once


class NoRawRunNames(unittest.TestCase):
    """No root script or daemon checks or writes a fixed /run name except through the helpers. The few
    reviewed exceptions are listed with why."""
    NAME = r"(/run/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*)"
    SHELL_RAW = re.compile(r"""(?:\btouch\s+|>>?\s*|\[\s+!?\s*-[efs]\s+|\bmkdir\s+-p\s+|\bchmod\s+\S+\s+|\bchown\s+(?!-h)\S+\s+|"""
                           r"""\bchgrp\s+(?!-h)\S+\s+|\bflock\s+(?:-\S+\s+)*|\bmv\s+(?!-f -T)(?:\S+\s+)+)"?""" + NAME + r"\b")
    PY_RAW = re.compile(r"""Path\(["']""" + NAME + r"""["']\)\.(?:exists|mkdir|touch|write_text|write_bytes)\(""")
    C_RAW = re.compile(r'\b(?:access|open|fopen|stat)\s*\(\s*"' + NAME + '"')
    ALLOWED = {
        # appended to after run_mark made it root's (nobody else can then swap it in the sticky /run)
        ("etc/init.d/flip-android", "/run/android-props"),
        # their pid files: start-stop-daemon opens them with O_NOFOLLOW (dpkg 1.22.22, checked under qemu-arm)
        ("etc/init.d/flip-hw", "/run/udhcpd.conf"),            # the ramdisk's, made before any other user runs
        # reads of files the ramdisk made before any other user ran (sticky: nobody else can replace them)
        ("etc/init.d/flip-radio-shutdown", "/run/flip-boot-mode"),
        # flock opens the lock run_mark has just made root's (the same line)
        ("etc/init.d/flip-thermal", "/run/flip-thermal.lock"),
        # read only once flip_run_marker said it is root's (the same line)
        ("../tools/flip-bootanim.c", "/run/flip-bootanim.pid"),
    }
    # the GUI's own folders (flip-session hands them to flip-ui): what is in them is the GUI's by design, its markers
    # included (call-silenced: the person silenced the ring)
    GUI_FOLDERS = ("/run/flip-ui/", "/run/flip-media/")

    def files(self):
        for path in sorted(OVERLAY.rglob("*")):
            if path.is_file() and not path.is_symlink():
                try:
                    text = path.read_text()
                except UnicodeDecodeError:
                    continue
                yield str(path.relative_to(OVERLAY)), text
        yield "../initramfs/init", (ROOT / "build/initramfs/init").read_text()
        for path in sorted((ROOT / "build/tools").glob("*.[ch]")):
            yield "../tools/" + path.name, path.read_text()

    def test_no_raw_access(self):
        found = []
        for name, text in self.files():
            if name.startswith("usr/local/lib/flip/flip-run.sh") or name.endswith("flip-run-file.h"):
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if line.lstrip().startswith(("#", "//", "*", "/*")):
                    continue
                for pattern in (self.SHELL_RAW, self.PY_RAW, self.C_RAW):
                    for match in pattern.finditer(line):
                        target = match.group(1)
                        if target.startswith(("/run/lock", "/run/initramfs.log") + self.GUI_FOLDERS) \
                                or (name, target) in self.ALLOWED:
                            continue
                        if name == "../initramfs/init":
                            continue          # the ramdisk itself runs before any other user (checked below)
                        found.append(f"{name}:{number}: {line.strip()}")
        self.assertEqual(found, [], "a raw check or write of a fixed /run name: use flip-run.sh, flip_run or flip-run-file.h")

    def test_the_ramdisk_after_switch_root(self):
        """The ramdisk's code that runs after another user can (its stage-2 watchdog) reads only with run_marker."""
        text = (ROOT / "build/initramfs/init").read_text()
        loop = re.search(r"""busybox sh -c "\$FLIP_RUN_SH"'(.*?)' &\n""", text, re.S).group(1)
        self.assertNotRegex(loop, r"\[\s+!?\s*-e")
        self.assertEqual(loop.count("run_marker run/"), 2)


if __name__ == "__main__":
    unittest.main()
